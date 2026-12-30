# Notify 管理 API

CANN Runtime Notify 与 CntNotify（计数型通知）管理接口：创建、记录、等待/重置、跨进程共享与白名单。

- [aclrtCreateNotify](aclrt_create_notify.md)：创建 Notify，支持 Host/Device 使用 flag。
- [aclrtDestroyNotify](aclrt_destroy_notify.md)：销毁 Notify。IPC Notify 需所有涉及进程都销毁后才真正释放。
- [aclrtRecordNotify](aclrt_record_notify.md)：在指定 Stream 上记录一个 Notify。异步接口，与 aclrtWaitAndResetNotify 配合实现多 Stream 同步。
- [aclrtWaitAndResetNotify](aclrt_wait_and_reset_notify.md)：向指定 Stream 异步下发 Notify 等待任务，等待完成后复位 Notify。timeout 单位为毫秒，0 表示永久等待。
- [aclrtGetNotifyId](aclrt_get_notify_id.md)：获取指定 Notify 的 ID。
- [aclrtNotifyBatchReset](aclrt_notify_batch_reset.md)：批量复位 Notify。
- [aclrtNotifyGetExportKey](aclrt_notify_get_export_key.md)：将 Notify 设为 IPC Notify 并导出共享名称 key。
- [aclrtNotifyImportByKey](aclrt_notify_import_by_key.md)：在本进程中获取 key 的信息，返回本进程可使用的 Notify 指针。可请求开启对端 Device 的 Notify 访问。
- [aclrtNotifySetImportPid](aclrt_notify_set_import_pid.md)：设置共享 Notify 的进程白名单。
- [aclrtNotifySetImportPidInterServer](aclrt_notify_set_import_pid_inter_server.md)：为 Atlas A3 超节点产品设置共享 Notify 的进程白名单。数组每个元素仅支持一个 PID。
- [aclrtCntNotifyCreate](aclrt_cnt_notify_create.md)：创建利用计数值实现任务间同步的 CntNotify，计数范围为 1 至 UINT32_MAX；普通 Notify 仅支持计数值 1，仅 Ascend 950PR/950DT 支持 CntNotify。
- [aclrtCntNotifyDestroy](aclrt_cnt_notify_destroy.md)：销毁计数型 Notify（CntNotify）。仅 950 平台支持。
- [aclrtCntNotifyRecord](aclrt_cnt_notify_record.md)：在指定 Stream 上记录 CntNotify。异步接口。
- [aclrtCntNotifyWaitWithTimeout](aclrt_cnt_notify_wait_with_timeout.md)：阻塞 Stream 直到 CntNotify 完成。异步接口。
- [aclrtCntNotifyReset](aclrt_cnt_notify_reset.md)：将 CntNotify 计数值复位为 0。异步接口。
- [aclrtCntNotifyGetId](aclrt_cnt_notify_get_id.md)：获取 CntNotify 的 ID。仅 950 平台支持。
