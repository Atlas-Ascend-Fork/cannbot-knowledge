---
title: tiling 的 UB 预算与 kernel 实际分配对不上：逐项对账清单与判别
summary: host tiling 算出的 UB 预算与 kernel InitBuffer 的真实分配脱节时，表现为 fp32 大 shape 的 507035、errcode 271 标量越界，或无报错但输出全 0。判别靠 fp32 崩而 fp16 不崩、UT 全绿而上板崩、天文数字的 ubMaxTaskNum；处理是逐项对账让 tiling 镜像 kernel 的每条分配式。
use_when:
  - fp32 大 shape 用例稳定报 ACL error 507035，同 shape 的 fp16/bf16 只报精度失败不崩
  - tiling UT 全绿、上板 ST 崩，UT 的 coreNum 与真机核数不同
  - plog 报 errcode 271，The address for scalar to access the internal buffer is out of bounds
  - kernel 无任何报错但输出全 0，sum=0.000000 这类不变量探针直接给出 0
platforms: [950]
exec_model: [simd]
scope: [host, kernel]
tags: [domain/memory-layout, domain/tiling, symptom/device-error, symptom/wrong-result, mechanism/ub-capacity, mechanism/double-buffer, technique/guard-check, api/InitBuffer, api/GetCoreMemSize, tool/plog, error/507035, error/271]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/507035_scan_a0_axis_whole_initbuffer.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/tiling_expand_over_ub_corenum_507035.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/device_buffer_cap_ub_derivation_resize.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/507035_topk_reserved_ub_budget.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/ub_budget_uses_aligned_physical_width_507035.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/fp16_double_buffer_ub_budget_queue_vs_tbuf_multiplier.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/aclnn_507015_tiling_ub_kidxbuf.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/dtype_conditional_ub_allocation_matches_tiling_budget.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/507035_dead_tpl_path_full_n_alloc.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/reduce_work_buf_ub_507035.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/ub_budget_backsolve_headroom_silent_zero.md
---

# tiling 的 UB 预算与 kernel 实际分配对不上：逐项对账清单与判别

## 适用条件

- host TilingFunc 与 kernel `InitBuffer` 联合决定 UB 预算的自定义算子：tiling 按 UB 反推 ubFactor、batchRows、chunkSize 等字段，kernel 按这些字段分配 TQue/TBuf。三条故障出口都适用：流同步 507035、plog errcode 271/82、无报错但输出全 0。
- 各条结论在 Ascend 950 的多个算子上实测（Ascend950PR/dav-3510，CANN 9.0.x、9.1.0、9.2.0，UB 约 248KB 到 256KB 量级，以 `GetCoreMemSize(UB)` 实测值为准）。机制平台无关，容量与阈值数值换平台必须重算。
- 不覆盖 GM/workspace 地址越界（plog errcode 95，另查 workspace 声明）、向量 API 的 32B 对齐约束、编译期能报出来的超限。

## 要点

**先分诊，再对账。** plog 的 errcode 给出方向：271（标量访问内部缓冲越界）与 82/341（MTE2 写 UB、VEC 访问 UB 越界）指向 UB 预算，优先对账；95 是 MTE 的 DDR 地址越界，先查 GM 与 workspace 指针。两条辅助判别：fp32 大 shape 崩而 fp16/bf16 同 shape 不崩（tile 字节减半）、tiling UT 全绿而上板崩，合起来指向 tiling 公式在真实硬件参数域越界，用真实 coreNum 手工重推参数并对 kernel 全部槽位算账；无报错但输出全 0，先跑语义不变量探针（softmax 的 sum_to_one）确认是没写出而不是算错，再用强制旧路径的对照把问题隔离到新分支的资源分配。

**对账原则只有一条：kernel 每个 `InitBuffer` 的尺寸公式，必须等于 tiling 里某个 cost 项。** 逐项核对时按下面清单过：

