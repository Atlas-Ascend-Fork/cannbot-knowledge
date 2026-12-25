---
title: RegBase 掩码计数器作用域：块内重置越界写 UB，展开后重置 sreg 掩码清空
summary: RegBase/MicroAPI 里 UpdateMask<T>(sreg) 是 POST_DECREMENT 语义，返回 min(sreg, VL) 个 lane 的掩码后原地递减。计数器在块循环内重置会让非对齐末块拿到全 lane 掩码，StoreAlign 越界写 UB 且尾 lane 残留垃圾；手工展开后重置 sreg 的尾段掩码会被编译为空。两者都无告警，计数器要按行重置、跨块递减或在块首显式重建。
use_when:
  - 非整除长度（如 1016、368）的用例输出首列与尾列同时错，对齐长度用例全过
  - 输出前几列像被相邻缓冲的值覆写，尾列残留未写入的垃圾，复现位置固定
  - 余数行只累加了第一个块，统计量偏小、行缩放因子约为 sqrt(blockCount) 倍
  - 代码里有 UpdateMask 掩码计数器，或手工展开的块循环后紧跟重新初始化 sreg 的尾段
platforms: [950]
exec_model: [regbase]
scope: [kernel]
tags: [domain/compute-regbase, domain/memory-layout, symptom/wrong-result, symptom/oob, mechanism/repeat-mask, mechanism/uninitialized-memory, technique/ab-compare, api/UpdateMask, api/StoreAlign]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/update_mask_counter_scope.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/simd_unroll_sreg_reinit_miscompile.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/decrementing_mask_unified_tail.md
---

# RegBase 掩码计数器作用域：块内重置越界写 UB，展开后重置 sreg 掩码清空

## 适用条件

- RegBase/MicroAPI（`__simd_vf__`）向量函数用 UpdateMask 或等价 auto-decrement/POST_DECREMENT 掩码计数器逐块处理，且归约轴或行长度可能不是 BLK 整数倍（fp16/bf16/fp32 的 BLK=64，b64 的 BLK=32）。
- 两个失败形态都在 Ascend 950 上实测确认，两次实验的结果都未采用（工具链 dav_m510）。“掩码被编译为空”绑定该平台的编译产物，其他后端未测，不得假设同类行为，也不得假设已修复。
- 不覆盖带设备错误码的故障与 GM 侧越界；这里的两类错误无编译告警、无设备错误码，只表现为数值错误。

## 要点

**语义。** `UpdateMask<T>(sreg)` 是 POST_DECREMENT：返回 `min(sreg, VL)` 个有效 lane 的掩码，然后把 sreg 原地递减。掩码语义由 sreg 寄存器状态与更新模式共同决定，所以计数器的声明位置决定末块拿到什么掩码。

**形态一：计数器在块循环内重置，末块全掩码越界写 UB。** 把 `uint32_t sreg{innerChunk}` 从行循环内、块循环外移进逐块循环后，每块入口 sreg 都恢复成完整 innerChunk，`innerChunk >= 64` 时每块恒返回 64 lane 全掩码，末块（innerChunk=1016 的末块 56 lane、innerChunk=368 的末块 48 lane）越过尾界：`StoreAlign(maxValUb + off)` 越界写 32 到 64B 覆写相邻 UB 缓冲；`StoreAlign(maxIdxUb + off)` 的尾部 lane 从未写入而残留垃圾；相邻缓冲（UB 分配顺序紧邻在前）的越界数据还会覆写本缓冲头部，输出前几列与尾列同时出错。错误是确定性的，重跑重测不能修复；越界处是否可读取决于邻接内存内容，部分输入可能偶发通过。

**形态二：手工展开后重置 sreg，编译产物把后续掩码清空。** 块循环手工双链展开（blockCount>=2）之后，尾段重新初始化 auto-decrement sreg（如 `sreg = dDim` 再 UpdateMask POST_UPDATE），ascend950 编译产物把后续块掩码编译为空（等效 ZEROING）：余数行只累加约第 0 块，统计量低估 blockCount 倍，行缩放因子放大到约 `sqrt(blockCount)`。无编译期诊断、无设备错误码。同一文件里不依赖“展开后重置 sreg”的路径（blockCount==1 快路径的余数行、外层循环按块起点显式重建掩码宽度、不变量外提）数值全部干净，缺陷绑定“展开后 sreg 生命周期”这一具体形态。

