# 异常处理 API

异常回调注册、错误信息查询、UCE 修复及任务中止接口。

- [aclrtSetExceptionInfoCallback（已废弃）](aclrt_set_exception_info_callback_deprecated.md)：注册异常信息回调（旧接口，改用 Register/Unregister 系列）。
- [aclrtExceptionInfoCallbackRegister](aclrt_exception_info_callback_register.md)：注册异常信息回调函数。
- [aclrtExceptionInfoCallbackUnregister](aclrt_exception_info_callback_unregister.md)：注销通过 aclrtExceptionInfoCallbackRegister 注册的进程级异常回调函数。
- [aclrtGetTaskIdFromExceptionInfo](aclrt_get_task_id_from_exception_info.md)：获取异常信息中的任务ID。在异常回调函数中调用，读取 aclrtExceptionInfo 结构体中的 Task ID 字段。
- [aclrtGetStreamIdFromExceptionInfo](aclrt_get_stream_id_from_exception_info.md)：获取异常信息中的Stream ID。在异常回调函数中调用，读取 aclrtExceptionInfo 结构体中的 Stream ID 字段。
- [aclrtGetThreadIdFromExceptionInfo](aclrt_get_thread_id_from_exception_info.md)：获取异常信息中的线程ID。在异常回调函数中调用，读取 aclrtExceptionInfo 结构体中的 Thread ID 字段。
- [aclrtGetDeviceIdFromExceptionInfo](aclrt_get_device_id_from_exception_info.md)：在异常回调中获取 Device ID。传入空指针也会返回 0xFFFFFFFF，不能仅凭该值判定 Device 异常。
- [aclrtGetErrorCodeFromExceptionInfo](aclrt_get_error_code_from_exception_info.md)：在异常回调中获取错误码。传入空指针也会返回 0xFFFFFFFF，不能仅凭该值判定 Device 异常。
- [aclrtPeekAtLastError](aclrt_peek_at_last_error.md)：查看上次错误（不清除）。
- [aclrtGetLastError](aclrt_get_last_error.md)：获取并清除上次错误。
- [aclrtGetMemUceInfo](aclrt_get_mem_uce_info.md)：获取发生内存 UCE（不可纠正错误）的虚拟地址和对应的内存长度。本接口为试验特性。
- [aclrtMemUceRepair](aclrt_mem_uce_repair.md)：修复发生内存 UCE（不可纠正错误）的虚拟地址。本接口为试验特性。
- [aclrtDeviceTaskAbort](aclrt_device_task_abort.md)：中止 Device 上的异常任务。
- [aclrtGetErrorVerbose](aclrt_get_error_verbose.md)：获取详细错误信息。
- [aclrtRepairError](aclrt_repair_error.md)：上报错误并触发修复流程。
- [aclrtSetDeviceTaskAbortCallback](aclrt_set_device_task_abort_callback.md)：注册任务中止回调函数。
