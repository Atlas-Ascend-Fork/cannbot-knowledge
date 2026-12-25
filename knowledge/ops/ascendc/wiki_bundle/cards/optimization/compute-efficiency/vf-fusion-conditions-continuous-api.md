---
title: 多个 VF 没有自动融合：控制流要等价、循环先写成 Hardware Loop、优先连续计算 API
summary: 编译器把控制流等价、循环都是 Hardware Loop 的多个 VF 融合成一个，省掉重复的 VF 启动开销和冗余的 Load/Store。融合前做合法性检查，寄存器超限或循环内依赖过多时不融。基础 API 的 Add、Mul 写成带 mask、repeatTimes 和 RepeatParams 的高维切分形式时编译器难以分析，改成只传 count 的连续计算形式更容易融合；VF 内直接读成员变量也会让融合失效。
use_when:
  - Compute 里先后调用两个 __simd_vf__ 函数，中间结果经 UB 中转，编译后仍是两个 VF
  - AscendC::Add、AscendC::Mul 带 mask、repeatTimes 和 BinaryRepeatParams 调用，想让它参与 VF 融合
  - 两个 VF 的循环次数、分支结构不一样，想知道为什么没有融合
  - 担心 VF 融合后寄存器不够，数据被写回 UB
platforms: [950]
exec_model: [regbase]
scope: [kernel]
tags: [domain/compute-regbase, symptom/perf-regression, mechanism/register-residency, mechanism/instruction-throughput, api/LoadAlign, api/StoreAlign, api/UpdateMask, api/Add, api/Mul]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/operator_practice/simd_operator_optimization/vector_compute/vf_optimization/vf_fusion_optimization.md
---

# 多个 VF 没有自动融合：控制流要等价、循环先写成 Hardware Loop、优先连续计算 API

## 适用条件

- RegBase VF 路径对应 Ascend 950PR&950DT 系列产品，这是同目录的 VF 循环优化指南写明的适用范围；融合指南自身没有标注产品型号。
- Vector Function（VF，`__simd_vf__` 函数）之间前后衔接，前一个 VF 的输出是后一个的输入，两个 VF 之间的中间结果要经过 Unified Buffer（UB）。VF 融合是编译器的自动优化，按满足合法性检查的模式编码可以增加融合机会。
- 不覆盖手工把两段计算并进同一个 VF 的写法，也不覆盖 SIMT VF。

## 要点

**融合的收益。** 编译器借助 Loop Fuse 算法，先把 VF 转成 Loop 形态，融合控制流等价（Control-Flow-Equivalent）的 VF，再把 VF 还原。三个阶段各有收益。浅度融合把 VF 外部的控制流融入 VF 内，把 VF 外的 Software Loop 硬化成 VF 内的 Hardware Loop，并把两个 VF 合成一个。深度融合继续融合 VF 内的 Hardware Loop，减少 Hardware Loop 启动开销，消去冗余的 Load/Store，复用寄存器。VF 内自动同步在原来的两个 VF 之间保守地插入必要的同步指令并删除冗余同步，不需要手工插入。

**两个前提。** 多个 VF 自动融合要求控制流等价，并且都是 Hardware Loop 循环。循环不符合 Hardware Loop 的编码规范时先改循环，见[VF 循环退化成 Software Loop](vf-hardware-loop-coding-rules.md)。

**能融合的例子。** 下面的 `DivVF` 与 `AddVF` 循环形状相同，只是一个用 `Div`、一个用 `Adds`。调用处 `DivVF(dstAddr, srcAddr, ...)` 之后接 `AddVF(dstAddr, dstAddr, ...)`，第二个 VF 读的正是第一个 VF 写的地址。两个 VF 被融合成一个，中间的 Load/Store 被优化掉：