**判别对照。**

| 观测 | 结论 |
| --- | --- |
| 非整除长度 case 首列与尾列同时错，对齐 case 全过 | 形态一：查计数器声明位置 |
| 逐行最小二乘行因子差分（f=<y,g>/<g,g>）损坏行恰为奇 rowCnt 批最后一行，f ≈ sqrt(blockCount) | 形态二：查展开后尾段的 sreg 重置 |
| 单进程单流单 case 稳定复现、位置固定 | 确定性掩码或布局错误，先不查并发 |

**修复。** 计数器的作用域要覆盖整条被逐块走的轴：声明放在行循环内、块循环外，跨块递减；每行或每段进入循环时重置为真实长度，不把上一行的余量带进下一行，零长度行不进入循环。或者不依赖计数器状态，在块首显式计算 `UpdateMask<DX>(min(innerChunk - off, BLK))`。手工展开的尾段掩码在块首显式重建（如 `sregBlk = dDim - 64*blk`），弃用展开循环遗留的递减值，或把尾段隔离成独立 `__simd_callee__` 函数切断寄存器别名。b64（BLK=32）路径与 fp16/bf16/fp32 路径要源码级复核同一缺陷是否一并修复。

**mask 不保证访存安全。** 掩码只控制哪些 lane 参与计算，尾拍的 load/store 可能仍按满 lane 发起，越界访问不因 mask 而消失；地址、padding 范围与 UB 边界要单独证明。

**验证集必须包含余数行。** 批行数整除每核行数、全零输入、全部 run 只有单个余数行，都会结构性通过并掩盖损坏。对非 BLK 整数倍的长度构造 case（如 1016、368），检查输出首列与尾列。重构后先做 A/B 逐位差分（覆盖 0/±0/±inf/nan/subnormal 与 epsilon 边界）定位损坏行集合，再做全量精度；源码级掩码宽度等价论证不等于编译产物行为。

## 验证与边界

- 形态一来自 argmax/argmin strided 归约的一次被拒的实测（Ascend 950）：修复前 6 个对齐 case 精度正确且有 3.77x 到 8.05x 加速，非对齐 case 暴露越界与脏数据；修复只改掩码簿记。POST_DECREMENT 语义与越界路径有源码与用例双重印证。
- 形态二来自归一化类算子的一次被拒的实测（ascend950 / dav_m510 工具链）。“掩码编译为空”是对编译产物行为的观测，无官方文档佐证，其他后端未测。
- 同一来源还证伪了形态二形态的性能动机：双链展开加不变量外提在干净路径上指令条数减少反而更慢，有效发射率约减半，不要以性能动机重试该代码形态。
- “统一递减 mask 让主体与尾拍共用同一计算体”是同平台的写法建议（来源为草案级），其中每行重置、按实际 lane 递减的约束与本卡两个失败形态一致；该写法本身的正确性与收益没有独立实测。
- b64 路径、其他 dtype 与 CANN 升级后，先重跑非整除长度 case 再下结论。

## 来源与关联

- 来源：update_mask_counter_scope.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持 POST_DECREMENT 语义与形态一的越界路径。
- 来源：simd_unroll_sreg_reinit_miscompile.md（同目录），支持形态二的编译为空行为与行因子签名。
- 来源：decrementing_mask_unified_tail.md（同目录），支持统一递减 mask 写法与 mask 不保证访存安全的边界。
- 手算 repeat 与尾块的替代写法见 [Counter 模式免掩码调用](../../implementation/compute/vector-counter-mask-free.md)。
- 展开与寄存器预算的关系见 [VF 双发条件与寄存器上限](../../optimization/compute-efficiency/regbase-dual-dispatch-limits.md)。