1. 凡随 `ubFactor`、`batchRows` 线性缩放的 buffer 一律进 perRowCost，只有真正固定的进 fixedCost。随行数增长的 buffer 按固定值记账，batchRows 越大低估越严重（每行差 32B 的 finishBuf 实例：tiling 记 32B，kernel 分 `batchRows * 32B`）。
2. Queue 与 TBuf 分开计倍数。Queue 是搬运缓冲，double buffer 模式各占 `BUFFER_NUM` 份；Cast 一类的 fp32 中转是 TBuf，单份。混在一起按单一倍数翻或漏翻都会错，FP16 Cast 通路的实测差值是 18 bytes/elem 对 24 bytes/elem，溢出约 29%。
3. 按物理对齐宽度记账，不按逻辑行宽。kernel 按 `ceil(D/VL)*VL` 的 stride 分配并带每 buffer tail padding，host 用逻辑 D 估算时，每 tile 低估至少 `4*(strideElems-D)*elementSize*ubFactor`，D 刚越过 VL 边界且 ubFactor 较大时累计差额推过上限。
4. tiling 的减项逐项镜像 kernel 的申请项，含 mask buffer 与 `+BLOCK_SIZE` 这类 padding；任何 `availableUb - <fixed>` 的 uint64 减法先判下溢，减出负数会回绕到约 2^64，除以单任务字节得到天文数字的 ubMaxTaskNum，这是无符号下溢的标志信号。nn 版参照实现的范式是显式减去 `kIdxBufSize` 与 32B padding，并对结果为 0 返回 GRAPH_FAILED。
5. 高阶 API 的保留 UB 不在 `Get*MaxMinTmpSize` 返回值里。TopK 在 950 的实现带 `__ASC_USE_RESERVED_UBUF__` 属性（Sort 内部栈），需要 TBuf 之外的保留区；实测 32KB、64KB 余量都不够，128KB 才稳定通过。
6. 模板声明了选择参数不等于路径已实现。`ASCENDC_TPL_SEL_PARAM` 声明了 ColSplit 而实现从未按它分支时，`InitBuffer` 仍按完整行宽 N 分配（fp16 组合 19B/元素，N=16384 约 304KB，超出 UB 上限）。用 plog 的 `fault kernel_name` 后缀定位到具体模板实例，再查该实例的分配。
7. Reduce 的 work buffer 两头都会踩：单独开一块与主数据同量级的 fp32 work buffer 会把 UB 从刚好够推到超额（950 实测阈值 N≥14336，4 个 fp32 buffer 约 224KB 加其余约 266KB）；复用归约阶段已读完的 fp32 buffer（如 gamma）可以省掉。反向陷阱是 4 参归约重载的隐式 `PopStackBuffer` 在大 tile 下同样 507035，改 5 参显式传入独立 tmpBuf，尺寸按 tile 的 fp32 大小分配，不能加倍（加倍直接挤爆预算）。
8. 预算留 headroom。`avail = ubAvailable - fixedCost - 32KB`；全额反解会贴满 UB，ARA 布局的 per-row 32B padding 放大后越界，表现是 kernel 不报错但输出全 0。

**常见失配与处理对照。**

| 失配模式 | 典型信号 | 处理 |
| --- | --- | --- |
| 按整维整块分配（整行 N、整 A0） | 小 shape 过、展开维达 10^4 量级的 shape 崩 | 恢复按 tile 分块，缓冲按 tile 尺寸分配，块内逻辑不变 |
| tiling 漏记槽位/每行项 | fp32 崩 fp16 不崩、UT 全绿 | 真实 coreNum 重推参数，按 kernel 全部槽位算账后加 clamp |
| Queue/TBuf 倍数混算 | 开 DoubleBuffer 后失败暴涨，回退单缓冲消失 | bytesPerElem 按 Queue 数×bufNum 加 TBuf 单份分别累加 |
| 逻辑行宽当物理宽度 | D 刚过 VL 边界且 ubFactor 大时崩 | host 与 device 共用同一对齐公式，逐项计 tail padding |
| 漏算固定缓冲、无下溢守卫 | tiling 打印的 ubMaxTaskNum 是天文数字 | 逐项镜像加守卫，0 值显式失败 |
| 高阶 API 保留 UB 未留 | errcode 271 多核同报 | 余量按 32K→64K→128K 阶梯复测 |
| 死模板路径按全 N 分配 | fault kernel 后缀定位到该实例 | 按模板选择 tileN 并真正实现分块扫描 |
| 预算贴满不留余量 | 无报错、输出全 0 | 减 32KB headroom |
| 预算虚高（反向失配） | 不崩但 ubFactor 缩水，UB 实际占用极低 | 预算以 kernel 实际分配为唯一事实源，加显式余量 |

