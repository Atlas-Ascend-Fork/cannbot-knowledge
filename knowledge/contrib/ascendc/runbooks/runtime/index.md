# 运行时诊断

- [asc_dump 数据不可信诊断：四项核对与最小验证](kernel_asc_dump_data_untrusted_diagnosis.md)：asc_dump 数据不可信时，先核对地址空间、模板类型、元素数和起始地址；区分有效数据的 32B 对齐估算与每核、单次及 VF 容量约束，再用已知长度的小数组复验。
- [Kernel 侧 assert 与 __trap 选型及失败诊断](kernel_assert_and_trap_failure_diagnosis.md)：在 AscendC Kernel 中选择 assert/ascendc_assert 或 __trap；先核对失败是否归属目标断言，再区分标准上下文和可选消息缺失，以确定失败输入验证断言链路并保留 Trap 前的证据。
- [Kernel 调试接口路由矩阵：症状 × 目标平台与编程模式](kernel_debug_api_platform_mode_matrix.md)：把"症状 → 该用哪个 Kernel 调试接口 → 在目标平台/编程模式是否可用"做成一张可执行的路由表，覆盖 printf、assert/ascendc_assert、__trap、asc_dump、clock、asc_time_stamp，并给出"主要为 SIMD 不等于所有形式可用""API 支持不等于当前调用场景可运行"两条判定规则。
- [AI CPU 侧调试接口边界（assert / printf / DataStoreBarrier）](aicpu_debug_interface_boundaries.md)：区分 AI CPU 的 assert、printf、DataStoreBarrier 与 AI Core 同名接口；核对异构调用域、每核单次 Dump 预算和写可见性，并用来源中的读侧同步示例排查问题。
- [Kernel printf 无输出诊断](kernel_printf_no_output_diagnosis.md)：按平台与模式、头文件与命名空间、dump 开关、容量及执行路径五类原因排查 AscendC::printf 无输出，再用短字符串复验。
- [CATLASS unit-flag 析构不等待 FIX 写出：核退出前排空流水](catlass_unit_flag_fix_not_drained_before_exit.md)：unit-flag 模式析构时不等待最后一次 FIX 写出，AIC 分支末尾加 `PipeBarrier<PIPE_ALL>` 排空；MlaEpilogue 未单独观测到由它引起的失败。
- [CATLASS unit-flag 分支的 l0CEventList 首项未初始化（initcheck 可检出）](catlass_unit_flag_l0c_event_list_uninitialized.md)：unit-flag 分支不初始化事件 ID 却在 MTE1_M 上 Set/Wait；算子侧用 `UnitFlagEventInitBlock` 置 0，S=96 的 initcheck 候选 48 → 0。
- [把全核屏障换成本地 PipeBarrier 导致空闲核输出缺失](cross_core_barrier_replaced_by_local_pipe_barrier.md)：`CrossCoreSetFlag<0,PIPE_FIX>(2)` 加 `CrossCoreWaitFlag<0,PIPE_MTE2>(2)` 是全核屏障，不能用本地 `PipeBarrier` 替代；本项目的做法是切分策略不同时用全核 barrier。
- [BlockMmad 单次调用的 N 超过 tile 宽度导致挂死（507014）](block_mmad_n_wider_than_tile_hang_507014.md)：20 AIC 下每核 256 列、tile N=224 时触发；用 256 宽的 N256 模板或按 tile 拆分；附其他 507014/挂死根因的鉴别清单。
- [第二次 launch 卡死时排查 event 配平](event_credit_not_balanced_second_launch_hang.md)：逐分支核对实际发出的 Set、等待和退出时未消费的事件；只回收已发出且未消费的信用，空槽不额外等待；先怀疑自己的收尾，再怀疑设备状态。
