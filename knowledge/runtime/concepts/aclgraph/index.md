# ACL Graph（流捕获）

ACL Graph 特性的概念卡：将 Stream 任务序列捕获为可复用图、下沉 Device 执行以减少 Host 下发开销。实现行为以卡片引用的源码为准，设计文档仅作导读。

- [ACL Graph 捕获-执行分离模型与整体架构](overview.md)：说明流捕获、构建和执行三个阶段，以及 CaptureSession、CaptureModel、级联流、任务组与跨流依赖。
- [ACL Graph 单流捕获与级联流机制](stream_capture_mechanism.md)：说明单流捕获、级联流扩展的容量限制，以及 Software SQ 的 SQ/CQ 绑定、复用和释放。
- [ACL Graph 捕获模式与状态机](capture_modes_and_status.md)：说明不安全操作的限制范围、结束捕获的线程约束，以及 Stream 和 CaptureModel 两级状态判定。
- [ACL Graph 跨流捕获与 Event 同步](cross_stream_and_events.md)：ACL Graph 通过 Event 建立跨流捕获依赖。显式添加的流和执行流在图执行前后通过 Event 双向同步，图结束通知另用 Notify。
- [ACL Graph TaskGroup 任务组与模型更新](task_group_and_update.md)：区分任务组更新和模型级参数更新，说明同一任务组的并发限制、运行状态检查和外部 Event Record 的更新顺序。
- [ACL Graph 条件控制流（IF/WHILE/SWITCH）与子模型](conditional_control_flow.md)：说明 IF、WHILE、SWITCH 的分支数量、条件值初始化和结束父图捕获的条件。