**修法原则。** 修 tiling 让它反映 kernel 的真实布局，不砍 kernel 的缓冲去迁就旧公式，也不给 ubFactor 乘经验折扣掩盖不一致。kernel 改变 UB 布局的分支（useRawCopy 类切换、双缓冲开关、新增转换缓冲）必须与 host 除数在同一变更里同步，且按每套布局单独记账；按 dtype 条件分配的缓冲，tiling 的预算条件要与 kernel 的 `if constexpr` 同源。账目用乘法显式列出来（每个 buffer 的份数×每份字节），再与 `GetCoreMemSize(UB)` 比较。

## 验证与边界

- 多数结论在 950 上实测闭环：扩 A 越界用真实 coreNum 推演定位、加 clamp 后 507035 全部消失且 UT 不退化（CANN 9.2.0，48 核）；finishBuf 对账加 128KB 余量后 6 个大 shape 用例全部转 PASS（CANN 9.1.0）；整 A0 分块恢复后 2M 元素用例通过；死模板路径实现分块后 N=16384 与边界 N=10241 通过；headroom 修复后 ARA 用例误差回到 1e-6 量级；对齐物理宽度统一公式后 20 用例通过；Reduce 显式缓冲经 A/B 与双向回退实验验证。
- 两处证据强度较低，如实标注：tiling 漏算 kIdxBuf 导致 uint64 下溢的一条来自失败侧观测与源码比对，修复后未复跑验证，"修复消除 507015"是推断，涉事 tiling 的平台未定位；标量与 VEC 无关的按 dtype 条件分配实例（fp32 不用却仍分配转换缓冲）修复自 a3 平台的一轮记录。
- `InitBuffer` 超容在编译期不报错，kernel 启动后以 507035 或静默全 0 暴露；超容时底层行为（失败返回还是静默越界）未追到机制层。ASCENDC_ASSERT 在真机是空实现，违反 TopK 约束不会报参数错，只会以越界形式暴露。
- 经验数值不可照抄：128KB（TopK 保留区余量）、32KB（headroom）、16KB（框架预留）都是对应算子与平台的实测或经验值；UB 上限 248KB/256KB 按 arch 与 CANN 版本取值不同，换平台先用 `GetCoreMemSize(UB)` 重查，N*E 一类自估上限常量扩容前先按最差 shape 推导并同步迁移 UT 边界用例。
- tiling UT 用单一 coreNum 覆盖不了公式的敏感分支参数，"UT 全绿 + ST 崩"是公式在 UT 参数域外越界的经典形态，回归应补真实核数的用例。

## 来源与关联

- 来源：507035_scan_a0_axis_whole_initbuffer.md、507035_dead_tpl_path_full_n_alloc.md、ub_budget_uses_aligned_physical_width_507035.md、fp16_double_buffer_ub_budget_queue_vs_tbuf_multiplier.md、dtype_conditional_ub_allocation_matches_tiling_budget.md、tiling_expand_over_ub_corenum_507035.md（`ops/ascendc/runbooks/compilation/`），支持整块分配、死模板路径、物理宽度、Queue/TBuf 倍数、布局分支同步与扩 A clamp 各条；507035_topk_reserved_ub_budget.md、aclnn_507015_tiling_ub_kidxbuf.md、reduce_work_buf_ub_507035.md（`ops/ascendc/runbooks/compilation/`），支持保留 UB、uint64 下溢与 Reduce work buffer 两头陷阱；device_buffer_cap_ub_derivation_resize.md（`ops/ascendc/runbooks/compilation/`），支持自估上限常量的扩容流程；ub_budget_backsolve_headroom_silent_zero.md（`ops/ascendc/runbooks/runtime/`），支持 headroom 与输出全 0 形态。
- host 侧 UB 预算的标准推导方法见 [host 侧 UB 预算怎么求](../../implementation/memory-layout/host-ub-budget-derivation.md)。
- plog 的打开方法与 errcode 分诊见 [507035 向量核异常排查](err-507035-plog-triage.md)。
- errcode 95 的 workspace 类成因见 [写 workspace 就报 507035](../host-and-tiling/err-507035-workspace-reserved.md)。
