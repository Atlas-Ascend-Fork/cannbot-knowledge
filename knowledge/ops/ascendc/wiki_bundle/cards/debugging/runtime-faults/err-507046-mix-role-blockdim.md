---
title: MIX kernel 的 AIC/AIV 角色隔离与启动核数：三个易错的配置点
summary: MIX 模式下一个 kernel 同时跑在 AIC 与 AIV 上，角色是编译期属性，必须用 ASCEND_IS_AIC/ASCEND_IS_AIV 宏做条件编译隔离；AIC 没有 MTE 硬件，跑 DataCopyPad 直接挂起。SetBlockDim 传的是 AIC 数（框架按 1:2 扩展），CalcTschBlockDim 在 MIX 下返回一半 slice 数，分解方向不匹配会静默丢一半工作。
use_when:
  - MIX kernel 在第一个跨核 SyncAll 挂起，报 507046 或 aicore timeout
  - 空 Process 正常完成，单放一次 DataCopyPad 就 30 秒超时，补 SetFlag/WaitFlag 无效
  - 挂死调试时最后几个核的 printf 缺失，被解读成"核没被派发"
  - 8 个 slice 只算出 4 个，无任何报错，缺的输出等于 workspace 残值
platforms: [950, a2, a3]
exec_model: [simd, cube]
scope: [kernel, host]
tags: [domain/kernel-launch, symptom/hang, symptom/wrong-result, mechanism/deadlock, mechanism/compile-support, technique/guard-check, api/SetBlockDim, api/CalcTschBlockDim, api/SyncAll, api/DataCopyPad, tool/plog, error/507046]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/mix_aic_mte_datacopypad_hang_guard.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/aic_aiv_role_compile_time_isolation.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/mix_set_block_dim_aic_count_printf_flush.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/calctschblockdim_mix_returns_half_slice_count.md
---

# MIX kernel 的 AIC/AIV 角色隔离与启动核数：三个易错的配置点

## 适用条件

- separate-mode MIX kernel（KERNEL_TYPE_MIX_AIC_1_1、MIX_AIC_1_2 等），同一个 kernel 同时跑在 AIC 与 AIV 上且需要区分逻辑。纯 AIV、纯 AIC 或非 MIX kernel 不需要角色隔离。
- 角色隔离与 SetBlockDim、printf 语义适用于 a2、a3、950；AIC 跑 DataCopyPad 挂起在 Ascend950PR、CANN 9.1.0 上实测（AIC=28、AIV=56，taskRation 1:2）；CalcTschBlockDim 的返回值表在 Ascend950PR_958b、CANN 9.1.T500 上测得（GetCoreNumAic()=32、GetCoreNumAiv()=64）。

## 要点

**先把角色隔离改成编译期的，再查其他症状。** AIC 与 AIV 的角色由核型（core-type）决定，`ASCEND_IS_AIC`/`ASCEND_IS_AIV` 是 `__aicore__` 函数里的条件编译宏，编译器按核型各自生成代码；`if ASCEND_IS_AIV { ... }` 本身就是静态分支，不要再套 `if constexpr`。三类写法都属于运行期动态判别，会在无编译告警的情况下把核错路由到垃圾输出或 SyncAll 死锁：Init 里设一次的 `bool isAIV_` 加到处散布的 `if (isAIV_)`；用 `GetBlockIdx()` 数值区间推角色；在每个分支点内联散布 `if ASCEND_IS_AIV`。结构性修法是单一入口分发到独立的 C/V 函数（RunAIC/RunAIV 或按阶段拆分），函数体分别只含 Cube 逻辑或 Vector 逻辑，或用 `template <bool IsAIV>` 按核型各实例化一份。`GetBlockIdx()` 只用于工作切分，它的取值范围随 launch 模式与 AIC:AIV 配比变化，不编码角色。角色结构不先修好，下游任何挂起、垃圾输出都可能被错路由伪装，无法隔离。

**AIC 上跑 MTE 操作会挂起，守卫加在每个阶段函数开头。** arch35 MIX 下 AIC 没有 MTE2/MTE3 搬运硬件，执行 DataCopyPad 即整体挂起：空 Process（只有核间同步）正常完成，只放一次 GM 到 UB 的 DataCopyPad（读合法输入）就 30 秒超时，中间补 MTE2 到 MTE3 的 SetFlag/WaitFlag 仍然挂。挂起与地址合法性无关，读也不行。判别特征是"无报错但 stream 同步超时挂死"，二分到只剩一次 DataCopyPad 还挂，第一嫌疑就是核型。每个 AIV-only 阶段函数开头加守卫：

```cpp
if ASCEND_IS_AIC {
    return;
}
```

