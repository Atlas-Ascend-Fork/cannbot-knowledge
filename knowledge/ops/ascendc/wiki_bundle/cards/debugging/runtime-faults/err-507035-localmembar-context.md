---
title: 调 LocalMemBar 报 507035：调用点须在 __simd_vf__ 上下文内
summary: RegBase kernel 在 __aicore__ 常规函数里直接调 Reg::LocalMemBar，编译无告警、运行期 AIV 报 507035：该 API 声明为 __simd_callee__，只允许在 __simd_vf__ 函数内调用。出路是把调用点搬进 VF 上下文或退回 GetValue 标量同步；VF 内、流水交接、跨核三层同步不可互换。
use_when:
  - RegBase kernel 在 Compare 之后插 LocalMemBar<VEC_STORE, VEC_LOAD>()，上板报 507035
  - 照 softmax regbase 实现抄了同一调用，官方能用、自己的 __aicore__ 函数里一调就崩
  - count-based Compare 写 UB mask 再读回缺同步，想找一条比全流水屏障更细的核内屏障
platforms: [950]
exec_model: [regbase]
scope: [kernel]
tags: [domain/compute-regbase, domain/synchronization, symptom/device-error, mechanism/vf-context, mechanism/pipe-dependency, api/LocalMemBar, error/507035]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/arch35_aicore_localmembar_507035.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/regbase/synchronization_layers.md
---

# 调 LocalMemBar 报 507035：调用点须在 __simd_vf__ 上下文内

## 适用条件

- RegBase 写法的 kernel：算子段直接写在 `__aicore__` 常规函数里、调用 `AscendC::Reg::` 命名空间的 API，尚未包进 `__simd_vf__` 融合体。在这类函数里直接调用 `Reg::LocalMemBar<src, dst>` 会在运行期触发 507035。
- 在 Ascend950（arch35/dav_c310）与 CANN 9.0.0-beta.2 上实测：两个独立代码版本（4-buffer 旧版与 5-buffer 重排版）均复现。`__simd_callee__` 声明读自该版本头文件 `reg_compute/kernel_reg_compute_membar_intf_impl.h`。
- 非 arch35 平台未验证，`__simd_callee__` 调用约定可能不同；`__simd_vf__` 函数内调用同一 API 不在否定范围（softmax regbase 路径即如此）。

## 要点

**先查调用上下文，再查 API 用法。** `Reg::LocalMemBar` 声明为 `__simd_callee__`，要求调用点处于 `__simd_vf__`（VF）调用上下文；从 `__aicore__` inline 常规函数直接调用违反调用约定，编译期无任何告警，运行期 AIV 报 507035。判别动作：看调用点所在函数的声明，`__aicore__ inline` 即中招；`__simd_vf__ inline` 属合法用法，softmax regbase 的 SoftmaxFlashNDImpl 在其内部调用同一 API。

**处理：把调用点搬进 VF 上下文。** 已确认的两条出路：把含 Compare/Select 的整段计算包进 `__simd_vf__` 融合体后在 VF 内按需调用；或退回 `LocalTensor::GetValue` 的标量同步，这是来源中实测可见的排空手段。让 mask 全程留在 MaskReg、不做 UB 往返，可从根上消掉这条依赖。把"从 __aicore__ 直接调"当作最小同步修复不可取，两次独立尝试均以 507035 失败。

**三层同步不可互换。** RegBase 的同步必须同时说明生产者、消费者、共享存储和作用域：

| 依赖所在位置 | 机制 |
| --- | --- |
| VF 内标量或矢量对 UB 的读写 | `Reg::LocalMemBar<src,dst>`，目的流水等源流水完成，并核对寄存器保序条件 |
| CopyIn/Compute/CopyOut 与 UB 复用 | TQue/TBuf 所有权、SetFlag/WaitFlag 等流水间事件及完成条件 |
| 不同核之间交换数据 | 算法定义的跨核同步协议 |

`LocalMemBar` 只处理 UB 局部依赖，不是 GM 搬运完成通知，也不能替代跨核协议；外层的 SetFlag、WaitFlag、PipeBarrier、SyncAll 不能直接当 VF 内的公共 API 使用。MaskReg 控制参与计算的 lane，LoadDist/StoreDist 控制数据分布，二者都不提供生产消费同步。普通寄存器运算链不应因为多了一条指令就加屏障，先按官方契约确认是否满足寄存器保序条件。

**count-based Compare 为什么缺这条屏障。** repeat-based Compare（Level0）内部自带 `Reg::LocalMemBar<VEC_STORE, SCALAR_LOAD>`（读 cmpmask 进 g_cmpMaskLow），count-based Compare（Level2）内部没有，这正是"先写 UB mask、再由 Select 读回"场景的 RAW 隐患成因。头文件事实读自 `kernel_reg_compute_vec_cmpsel_impl.h`。

## 验证与边界

- 实测：`__aicore__` 常规函数内 Compare 之后直接插入 `Reg::LocalMemBar<VEC_STORE, VEC_LOAD>()`，两个独立代码版本重编重跑均 507035（Ascend950PR，CANN 9.0.0-beta.2）。
- 头文件事实：`__simd_callee__` 声明、SoftmaxFlashNDImpl 的 VF 内调用、两级 Compare 的内部屏障差异，逐字读自该版本 CANN 头文件，未做寄存器级直测。
- 未验证：包进 `__simd_vf__` 后 `LocalMemBar<VEC_STORE,VEC_LOAD>` 是否真能排空上述 RAW 隐患（正向重写未完成即回退，不作为结论）；a2/a3 平台；GetValue 之外的最小修复。
- 加屏障后错误消失只能说明存在时序敏感性，不能独立证明根因；改同步后应复验重复调用、缓冲轮换与尾块。

## 来源与关联

- 来源：arch35_aicore_localmembar_507035.md（`ops/ascendc/runbooks/compilation/`），支持触发条件、调用上下文约束与两级 Compare 的对照。
- 来源：synchronization_layers.md（`ops/ascendc/guides/regbase/`），支持三层同步的作用域划分与 MaskReg/LoadDist 不提供同步的结论。
- 上板报 507035 后取 plog 现场的方法见 [507035 向量核异常排查](err-507035-plog-triage.md)。
- 让中间量驻留寄存器、减少 UB 往返的计算链写法见 [中转结果驻留 RegTensor 的计算链](../../implementation/compute/regtensor-resident-compute-chains.md)。
