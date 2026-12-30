# 运行时配置 API

CANN Runtime 初始化/去初始化与运行时配置接口：aclInit 家族、系统参数与 Device/Stream 资源限制。

- [aclInit](acl_init.md)：初始化 ACL 环境。标准实现重复初始化会增加引用计数并返回 ACL_ERROR_REPEAT_INITIALIZE，此时不比较配置哈希。IPV350 需按次数配对调用 aclInit 和 aclFinalize。
- [aclFinalize](acl_finalize.md)：释放进程内 ACL 资源。标准实现一次清零初始化引用计数，IPV350 需与 aclInit 按次数配对。
- [aclFinalizeReference](acl_finalize_reference.md)：与 aclInit 成对使用，逐次释放初始化引用。释放最后一个引用时执行资源清理，可通过 refCount 获取剩余引用计数。
- [aclInitCallbackRegister](acl_init_callback_register.md)：注册初始化回调函数。在 aclInit 之前调用则在初始化时触发，在 aclInit 之后调用则立即触发。
- [aclInitCallbackUnRegister](acl_init_callback_un_register.md)：按注册类型与函数指针取消一条匹配的初始化回调注册。
- [aclFinalizeCallbackRegister](acl_finalize_callback_register.md)：注册去初始化回调函数。在 aclFinalize 之前调用，去初始化时触发。
- [aclFinalizeCallbackUnRegister](acl_finalize_callback_un_register.md)：按注册类型与函数指针取消一条匹配的去初始化回调注册。
- [aclrtSetSysParamOpt](aclrt_set_sys_param_opt.md)：设置当前进程的运行时参数，不改变各 Context 中的参数值。
- [aclrtGetSysParamOpt](aclrt_get_sys_param_opt.md)：查询当前进程的运行时参数。非预留参数未设置时，查询成功，默认值为 0。
- [aclrtGetDeviceResLimit](aclrt_get_device_res_limit.md)：获取当前进程的 Device 资源限制。
- [aclrtSetDeviceResLimit](aclrt_set_device_res_limit.md)：设置当前进程的 Device 资源限制。
- [aclrtResetDeviceResLimit](aclrt_reset_device_res_limit.md)：重置当前进程的 Device 资源限制。
- [aclrtGetStreamResLimit](aclrt_get_stream_res_limit.md)：获取指定 Stream 的 Device 资源限制。
- [aclrtSetStreamResLimit](aclrt_set_stream_res_limit.md)：设置指定 Stream 的 Device 资源限制。
- [aclrtResetStreamResLimit](aclrt_reset_stream_res_limit.md)：重置指定 Stream 的 Device 资源限制。重置后优先采用进程级限制，未设置时采用硬件默认值。
- [aclrtUseStreamResInCurrentThread](aclrt_use_stream_res_in_current_thread.md)：在当前线程中使用指定 Stream 上的 Device 资源限制。
- [aclrtUnuseStreamResInCurrentThread](aclrt_unuse_stream_res_in_current_thread.md)：在当前线程中取消使用指定 Stream 上的 Device 资源限制。
- [aclrtGetResInCurrentThread](aclrt_get_res_in_current_thread.md)：获取当前线程可使用的 Device 资源。
- [aclGetCannAttribute](acl_get_cann_attribute.md)：查询运行环境是否支持指定的 CANN 特性。
- [aclGetCannAttributeList](acl_get_cann_attribute_list.md)：查询运行环境中 CANN 软件和 AI 处理器支持的特性列表。
