# Device 管理 API

Device 指定、查询与 Reset 相关接口。

- [aclrtSetDevice](aclrt_set_device.md)：为当前线程指定 Device 并绑定默认 Context。普通 aclrtResetDevice 按调用次数配对，强制重置可一次释放。
- [aclrtResetDevice](aclrt_reset_device.md)：复位指定 Device，与 aclrtSetDevice 按次数配对。普通复位按 TS 槽位递减引用计数，计数归零后释放对应的默认 Context 和 Stream。
- [aclrtResetDeviceForce](aclrt_reset_device_force.md)：强制释放 Device 资源。
- [aclrtGetDevice](aclrt_get_device.md)：获取当前用户 Device ID。优先使用当前 Context，未取得有效 Context 时可回退到进程配置的默认 Device。
- [aclrtGetDeviceCount](aclrt_get_device_count.md)：获取可用 Device 数量；未启用 ASCEND_RT_VISIBLE_DEVICES 时向驱动查询，启用后使用可见集合的解析结果。
- [aclrtGetRunMode](aclrt_get_run_mode.md)：获取当前 AI 软件栈的运行模式，区分 ACL_HOST 与 ACL_DEVICE。Ascend 950、A3、A2 仅返回 ACL_HOST。
- [aclGetDeviceCapability](acl_get_device_capability.md)：查询对应 Device 的硬件规格大小。
- [aclplatformGetDeviceInfo](aclplatform_get_device_info.md)：查询 AI 处理器型号的硬件信息。

- [aclrtGetDeviceInfo](aclrt_get_device_info.md)：获取指定 Device 的指定属性；attr 为 aclrtDevAttr 枚举，内部分两条路径，可映射为 (moduleType, infoType) 的走向 rtGetDeviceInfo，其余走 Misc 分支，未识别的 attr 返回 ACL_ERROR_RT_PARAM_INVALID。

- [aclrtDeviceCanAccessPeer](aclrt_device_can_access_peer.md)：查询两个 Device 之间是否支持 P2P。调用成功时通过 canAccessPeer 区分可达与不可达，设备编号、运行模式或 Context 校验失败时返回错误。
- [aclrtDeviceEnablePeerAccess](aclrt_device_enable_peer_access.md)：开启当前 Device 到指定 peer Device 的单向 P2P 数据交互；flags 必须为 0，ACL 层取当前 Device 并把 peerDeviceId 转成物理 ID 后调用 rtEnableP2P，Device 级单向生效。
- [aclrtDeviceGetHostAtomicCapabilities](aclrt_device_get_host_atomic_capabilities.md)：查询 Device 与 Host 的原子操作能力。操作编号越界时返回参数错误，非 UB 拓扑下成功返回全零掩码。
- [aclrtDeviceGetLimit](aclrt_device_get_limit.md)：查询 SIMD、SIMT 的进程共享配置，或查询当前 Device 的 L2 Cache 持久化大小。后者仅 Ascend 950 支持。
- [aclrtDeviceGetP2PAtomicCapabilities](aclrt_device_get_p2p_atomic_capabilities.md)：查询同一 AI Server 内两个不同 Device 之间的原子操作能力。先校验操作编号再填充能力掩码，拓扑查询失败时返回错误。
- [aclrtDeviceGetStreamPriorityRange](aclrt_device_get_stream_priority_range.md)：查询 Stream 优先级范围，数值越小优先级越高。当前最高优先级为 0，最低为 7。
- [aclrtDeviceSetLimit](aclrt_device_set_limit.md)：设置 SIMD、SIMT 的进程共享配置，或设置当前 Device 的 L2 Cache 持久化大小。后者仅 Ascend 950 支持。
