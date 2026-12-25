---
title: "多段加载行在搬运阶段拆分并按 32B 对齐补齐避免 VF 退化"
summary: "在 DAV_3510 上，当 VF 需要按前半/后半或多分段 offset 分别装载一行数据（如 RoPE）而单段字节数不是 32B 倍数时，应在搬运阶段分段 pad 到 32B 起始对齐，防止后段退化为低效非对齐加载微指令。"
use_when:
  - "Ascend 950 上 VF 将一行按前后半或多分段分别 load 进寄存器，而每段字节长度非 32B 整数倍"
  - "为省一次搬运而把整行连续搬进 UB，导致后段起始地址不对齐 32B 并使 VF load/store 降速"
platforms: [950]
exec_model: [regbase]
scope: [kernel]
tags: [domain/data-movement, domain/compute-regbase, mechanism/dma-alignment, technique/align-tile]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/vec-14-aligned-split-copy.md"
---

# 多段加载行在搬运阶段拆分并按 32B 对齐补齐避免 VF 退化

## 适用条件

- **适用代际**：arch35（A5 / DAV_3510）独占；该做法依赖 RegBase / Reg C API / VF，不用于 arch22 实现。
- **适用 bound**：VEC / 访存

- VF 把一行按段（前后半 / 偶奇 / 四分段）用不同 offset 分别 load 进寄存器（如 RoPE half：`off` 与 `halfOff`）。
- 段长 `segLen*sizeof(T)` 不是 32B 整数倍；若整行连续搬入 UB，第二段起始落在非 32B 对齐地址。
- trace 上 VF 的 load/store 微指令出现非对齐形态（RVECLD/RVECST 额外拍数），或访存段耗时高于同长度对齐搬运。

## 要点

### 机理与适用逻辑

RVEC load/store 对 32B 对齐地址走单拍对齐微指令，非对齐地址要拆成跨边界的多拍访问、更慢。让 VF 各段都对齐的代价只是：搬运时**把前一段 pad 到 32B 边界**（多占一点 UB）、用**两次（多次）按方向选择补齐搬运 C API** 分别落到对齐偏移。对访存密集算子，这点搬运/UB 开销远小于非对齐访存惩罚。**搬运的对齐口径必须与 VF 里的段 offset 完全一致**。

### 实施改法

DAV_3510 float，segLen>0，两段输入各有 segLen 个有效元素。为每段 full-register load 预留容量；下面单行搬入只展示地址布局，事件由 Kernel 管理：

```cpp
uint32_t paddedHalf = ((segLen + 63) / 64) * 64;
uint32_t bytes = segLen * sizeof(float);
asc_copy_gm2ub_align(ubBase, gmBase, bytes);
asc_copy_gm2ub_align(ubBase + paddedHalf, gmBase + segLen, bytes);
asc_sync_notify(PIPE_MTE2, PIPE_V, eventId);
asc_sync_wait(PIPE_MTE2, PIPE_V, eventId);
```

UB 总容量至少 2*paddedHalf*sizeof(float)，各段起点满足 32B 对齐；写回仅有效 bytes，不能把 paddedHalf 当 GM 有效长度。多行 stride 必须按 C 高维原型重推，不能沿用旧结构字段单位。来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_copy_gm2ub_align/asc_copy_gm2ub_align_arch_3510.md`。

## 验证与边界

### 观测与验收

msprof `aiv_time` / 访存段：对齐微指令替代非对齐访问。**待实测**（预期：段长非 32B 对齐、访存密集的算子，收益抵掉并超过多一次 按方向选择补齐搬运 C API + pad UB 的开销）。

### 停止规则与边界

- **搬运与计算对齐口径必须一致**：CopyIn 的 `dstStride`、VF 里的段 offset（`halfDAlign`）、CopyOut 的 `srcStride` 必须是同一个 `CeilAlign(segLen, 32/sizeof(T))`，不一致会读错数据。
- 仅当段长确实非对齐才拆；段长本就 32B 对齐时，整行连续搬入更省（别无谓多搬一次）。
- pad 会增大 UB 占用，进 tile 预算模型时按对齐后的 pitch 计算，别用 valid 长度。
- 权衡：段极短、行极多时多一次 按方向选择补齐搬运 C API 的固定开销可能吃掉收益，实测 `aiv_time` 对比确认。

## 来源与关联

- 原始技术参考：[`vec-14-aligned-split-copy.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/vec-14-aligned-split-copy.md)（自单核流水优化技术库沉淀为独立知识卡，CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](aligned-contiguous-copy-layout.md)。
