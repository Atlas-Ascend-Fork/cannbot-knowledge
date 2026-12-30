# 概念

CANN Runtime 核心层的架构与机制概念卡。实现行为以卡片引用的源码为准，设计文档仅作导读。

- [Runtime 分层架构与进程/对象模型](layered_architecture.md)：API/Feature/Core/Driver 四层结构、rt*/aclrt*/aclmdlRI* 三类接口前缀，Runtime 单例→Device→Context→Stream 对象模型；Primary Context 与 Device 按 [Device][TS] 维护，"每个设备一个 Primary Context"仅为单 TS 简化。
- [Stream SQ/CQ 异步执行与任务回收机制](stream_sqcq_async_mechanism.md)：说明 Stars 平台的阻塞等待与 SQ head 轮询、关注任务回收、正常 Event 的 CQE 和停止流的清理要求。
- [Context 线程关联与 Primary Context 引用计数模型](context_thread_binding_model.md)：默认/用户两类 Context 形态、经 TLS（curCtx_/curRef_）的线程关联、Primary Context 按 [Device][TS] 引用计数复用，以及 6 态生命周期状态机与 USER/INTERNAL 访问模式。
- [Device 生命周期、资源池与回收线程](device_lifecycle_and_resources.md)：说明 Device 的 Init、Start、Stop、引用计数、资源池和任务回收线程的唤醒条件。
- [Memory 分配策略、拷贝语义与虚拟内存模型](memory_allocation_model.md)：说明分配策略、内存池、虚拟内存与 IPC 共享，区分 H2D/D2H、H2H 复制和二维复制的约束。
- [Task 任务类型、资源管理与下发回收模型](task_management_model.md)：Runtime 以 TaskInfo 表示任务，按芯片和任务类型注册处理函数。以 Event 为例说明任务分配、SQE 构造、完成处理及发送与回收分离的条件。
- [Event 跨流与跨进程同步机制](event_synchronization_model.md)：Event 在 Stream 记录位置、其他 Stream 等待实现跨流同步，支持 Host 阻塞 Synchronize、状态查询、计时与 IPC 跨进程同步，Event Flag 决定创建分支与同步行为。
- [Kernel 二进制加载与执行模型](kernel_program_loading_model.md)：说明按名称查找 Kernel 及设备加载时机。按标识查找的 aclrtBinaryGetFunctionByEntry 为预留接口，暂不支持。

- [ACL Graph（流捕获）](aclgraph/index.md)：共 6 张知识卡，覆盖 ACL Graph 的捕获-执行分离模型与架构、单流/级联流捕获、捕获模式与状态机、跨流 Event 同步、TaskGroup 与模型更新，以及 IF/WHILE/SWITCH 条件控制流。
