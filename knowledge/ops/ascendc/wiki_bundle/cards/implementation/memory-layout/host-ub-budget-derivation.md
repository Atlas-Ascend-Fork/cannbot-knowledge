---
title: host 侧 UB 预算怎么求：留余量、双轴反解、派生参数范围守卫
summary: UB 上限不是拍出来的：先留保留余量再逐缓冲列字节账，随输入规模线性增长的缓冲上限按最差 shape 推导后才准扩。双轴共享预算时先定切分轴因子再反解循环轴因子，装不下一个元素要显式失败；tiling 从 shape 派生的维度参数要在派生点做区间守卫，否则超范围输入直达 kernel 的 InitBuffer 溢出或 uint32 回绕。
use_when:
  - tiling 把合法大输入判 GRAPH_FAILED，日志含 exceeds device UB limit
  - 双轴切分的两个因子共享 UB 预算，联立方程解不出闭式
  - 检视要求给 shape 派生参数补上下限，不确定上限从哪推导
  - uint32_t 的字节宽度乘法里 hidden 可到 10 亿量级
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/memory-layout, domain/tiling, symptom/device-error, symptom/wrong-result, mechanism/ub-capacity, mechanism/integer-width, technique/guard-check, api/OP_CHECK_IF, api/OP_LOGE, api/InitBuffer, api/CeilAlign]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/device_buffer_cap_ub_derivation_resize.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/ub_budget_backsolve_dual_axis_split_clamp_ring.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/tiling_shape_param_range_guard_ub_uint32.md
---

# host 侧 UB 预算怎么求：留余量、双轴反解、派生参数范围守卫

## 适用条件

- host tiling 侧的 UB 预算推导：随输入规模增长的 device 缓冲上限、双轴切分因子、shape 派生参数的范围守卫。本文数值按 950（arch35）推导，UB 总量 248KB；双轴反解环在 950 与 CANN 9.0.0-beta.2 上经 33 条 TilingUT 加真机冒烟验证，上限扩容与范围守卫在 950PR、CANN 9.1.0 实测。
- 其他平台的 UB 总容量不同，推导方法可迁移，数值不能照抄。
- 不覆盖 kernel 侧数据内容级校验，也不覆盖装不下时改走 GM 侧缓冲的设计（来源未实现未验证）。

## 要点

**先列字节账，再定上限。** 预算从总容量减保留余量开始（950 口径：总量 248KB，固定预留 8KB 到 16KB 按算子自定）。每个缓冲单独一行，按 32B 对齐算：`字节数 = CeilAlign(元素数 × sizeof(dtype), 32)`。示例（int64 matrix 加 int32 偏移表的 N*E 缓冲）：CeilAlign(N*E×8, 32) 加 CeilAlign(N*E×4, 32) 加 CeilAlign(E×8, 32)；最差 shape N=128、E=128、H=16383、fp16 的完整账为 128KB + 64KB + 1KB + tile 缓冲 + 8KB ≈ 233KB，小于 248KB，N*E=16384 可放行。

**写死的上限扩容前先推导。** 常量表里的 device 侧缓冲上限多是早期保守场景的自估保护值，不是硬件约束，它会把合法大输入在 tiling 拒成 GRAPH_FAILED（日志形如 `N*E=8192 exceeds device UB limit 4096`）。扩容三步：按最差 shape 跑可复现的推导脚本（输出 OK 或 OVERFLOW）；改常量并在注释里保留推导账；同步 UT 边界用例，旧超限用例迁到新边界之上，新边界两侧各补一个 pass 与 fail 用例（如 16384 恰好通过、16385 恰好拒绝）。只改常量不动 UT，旧用例会误挂或被顺手删掉，丢失回归保护。

**双轴共享预算用反解环。** 切分轴因子与循环轴因子共享 UB 时没有闭式解，按固定顺序迭代：

