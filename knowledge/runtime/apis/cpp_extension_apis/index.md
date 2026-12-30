# Runtime C++ 扩展 API

CANN Runtime C++ 扩展接口（C++ 重载/模板封装）：为 C++ 场景提供类型安全的简化 API，内部调用对应 C 接口实现。适用于 C++ 程序。

## 同步与调度简化接口

- [aclrtSynchronizeDevice](aclrt_synchronize_device.md)：C++ 带超时的 Device 同步封装，阻塞 Host 当前线程，等待当前 Context 中参与同步的 Stream 完成。
- [aclrtSynchronizeStream](aclrt_synchronize_stream.md)：C++ 带 timeout 的 Stream 同步封装，调用 aclrtSynchronizeStreamWithTimeout；-1 永久等待，正值为毫秒超时。
- [aclrtSynchronizeEvent](aclrt_synchronize_event.md)：C++ 带 timeout 的 Event 同步封装，阻塞当前 Host 线程等待捕获任务完成；-1 永久等待，正值以毫秒计。
- [aclrtStreamWaitEvent](aclrt_stream_wait_event.md)：C++ 三参数封装，在指定 Stream 上异步等待 Event。超时按毫秒设置，310P 和早期 910 不支持指定具体时长。
- [aclrtCreateStream](aclrt_create_stream.md)：C++ Stream 创建封装，按 priority 和 flag 调用 aclrtCreateStreamWithConfig。优先级取值为 0 至 7，数值越小优先级越高。
- [aclrtSetOpExecuteTimeOut](aclrt_set_op_execute_time_out.md)：C++ 双参数算子超时封装，以微秒设置并返回实际生效值。任务自身超时优先，传 0 时部分 AI Core 场景永不超时。
- [aclrtCreateEvent](aclrt_create_event.md)：C++ 双参数重载，调用 aclrtCreateEventExWithFlag。可用于计时、同步、进度跟踪或 IPC，IPC 标志须单独使用。

## 内存分配与拷贝模板接口

- [aclrtMalloc](aclrt_malloc.md)：C++ 模板调用 aclrtMallocWithCfg 申请 Device 内存，省略 policy 时使用 ACL_MEM_MALLOC_HUGE_FIRST。
- [aclrtMallocHost](aclrt_malloc_host.md)：C++ 模板调用 aclrtMallocHostWithCfg 申请 Host 内存。310B 的 Ascend RC 形态和 310P 的 Control CPU 开放形态需自行保证 64 字节对齐。
- [aclrtMemcpy](aclrt_memcpy.md)：C++ 模板通过同名 C 接口同步复制内存。kind 须传入与复制场景匹配的有效枚举值。
- [aclrtMemcpyAsync](aclrt_memcpy_async.md)：C++ 类型化指针的内存复制模板，内部调用同名 C 接口。EP 形态下不支持异步 H2H 复制。
- [aclrtMemcpy2d](aclrt_memcpy2d.md)：C++ 模板按行同步复制二维矩阵，源、目的行间距 pitch 和每行宽度 width 均以字节为单位。
- [aclrtMemcpy2dAsync](aclrt_memcpy2d_async.md)：C++ 二维异步复制模板，支持类型化指针，可指定 Stream，内部调用同名 C 接口。
- [aclrtMemcpyBatch](aclrt_memcpy_batch.md)：C++ 批量同步内存复制，支持统一或分组设置复制属性。两个重载均调用 aclrtMemcpyBatchV2，忽略可选的 failIndex，不回填失败下标。
- [aclrtMemcpyBatchAsync](aclrt_memcpy_batch_async.md)：C++ 批量内存复制模板，支持统一或分组设置复制属性，可选用带 failIndex 的重载定位出错项。使用锁页 Host 内存或在 Ascend 950 上启用机密计算（CC）时，需同步 Stream 确认整批完成。

## 指针与 Host 内存管理模板接口

- [aclrtPointerGetAttributes](aclrt_pointer_get_attributes.md)：C++ 模板查询指针的 Host/Device 位置、页表大小等属性；不能传 Host 注册映射得到的 Device 地址。
- [aclrtHostRegister](aclrt_host_register.md)：C++ Host 内存注册模板：type 重载直接返回 Device 指针，flag 重载支持映射或将非锁页内存注册为锁页内存。
- [aclrtHostGetDevicePointer](aclrt_host_get_device_pointer.md)：C++ 模板根据已注册的 Host 指针获取同类型的 Device 映射指针；预留 flag 必须为 0。
- [aclrtHostUnregister](aclrt_host_unregister.md)：C++ 模板使用注册时的 Host 地址取消内存注册，与 aclrtHostRegister 或 aclrtHostRegisterV2 配对。

## 统一虚拟内存（UVM）模板接口

- [aclrtMemAllocManaged](aclrt_mem_alloc_managed.md)：C++ 模板申请统一虚拟内存（UVM），返回类型化指针。预留接口，暂不支持。
- [aclrtMemManagedPrefetchAsync](aclrt_mem_managed_prefetch_async.md)：C++ 模板在指定 Stream 上异步预取单段 UVM 内存。预留接口，暂不支持。
- [aclrtMemManagedPrefetchBatchAsync](aclrt_mem_managed_prefetch_batch_async.md)：C++ 模板批量异步预取 UVM 内存，可共用目标位置或按索引分组。预留接口，暂不支持。

## Device 变量操作模板接口

- [aclrtGetSymbolAddress](aclrt_get_symbol_address.md)：C++ 模板按 __gm__ 变量名获取 Device 地址，用于 Ascend C 混合编译；地址仅在当前 Device 有效。
- [aclrtGetSymbolSize](aclrt_get_symbol_size.md)：C++ 模板按 __gm__ 变量名查询 Device 变量占用的字节数，用于 Ascend C 混合编译场景。
- [aclrtMemcpyFromSymbol](aclrt_memcpy_from_symbol.md)：C++ 模板按 __gm__ 变量名及偏移，将 Device 变量同步读到 Host；offset 与 count 之和须在变量范围内。
- [aclrtMemcpyFromSymbolAsync](aclrt_memcpy_from_symbol_async.md)：C++ 模板按 __gm__ 变量名将 Device 数据读到 Host，指定偏移和 Stream；Host 锁页内存下异步，非锁页下同步返回。
- [aclrtMemcpyToSymbol](aclrt_memcpy_to_symbol.md)：C++ 模板按 __gm__ 变量名及偏移，将 Host 数据同步写入 Device 变量；offset 与 count 之和须在变量范围内。
- [aclrtMemcpyToSymbolAsync](aclrt_memcpy_to_symbol_async.md)：C++ 模板按 __gm__ 变量名将 Host 数据写入 Device，指定偏移和 Stream；Host 锁页内存下异步，非锁页下同步返回。
