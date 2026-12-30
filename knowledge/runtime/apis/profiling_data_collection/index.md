# Profiling 数据采集

性能数据采集、msproftx 扩展标记、算子信息订阅及 PyTorch 迭代时间标记接口。

- [aclprofInit](aclprof_init.md)：在 aclInit 后、模型加载前初始化 Profiling。结果路径长度为 1 至 4095 字节，须与 aclprofFinalize 配对使用。
- [aclprof_set_config.md](aclprof_set_config.md)：在 Profiling Start 前配置额外采集参数，扩展 CreateConfig 的配置项；支持多次调用，配置字符串最长 256 字节。
- [aclprofStart](aclprof_start.md)：在模型执行前启动 Profiling，采集调用之后的数据。重复 Start 不用于扩展采集设备或更新配置，需 Stop 后按目标配置重新 Start。
- [aclprofStop](aclprof_stop.md)：按与 Start 一致的配置停止本次 Profiling 采集，与 Start 配对；初始化生命周期结束另用 Finalize。
- [aclprofFinalize](aclprof_finalize.md)：结束 Profiling 初始化生命周期，与 aclprofInit 配对，建议只调用一次；与单次采集的 Stop 区分。
- [aclprofCreateStamp](aclprof_create_stamp.md)：在 Profiling Start 之后创建 msproftx Stamp，供瞬时标记或时间区间打点使用，须与 DestroyStamp 配对。
- [aclprofSetStampTraceMessage](aclprof_set_stamp_trace_message.md)：为 msproftx 事件标记携带字符串描述。
- [aclprofMark](aclprof_mark.md)：msproftx 标记瞬时事件，记录当前时间戳。
- [aclprofMarkEx](aclprof_mark_ex.md)：向 Stream 下发打点任务，关联 Host 与 Device 打点。消息最多 127 个字符，msgLen 按字节计算。
- [aclprofPush](aclprof_push.md)：以 Stamp 开始 msproftx 计时，在同一线程调用 aclprofPop 记录结束时间并上报。
- [aclprofPop](aclprof_pop.md)：在与 Push 相同的线程结束 msproftx 时间区间并记录结束时间戳；跨线程区间应使用 RangeStart/RangeStop。
- [aclprofRangeStart](aclprof_range_start.md)：开始 msproftx 计时区间，通过 rangeId 与 aclprofRangeStop 配对，支持在另一线程结束。标识可复用。
- [aclprofRangeStop](aclprof_range_stop.md)：按 RangeStart 返回的 rangeId 结束 msproftx 时间区间，支持在另一线程完成结束记录。
- [aclprofRangePushEx](aclprof_range_push_ex.md)：在 aclrt 和 <<<>>> 场景下，于算子加载前缓存 Tensor 信息，配合 aclprofRangePop 上报。
- [aclprofRangePop](aclprof_range_pop.md)：与 aclprofRangePushEx 配对，在算子加载后上报缓存的 Tensor 信息。
- [aclprofDestroyStamp](aclprof_destroy_stamp.md)：释放 msproftx Stamp，与 CreateStamp 配对；须在 aclprofStop 停止采集前调用。
- [aclprofStr2Id](aclprof_str2id.md)：将字符串转换为哈希 ID，用于 msproftx 标记。
- [aclprofModelSubscribe](aclprof_model_subscribe.md)：按模型 ID 和订阅配置采集算子名称、类型、耗时；须与 UnSubscribe 配对，不能与 Init/Start/Stop/Finalize 采集流程混用。
- [aclprofModelUnSubscribe](aclprof_model_unsubscribe.md)：取消订阅算子的基本信息。
- [aclprofGetOpDescSize](aclprof_get_op_desc_size.md)：获取单个算子数据结构的大小，用于内存申请。
- [aclprofGetOpNum](aclprof_get_op_num.md)：获取指定内存中算子的数量。
- [aclprofGetOpTypeLen](aclprof_get_op_type_len.md)：查询保存算子类型名称所需的字节数，包含字符串末尾的空字符。
- [aclprofGetOpType](aclprof_get_op_type.md)：读取指定算子类型名称。按 aclprofGetOpTypeLen 输出的字节数分配缓冲区，长度包含末尾空字符。
- [aclprofGetOpNameLen](aclprof_get_op_name_len.md)：查询保存算子名称所需的字节数，包含字符串末尾的空字符。
- [aclprofGetOpName](aclprof_get_op_name.md)：读取指定算子名称。按 aclprofGetOpNameLen 输出的字节数分配缓冲区，长度包含末尾空字符。
- [aclprofGetOpStart](aclprof_get_op_start.md)：从订阅数据中获取指定算子的开始时间戳，单位为纳秒（ns）。
- [aclprofGetOpEnd](aclprof_get_op_end.md)：从订阅数据中获取指定算子的结束时间戳，单位为纳秒（ns）。
- [aclprofGetOpDuration](aclprof_get_op_duration.md)：从订阅数据中获取指定算子的执行耗时，单位为纳秒（ns）。
- [aclprofGetModelId](aclprof_get_model_id.md)：从有效订阅数据中按算子索引获取模型 ID，不能用返回值非零判断查询成功。
- [aclprofGetOpFlag](aclprof_get_op_flag.md)：识别订阅节点属于算子、子图还是算子线程。解析器遇到空数据指针或越界索引时返回 ACL_SUBSCRIBE_NONE。
- [aclprofGetOpAttriValue](aclprof_get_op_attri_value.md)：查询算子线程节点的线程 ID 属性。返回共享存储中的字符串，判空后应及时复制。
- [aclprof_get_step_timestamp.md](aclprof_get_step_timestamp.md)：在单算子模型训练中标记迭代开始或结束，供 Profiling 解析迭代。同一个 stepInfo 的开始和结束标记各只能设置一次。
- [aclrtProfTrace](aclrt_prof_trace.md)：在网络指定位置下发自定义 Profiling 打点（异步）。