1. 先按 cache line 定 A 因子：`aUbFactor = min(FloorAlign(cacheLine / sizeof(T), bsElem), CeilAlign(H, bsElem))`，其中 `bsElem = 32 / sizeof(T)`。
2. 用剩余预算反解 R：`rIMax = (ubAvailable − postBufSize) / bytesPerRElem`。postBufSize 与 bytesPerRElem 都只依赖 A 因子（示例布局为 6 份额与 19 份额乘 A 乘 dtype），所以是单变量除法；`rUbFactor = min(rIMax, B)`。
3. R 全驻（rUbFactor 等于 B）后反向扩 A：此时 pre 段不再随 R 增长，`aUnitMax = ubAvailable / (maxDtypeSize × (19×B + 6))`，再依次取 min(H)、min(cacheBuf 树根钳制)、FloorAlign(bsElem)。R 未全驻时扩 A 会挤掉 R，不能做。
4. cacheBuf 容量校验不过（树深乘行宽乘 fp32 超 16KB）时，aUbFactor 减半做 FloorAlign 后重算，下限是 bsElem。

装不下一个 R 元素（rIMax 小于 1）时显式 `OP_LOGE` 加 GRAPH_FAILED，不要静默夹到 1 把错误推迟到运行时。迭代环三要素缺一不可：显式失败条件、单调回缩、对齐下限，缺一会死循环或产出非法因子。cacheBuf 的树深按"严格小于输入的最大 2 幂"算层数，用"小于等于"版本会在循环次数为 2 时多算一层、postBuf 虚高。

**派生参数在派生点做区间守卫。** tiling 从 shape 派生的 hidden、numRows、numExperts 这类参数只查结构（dim 数、整除、模式枚举）时，超范围输入会一路走到 kernel：某算子低精度全可选路径的 UB 占用约 hidden×20 字节，H=8192 约 160KB 装得下，H=16384 就是 320KB 超 248KB；uint32 字节计算在 hidden 超过 UINT32_MAX 除以 4 时回绕。上限从预算推导写成 constexpr（MAX_HIDDEN=8192 的依据是 hidden×20 不超过 248KB），派生点紧跟 `OP_CHECK_IF` 区间校验，日志带 got 值方便定位。校验放 tiling 因为它是第一入口，kernel 只兜底数据内容级检查。

**与 kernel 的 InitBuffer 逐项对齐。** host 预算模型的缓冲清单要与 kernel 里 InitBuffer 的 TBuf 清单逐项一致；换 buffer 布局或换架构时按公式重跑，不能照抄常量。int64 输入会把按 int32 估算的缓冲翻倍，上限相应减半。

## 验证与边界

- 上限扩容实测：950PR、CANN 9.1.0。改前 op_host UT 74/74 通过（证明旧上限确实在拒绝），改后边界用例 7/7、全量 75/75，ST 的 N*E=8192 边界用例精度 MERE=0。
- 双轴反解环实测：950、CANN 9.0.0-beta.2，33 条 TilingUT 覆盖反解、扩 A、钳制、UB 过小显式失败等分支，真机 aclnn 冒烟通过。数值示例：fp32、B=64、H=2048 得 aUbFactor=64、rUbFactor=50；fp16、B=1 时 A 因子从 128 扩到 672（16KB cacheBuf 树根钳制 682 再对齐）；fp16、B=792 时钳制减半 128 到 64。
- 范围守卫实测：950PR、CANN 9.1.0，修复后 ST 57/57、UT 40/40；拒绝路径（超限输入返回 GRAPH_FAILED）没有专项负向用例触发过，UB 溢出与回绕的后果是检视推导，未在运行期复现。
- "hidden×20 字节"是对该算子 11 个 TBuf 清单的估算口径，绑定其布局；换算子按自己的清单重推。
- 反解环假设单一 R 轴；多 R 轴嵌套时反解目标变成内积，需重推导。
- UT mock 的 ub_size（如 262144）与真机口径（248KB）可能不同，跨环境对账先确认 mock 平台参数。

## 来源与关联

- 来源：device_buffer_cap_ub_derivation_resize.md（`ops/ascendc/runbooks/compilation/`），支持字节账、扩容三步与 UT 边界同步。ub_budget_backsolve_dual_axis_split_clamp_ring.md（`ops/ascendc/runbooks/runtime/`），支持双轴反解环、扩 A 与钳制三要素。tiling_shape_param_range_guard_ub_uint32.md（`ops/ascendc/runbooks/compilation/`），支持范围守卫与 uint32 回绕风险链。
- 预算与 kernel 实际分配对不上的排查见 [tiling 的 UB 预算与 kernel 实际分配对不上](../../debugging/runtime-faults/err-507035-tiling-ub-budget.md)。
- UB 分区与常驻缓冲的划分见 [UB 分区与常驻缓冲](ub-partitioning-resident-buffers.md)。
