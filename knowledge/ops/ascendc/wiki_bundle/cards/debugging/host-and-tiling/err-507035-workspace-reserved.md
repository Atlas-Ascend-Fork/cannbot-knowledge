---
title: 写 workspace 就报 507035 errcode 95：先核对声明大小，再核对取址方式
summary: kernel 写 workspace 后流同步报 507035，plog errcode 95 表示 MTE 的 DDR 地址越界。多数情况是 tiling 声明的 workspaceSize 只含用户字节，而用户区排在系统保留区之后，950 上保留 16MB。REGISTER_NONE_TILING 模式下框架 wrapper 把用户段偏移保留区大小，host 少报时全部用例一起失败。声明改成系统工作区加用户字节；纯 AIV kernel 还有一类取址问题。
use_when:
  - plog 的 errorStr 是 The DDR address of the MTE instruction is out of range
  - tiling 里 workspaces[0] 只填了用户缓冲的字节数，或保留区常量照抄了别的架构
  - 不碰 workspace 的路径正常，加上一次 workspace 写入就崩
  - kernel 从 MIX 改写成纯 AIV 后，写 workspace 开始失败
platforms: [910, 310p, 310b, a2, a3, 950]
exec_model: []
scope: [host, kernel]
tags: [domain/workspace, symptom/device-error, symptom/crash, mechanism/workspace-reserved, mechanism/address-space, technique/probe, technique/read-plog, api/GetUserWorkspace, api/GetLibApiWorkSpaceSize, api/REGISTER_NONE_TILING, tool/plog, error/507035]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/register_none_tiling_reserved_workspace_507035.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/mte_ddr_507035_workspace_reserved_region.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/kernel_workspace_param_direct_bind_507035.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/pure_aiv_workspace_write_507035.md
---

# 写 workspace 就报 507035 errcode 95：先核对声明大小，再核对取址方式

## 适用条件

- aclnn 自定义算子，kernel 需要用户 workspace 做中间缓冲（累加、跨核部分和等），并在其中用 MTE 或标量读写。不用 workspace 的算子（`workspaces[0] = 0`）没有这个问题。REGISTER_NONE_TILING 工程（无 TilingFunc，host 只在 GetWorkspaceSize 设 workspaces[0]）走的是同一保留区布局，一并适用。
- 声明大小的机制在 Ascend 950 上经四条独立联调确认（CANN 9.0.0-beta.2、9.1.0、9.2.0）。其他架构的保留区大小取自 CANN 头文件，机制相同，没有上板验证。
- 不覆盖 `aclnnGetWorkspaceSize` 返回 0 导致空指针的情况，那种情况在 plog 里表现为没有对应的 DevMalloc 记录，见 [507035 向量核异常排查](../runtime-faults/err-507035-plog-triage.md)。也不覆盖 REGISTER_TILING 且 TilingFunc 已显式处理 workspace 的算子，那条路径未验证。

## 要点

**布局。** tiling 用 `context->GetWorkspaceSizes(1)` 声明的大小要覆盖系统保留区和用户区两段，kernel 里用户区的地址是系统工作区基址加 `RESERVED_WORKSPACE`。只声明用户字节时，写入落在调用方的分配范围之外。

实测数据：plog 里 host 传入的 workspace 基址是 0x12000001b000，kernel 里打印出的 workspace 指针是 0x12000101b000，相差 0x1000000，正好 16MB。声明改成 16MB 加用户字节后，同一条写操作恢复正常。

**声明用平台 API，不手写常量。**

```cpp
auto sysWorkspaceSize = ascendcPlatform.GetLibApiWorkSpaceSize();
workspaces[0] = userWorkspaceBytes + static_cast<size_t>(sysWorkspaceSize);
```

`GetLibApiWorkSpaceSize()` 的返回值没有单独打印核对过，它来自平台对象，不需要随架构同步常量。一定要手写时按 `kernel_utils_constants.h` 对齐目标架构的取值，照抄别的架构同样会出错：一个算子在 950 上自定了 2MB 常量，全部参与核同时报 errcode 95，ST 进程段错误。

| `__NPU_ARCH__` | 对应产品 | RESERVED_WORKSPACE |
| --- | --- | --- |
| 1001 | Ascend 910 | 2MB |
| 2002 | 310P | 2MB |
| 2201 | 910B、910_93 | 16MB |
| 3002 | 310B | 16MB |
| 3510 | 950 | 16MB |
| 5102 | 未注明 | 16MB |