```cpp
template<typename T>
__simd_vf__ inline void DivVF(__ubuf__ T* dstAddr, __ubuf__ T* srcAddr, uint32_t count, uint32_t repeatTime, uint32_t oneRepNum){
    AscendC::Reg::MaskReg mask;
    AscendC::Reg::RegTensor<T> reg0, reg1, reg2;
    constexpr float num = 1.0f;
    for(uint16_t j = 0; j < repeatTime; ++j){
        mask = AscendC::Reg::UpdateMask<T>(count);
        AscendC::Reg::LoadAlign(reg0, srcAddr + j * oneRepNum);
        AscendC::Reg::Duplicate(reg1, num, mask);
        AscendC::Reg::Div(reg2, reg1, reg0, mask);
        AscendC::Reg::StoreAlign(dstAddr + j * oneRepNum, reg2, mask);
    }
}
```

**不会融合的情况。** 融合前编译器做合法性检查：两个 VF 是否等价，Main 侧中间代码能否在 VF 内执行，融合后是否产生正收益。出现负向收益时不满足融合条件：寄存器超出限制，数据写回 UB 引起性能下降；循环内存在依赖关系过多的指令，指令双发几率降低，队列中指令被换出，Icache 命中率降低。VF 并非写得越长、融得越多越好。

**优先用连续计算形式的 API。** 基础 API 按对数据的操作方式分两类。连续计算 API 支持 Tensor 前 n 个数据的计算，解决一维 tensor 的连续计算问题。高维切分 API 功能灵活，提供与 Builtin API 完全对等的编程能力，支持对每个操作数的 DataBlock Stride、Repeat Stride、Mask 等参数的操作。带 repeat 和 stride 参数时，编译器分析 VF 融合受复杂计算逻辑影响，Add 和 Mul 无法融合；改成只传 count 的连续计算形式后，编译器分析 Add 和 Mul 符合融合要求，把两者融成一个 VF：

```cpp
// 反例：高维切分形式，Add 和 Mul 不能融合
uint64_t mask = 128;
AscendC::Add(yLocal, xLocal, xLocal, mask, 4, { 1, 1, 1, 8, 8, 8 });
AscendC::Mul(yLocal, yLocal, xLocal, mask, 4, { 1, 1, 1, 8, 8, 8 });

// 正例：连续计算形式，Add 和 Mul 融合成一个 VF
AscendC::Add(yLocal, xLocal, xLocal, count);
AscendC::Mul(yLocal, yLocal, xLocal, count);
```

连续计算形式使编译器更容易分析 VF 融合，与高维切分形式相比能写出性能更优的算子。

**VF 内不直接读成员变量。** 直接访问结构体或类对象的成员变量会让 VF 融合失效，进循环前先复制到局部变量。

## 验证与边界

- 融合条件、三个阶段和两类 API 的对比出自官方指南。指南未附融合前后的耗时数据，也没有给出确认融合已发生的编译选项或日志字段；是否融合、收益多少要看编译结果并成对测量。
- 正例与反例的差别只在 API 形式，数据范围相同。
- 合法性检查由编译器完成，写法满足条件只表示有机会融合，不保证每次都融合。

## 来源与关联

- 来源：vf_fusion_optimization.md（`ops/ascendc/guides/operator_practice/simd_operator_optimization/vector_compute/vf_optimization/`），支持融合条件、收益与负向条件、两类 API 形式的对比。
- Hardware Loop 的编码规则见[VF 循环退化成 Software Loop](vf-hardware-loop-coding-rules.md)。
- 循环内依赖与寄存器上限见[VF 双发靠无依赖指令填队列](regbase-dual-dispatch-limits.md)。
- 计算链迁到 RegTensor 驻留的收益边界见[SIMD 计算链迁到 RegTensor 驻留](../../implementation/compute/regtensor-resident-compute-chains.md)。
- VF 编译失败的修复顺序见[RegBase VF 编译错误按固定顺序修](../../debugging/compile-errors/regbase-vf-compile-fix-order.md)。
