---
title: VF 双发靠无依赖指令填队列：RegTensor 上限 32，Mask 与 Addr 上限 8
summary: RegBase VF 吞吐上不去常见于循环内指令链式依赖，执行队列里凑不齐两条可并发发射的指令。把依赖链拆开或循环展开，让队列里始终有无依赖指令；同一 VF 内 RegTensor 上限 32 个、MaskReg 与 AddrReg 各 8 个、Unalign 各 4 个，超限分别招致换入换出、性能劣化或编译失败，可用布尔化简与等价重排省寄存器。
use_when:
  - VF 循环写成 Load 后一串链式算术再 Store，吞吐明显低于预期
  - 循环展开后反而变慢或出现非预期行为，怀疑寄存器超限
  - 同一个 VF 里声明的 RegTensor 超过 32 个，编译能过但执行变慢
  - 比较链里中间掩码越攒越多，想省几个 MaskReg
platforms: [950]
exec_model: [regbase]
scope: [kernel]
tags: [domain/compute-regbase, symptom/perf-regression, mechanism/instruction-throughput, mechanism/register-residency, api/LoadAlign, api/StoreAlign, api/RegTensor, api/MaskReg]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/operator_practice/simd_operator_optimization/vector_compute/vf_optimization/dual_issue_optimization.md
---

# VF 双发靠无依赖指令填队列：RegTensor 上限 32，Mask 与 Addr 上限 8

## 适用条件

- RegBase/MicroAPI（`__simd_vf__` 与 Reg:: API）写的 VF 的指令级并行与寄存器预算问题。双发条件、寄存器上限与展开方式出自官方指南，素材未附平台与 CANN 版本标注；RegBase VF 路径按生态对应 Ascend 950，换平台或版本先核对执行单元行为。
- 不覆盖跨流水的同步写法与流水组织，也不覆盖 SIMD 基础 API 的手动屏障问题。

## 要点

**双发的两个条件。** 处理器在同一周期发射两条指令，要求两条指令之间无数据依赖、硬件执行资源足够；真正执行时从队列里乱序选取两条。队列深度有限（样例里 16 次循环乘 4 条指令合计 64 条），循环体写成载入后一串链式算术再存储时，循环内每条指令都依赖上一条的结果，循环 i+1 的指令进不了执行队列，双发无从谈起：

```cpp
for (uint16_t i = 0; i < 16; ++i) {
  mask = Reg::UpdateMask<T>(count);
  Reg::LoadAlign(srcReg, src0Addr + i * oneRepeatSize);
  Reg::Adds(dstReg1, srcReg, scalar, mask);
  Reg::Mul(dstReg2, dstReg1, srcReg, mask);   // 依赖 Adds 的结果
  Reg::StoreAlign(dstAddr + i * oneRepeatSize, dstReg2, mask);
}
```

判断标准是执行队列里是否存在数目充足、相互无依赖的指令。

**拆链与展开。** 两个手段。其一，拆分 VF 循环：依赖链太长时把中间结果经存储与重载截断，一个长循环拆成两个短链循环。其二，循环展开成多条独立指令流：手动展开自主可控，能处理复杂循环或 src/dst 寄存器复用；`#pragma unroll number` 代码复杂度低，但 src/dst 寄存器复用时无法展开。展开通过消除指令依赖创造并发机会，按实际计算过程使用，不保证产生收益；展开把寄存器顶到上限时会性能劣化或出现非预期行为。

**寄存器上限。** 同一 VF 内：

| 寄存器 | 上限 | 超限后果 |
| --- | --- | --- |
| RegTensor | 32 | 编译器做数据换入换出并加入同步指令，明显拖慢执行 |
| MaskReg | 8 | 性能劣化 |
| AddrReg | 8 | 性能劣化 |
| UnalignRegForLoad、UnalignRegForStore | 各 4 | 直接编译失败 |

前三类超限编译都能过，只能靠性能对照发现；Unalign 超限在编译期暴露。

**省寄存器的两个写法。** 布尔化简：`!(a && b)` 写成 `!a || !b`，`!(a || b)` 写成 `!a && !b`，省掉记录中间合取结果的 MaskReg。等价重排：把上一次比较的结果掩码直接作为下一次比较的输入 mask，两条比较加一条 MaskAnd 收敛成两条链式比较：

```cpp
// 反例：额外申请 noNaNMask 记录 a&&b 再取反
Reg::MaskAnd(noNaNMask, dstMask, tmpMask0, mask);
Reg::MaskNot(noNaNMask, noNaNMask, mask);
// 正例：链式比较加 MaskNot，不再需要中间 MaskReg
Reg::Compares(dstMask, exponent1, 0x7ff, tmpMask0);
Reg::MaskNot(dstMask, dstMask, mask);
```

实测例子里判断两个 double 是否相等（覆盖 NaN 与正负零两个特殊场景），两处改写合计省一个 MaskReg 和一条 MaskAnd 指令。

## 验证与边界

- 双发条件、寄存器上限表与两种展开方式出自官方指南；素材未附实测耗时与平台、CANN 版本标注，具体收益要按算子成对测量确认。
- 展开不保证收益；展开导致寄存器超上限时可能性能劣化或出现非预期行为。
- src/dst 寄存器复用时 `#pragma unroll` 无法展开，只能手动展开。
- RegTensor、MaskReg、AddrReg 超限没有编译期报错，判别依赖性能对照或编译器资源报告；Unalign 超 4 个是编译期失败，可静态发现。

## 来源与关联

- 来源：dual_issue_optimization.md（`ops/ascendc/guides/operator_practice/simd_operator_optimization/vector_compute/vf_optimization/`），支持双发条件、拆链与展开配方、寄存器上限表与省寄存器写法。
- RegTensor 全程驻留的链组织见[中间结果留在 RegTensor 的计算链](../../implementation/compute/regtensor-resident-compute-chains.md)。
- 指令吞吐分级见[向量指令吞吐相差约 16 倍](vec-instruction-throughput-tiers.md)。
- VF 编译错误的修复顺序见 [RegBase VF 编译错误的修复顺序](../../debugging/compile-errors/regbase-vf-compile-fix-order.md)。