**REGISTER_NONE_TILING 模式的传导链。** 无 TilingFunc 注册时，框架生成的 wrapper 调 `SetSysWorkspaceForce(workspace)` 把起始段留作系统保留区，再按 `usrWorkspace = workspace + AscendC::RESERVED_WORKSPACE` 算出用户段并作为 workspace 形参传给 kernel。host 在 GetWorkspaceSize 里把 workspaces[0] 声明成 2MB 加用户量、而目标架构保留 16MB 时，usrWorkspace 落在分配范围外约 14MB，kernel 一写就 GM 越界。这条路径的指纹是全部用例不分 shape 与 dtype 一起报 507035，系统性的全败。在 2MB 基础上添减数值没有出路，直接改成目标架构的保留区常量。kernel 写 workspace 形参就是写用户段，是正确写法，修 kernel 无效。

**取址。** 带 `REGIST_MATMUL_OBJ` 的 kernel 里实测，workspace 入参、`GetUserWorkspace(workspace)` 的返回值和用户区基址是同一个地址，系统工作区在它前面 16MB。纯 AIV kernel（没有 `REGIST_MATMUL_OBJ`，taskRation 为 0:1）要多留个心眼：arch3510 上 `GetUserWorkspace` 不使用传入的参数，基址取自 `__get_kfc_workspace_addr()`，这个地址平时由 `REGIST_CUBE_OBJ` 设置。

**判别顺序。**

1. 最小用例复现：aclnn 调用返回 0，`aclrtSynchronizeStream` 返回 507035，说明错误发生在 kernel 执行期。
2. plog 的 errcode：95 是 MTE 的 DDR 地址越界，264 是标量访问 GM 的地址无效。
3. 对照：只写输出张量正常，只写 workspace 就崩，问题在 workspace 指针。
4. 核对声明：workspaceSize 是否含系统工作区。plog 里 `DevMalloc` 记录的尺寸能直接看出实际分配了多少。
5. 把写长度改成 1 个元素。仍然崩，说明和长度无关，是基址越界。

**崩溃出现的位置有迷惑性。** MTE 异步上报：写指令之后的 `WaitFlag` 正常返回，崩溃浮现在后面的 `SyncAll()` 或 `PipeBarrier<PIPE_ALL>()`。把屏障换掉、把 Cast 换成都试过，没有用，越界的写才是原因。

**纯 AIV 仍然写不进去时。** 各种取址都试过仍然失败，已验证的出路是让算法不依赖 workspace：中间量留在 UB、分两遍重算，或者借用输出 y 的开头暂存（在 CopyOut 覆盖之前读回）。`GetSysWorkSpacePtr()` 指向的系统工作区容量很小，每核 64KB 就溢出，只能应急。

## 验证与边界

- 声明加上系统工作区后，一个从 MIX 重写成纯 AIV 的算子 5 个用例从全部 507035 变为全部通过（CANN 9.2.0）。
- 自定 2MB 常量的算子改成 16MB 后 errcode 95 消失（CANN 9.1.0）。
- REGISTER_NONE_TILING 场景（CANN 9.0.0-beta.2）实测 18 个用例全败，2MB 与 16MB 的错配由 host 源码和 CANN 头文件坐实；该场景的修后回归没有记录，改完自行跑回归确认。
- 头文件的 CPU 仿真分支里 GetUserWorkspace 直接返回传入的 workspace，不做保留区偏移；这类错配只在真机现形，CPU 仿真通过不能排除本问题。
- 纯 AIV 写失败的算子（CANN 9.1.0）里，声明加上 16MB 后大 workspace 用例仍然崩，小 workspace 用例不崩但结果错误。它和上面修好的纯 AIV 算子差在哪里没有定位清楚，可能是 CANN 版本，也可能是 workspace 规模，换版本后先重新验证。
- `GetUserWorkspace` 不使用入参这一点来自 CANN 9.1.0 的 `kernel_operator_common_impl.h`，其他版本的实现没有核对。
- kernel 里打印 64 位地址时拆成高低两个 32 位分别打印，`%lx` 单次输出不可靠。
- 用 kernel 二进制文件名里的哈希判断是否重新编译过不可靠，哈希由算子名和配置派生；看时间戳或比对 md5。

## 来源与关联

- 来源：mte_ddr_507035_workspace_reserved_region.md、kernel_workspace_param_direct_bind_507035.md、pure_aiv_workspace_write_507035.md（`ops/ascendc/runbooks/runtime/`）；register_none_tiling_reserved_workspace_507035.md（`ops/ascendc/runbooks/compilation/`），支持 REGISTER_NONE_TILING 的 wrapper 传导链、保留区常量表与全败指纹。
- plog 的打开方法和 errcode 95、264 的含义见 [507035 向量核异常排查](../runtime-faults/err-507035-plog-triage.md)。