AIC-only 逻辑对应加 `if ASCEND_IS_AIV { return; }`。跨阶段核间同步用 `SyncAll<true>()`（MIX 模式 AIC+AIV 都参与），`SyncAll<false>` 只同步同类核。

**SetBlockDim 传 AIC 数。** MIX_AIC_1_2 下 `SetBlockDim` 的 block_dim 是 AIC 数，框架按 AIC:AIV = 1:2 扩展发射，总发射数 = block_dim × 3。传总核数或 AIV 数会得到看似"被忽略"的发射数，实际是错误输入按 1:2 扩展的结果。判别：grep `SetBlockDim` 的实参，不是调度要用的 AIC 核数即为错。

**printf 缺失不等于核没跑。** CANN 的 printf 缓冲只在 kernel 正常结束时刷出；挂死（如 SyncAll 死锁）或崩溃时最后写入的核会丢日志。一个核可能已被派发、执行、然后阻塞在 SyncAll 上而它的 printf 从未出现。判断"核有没有被派发"依据 plog 的派发记录或 SetBlockDim 的返回值，依据挂死时的 printf 缺失下结论都会得出假的基础设施归因。

**CalcTschBlockDim 在 MIX 下返回一半 slice 数，先问分解方向。** 签名是 `CalcTschBlockDim(sliceNum, aicCoreNum, aivCoreNum)`（platform_ascendc.h）。实测对照：

| sliceNum | cube-only（aivCoreNum=0） | MIX（aic=32, aiv=64） |
| --- | --- | --- |
| 2 | 2 | 1 |
| 4 | 4 | 2 |
| 8 | 8 | 4 |
| 16 | 16 | 8 |

返回一半并非钳位：taskRation 1:2 时每个 AIC 块配对 2 个 AIV 子块，函数假设这两个 AIV 消费两个不同 slice，即 sliceNum 按 Vector 侧工作量解释、blockDim 是 AIC 数。slice 与 AIV 子块一一对应（token 或 expert 切分的 grouped GEMM、逐元素收尾）时调用它是正确的；slice 与 cube 块一一对应、配对 AIV 在 slice 内部按行细分（如每个 (b,h) lane 一个 AIC 块）时不能调用它，按 `min(任务数, GetCoreNumAic())` 定尺寸。方向不匹配时发射一半的块，一半 slice 静默不被计算，无报错，缺的位置输出 workspace 残值。两案例只差一个系数 2，小任务看起来只是欠并行，容易漏判。

## 验证与边界

- AIC 挂起与守卫：Ascend950PR、CANN 9.1.0。空 Process 正常、单次 DataCopyPad 30 秒超时、加显式同步仍挂，三个阶段函数加守卫后 120 秒内完成；守卫后出现 ret=507015 是独立根因，与本卡无关。"AIC 无 MTE 硬件"是头文件对比加行为实验的推断，未做指令级验证；只核对了 GM 到 UB 的 DataCopyPad 重载，其余重载是否缺 AIC 早退未逐行核验。后续 CANN 若补上早退，守卫冗余但无害。
- `SyncAll<true>` 的 MIX 语义来自 arch35 文档，该实验中无独立前后信号，不要把修复后的测试变化归因于它。
- CalcTschBlockDim 返回值表：Ascend950PR_958b、CANN 9.1.T500 实测；表以外配置按同规则推断，未复核。
- SetBlockDim 的 AIC 数语义与 printf 刷出时机为错误修正记录所述的确定行为，覆盖 a2、a3、950；单次实验的复现细节没有归档。
- 挂死时丢的是最后写入缓冲的核的日志，具体丢几个取决于刷出时点，不能反推核数。

## 来源与关联

- 来源：mix_aic_mte_datacopypad_hang_guard.md（`ops/ascendc/runbooks/compilation/`），支持 AIC 跑 DataCopyPad 挂起与守卫配方。
- 来源：aic_aiv_role_compile_time_isolation.md（`ops/ascendc/runbooks/runtime/`），支持角色编译期隔离的规则与三类反例。
- 来源：mix_set_block_dim_aic_count_printf_flush.md（`ops/ascendc/runbooks/runtime/`），支持 SetBlockDim 传 AIC 数与 printf 刷出时机。
- 来源：calctschblockdim_mix_returns_half_slice_count.md（`ops/ascendc/runbooks/runtime/`），支持 CalcTschBlockDim 的半数表与分解方向判别。
- SyncAll 的参与约束与批调度见 [SyncAll 参与约束与死锁](err-507035-syncall-deadlock.md)。
- MIX 下事件池与握手见 [MIX Cube 事件池与握手](err-507015-mix-cube-handshake.md)。
- MIX_AIC_1_1 只启用一半 AIV 的核型配比问题见 [核型配比与 AIV 利用率](../../optimization/tiling-and-dispatch/kernel-ratio-aiv-utilization.md)。
