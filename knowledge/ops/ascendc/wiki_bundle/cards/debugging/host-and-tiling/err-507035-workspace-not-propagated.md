---
title: tiling 声明的 workspace 没到达 kernel：L2 不传导、总量取 max、OP_WORKSPACE 覆盖
summary: kernel 按 tiling 布局写 workspace 却崩溃时，先核对声明链路的三处缺口。手写 aclnn L2 的 GetWorkspaceSize 只回 executor 固定小值，不含 TilingFunc 写入的量；工程化路径的总量写成 max(usr, sys) 而框架按求和偏移；launcher 宏 OP_WORKSPACE(常量) 覆盖动态声明。三者都表现为 errcode 95 或 264、流同步 507035。
use_when:
  - TilingFunc 打印的 currentWorkspace[0] 是几十万字节，aclnn 两段式返回的 workspaceSize 却是 512 或 0
  - ST 输出 workspaceSize=0 加 [WARN] workspaceSize=0, allocated 4096 bytes fallback
  - plog 报 The DDR address of the MTE instruction is out of range 或 errcode 264，host tiling 里总量写的是 max
  - launcher 宏里加了 OP_WORKSPACE 之后，原本非零的 workspaceSize 变成 0
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/workspace, symptom/device-error, mechanism/workspace-reserved, mechanism/address-space, technique/probe, api/GetWorkspaceSizes, api/GetLibApiWorkSpaceSize, api/OP_WORKSPACE, tool/plog, error/507035, error/95, error/264]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/aclnn_l2_tiling_workspace_gap_507035.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/host_tiling_workspace_sum_not_max.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/op_workspace_constant_overrides_dynamic_ws.md
---

# tiling 声明的 workspace 没到达 kernel：L2 不传导、总量取 max、OP_WORKSPACE 覆盖

## 适用条件

- 自定义算子声明了非零 workspace、kernel 按 tiling 侧的大小写 GM workspace 的场景。三处缺口相互独立，也可能叠加，逐条核对。
- 实测平台：L2 不传导在 950（arch3510）的 CANN 9.1.0 与 9.2.0 两条独立链路实测；OP_WORKSPACE 覆盖在 950、CANN 9.1.0 受控前后对照实测；求和契约来自官方 workspace 文档与代码审查，按机制各平台适用，未单独上板复现。
- 不覆盖 autogen 生成的 L2 API（其内部已正确执行 tiling 并回写 workspace 大小）；固定大小 workspace 且 tiling 不做动态声明的算子里，OP_WORKSPACE 常量是正常用法。

## 要点

**先做两侧对照，判定缺在哪一段。** TilingFunc 里打印 `currentWorkspace[0]`，L2 的 GetWorkspaceSize 阶段打印最终返回值，再开 plog 用 DevMalloc 对账实际分配：

| 现象 | 缺口 |
| --- | --- |
| tiling 侧 626688，L2 返回 512 或 0 | 手写 L2 只回 `uniqueExecutor->GetWorkspaceSize()`，不含 tiling 声明 |
| DevMalloc 对账只有 size=64（tiling data） | workspace 从未分配，L2 返回 0 被测试侧静默成 nullptr |
| errorStr 是 The DDR address of the MTE instruction is out of range，host 总量写的是 max | 少配总量，用户区被系统区偏移削掉（errcode 95、507015 类） |
| 所有核 errcode 264，The address for scalar to access GM is invalid | 分配过小，kernel 按 tiling 布局越界写 |
| 加 OP_WORKSPACE(常量) 后 workspaceSize 变 0 | 宏覆盖了 tiling 动态声明 |

**缺口一：手写 L2 不传导。** 根因链：TilingFunc 正确写入 `currentWorkspace[0]`（调试打印可证），但手写 `aclnnXxxGetWorkspaceSize` 只做 `*workspaceSize = uniqueExecutor->GetWorkspaceSize()`，该值是 executor 固定的 512 字节，不含 tiling 声明。autogen 生成的 L2 内部用 `NnopbaseRunForWorkspace` 执行 TilingFunc 并回写，手写版本缺这一步。测试侧 `if (workspaceSize > 0) aclrtMalloc(...)` 的惯用写法把返回 0 静默化成 nullptr 传入。

手写 L2 下没有已验证的正向修复，两条已验证的规避：

- 输出别名：跨核部分和等中间量改绑输出 GM，Phase 2 在 CopyOut 覆盖之前读回，SyncAll 保证跨核顺序。前提是输出元素数不少于中间结果，且 fp16、bf16 输出时读回方按 float 位模式解释；输出紧张时禁用。
- 禁用大 workspace 路径：tiling 开关置 false 使声明归零，kernel 保留代码不触发。

两条失败路线不要重试：dlsym 或 extern "C" 直接调用 NnopbaseRunForWorkspace，三种写法全部让测试程序第一个用例即段错误（内部符号无签名与 ABI 保证）；在 L2 里手动复算 tiling 公式，分配能到位但双份维护必然失同步，已回退。

**缺口二：总量写成 max。** 工程化 op-build 路径（GetWorkspaceSizes、msopgen、GE）下，框架在 kernel 入口把 workspace 指针前移越过系统区，kernel 形参已经是用户段起点，所以 host 必须声明求和。写成 `max(usrSize, sysWorkspace)` 时用户区只剩 max 减 sys（sys 更大时为 0），第一次写用户区的 MTE 就报 DDR 越界，报文容易被误读成 DataCopy 对齐问题：

```cpp
size_t* ws = context->GetWorkspaceSizes(1);
size_t sysWorkspace = static_cast<size_t>(plat.GetLibApiWorkSpaceSize());
ws[0] = usrWsBytes + sysWorkspace;   // 求和，不能取 max
```

检测：grep op_host 的 tiling 里 `max(.*libApi)` 或三目式 `(wsBytes > libApi) ? wsBytes : libApi`，任何非求和的总赋值都是缺陷。

**缺口三：OP_WORKSPACE 常量覆盖动态声明。** 在 `ADD_TO_LAUNCHER_LIST_AICORE` 里追加 `OP_WORKSPACE(static_cast<uint64_t>(0))`（意图是显式声明槽位）后，ST 的 workspaceSize 从 29184 变 0 并触发 4096 字节 fallback 分配；移除宏、重装后恢复。处理原则：workspace 大小只保留一个来源，tiling 的 GetWorkspaceSizes 或 OP_WORKSPACE 常量，二选一。

**共同纪律。** ST 验证声明链路时打印实际 workspaceSize 与 tiling 预期对照，覆盖为 0 立刻可见；同一用例从静默 mismatch 升级成硬性 507035，通常意味着新引入的写入路径（workspace）越界，而不是原精度问题恶化。看到 264 加 507035，先核对所有 GM_ADDR 参数的实际分配大小，不要先怀疑 kernel 指针算术，也不要重装驱动换板子。

## 验证与边界

- 缺口一实测：softmax Group 分支 34 例全败，输出别名后 34/34 通过、其余分支无回归；TopK 非末维 5 例全败（此前同用例是静默 mismatch），errcode 264，禁用大 workspace 后 50/50 通过、UT 53/53 无回归。均在 Ascend 950PR。
- 512 字节固定值是 CANN 9.1.0 该环境的实测值，推测为 executor 最小 workspace；其他版本数值可能不同，任何版本都应先做两侧对照再信任。
- 形态为返回 0 的那类算子，tiling 声明为何没有进入 L2 返回值的断点未追明，只确认现象同构。
- 缺口二依据官方文档契约 `currentWorkspace[0] = usrSize + sysWorkspaceSize` 与实现审查，未单独上板复现；报错形态（errcode 95、507015 类）取自文档与同族实测。
- 缺口三是加、删宏各一次的前后对照；覆盖语义是赋值覆盖还是取优未展开宏验证，非 0 常量的行为未测试。
- NnopbaseRunForWorkspace 段错误的根因未查明，不排除特定调用顺序下可用，当前按禁用处理。

## 来源与关联

- 来源：aclnn_l2_tiling_workspace_gap_507035.md、host_tiling_workspace_sum_not_max.md、op_workspace_constant_overrides_dynamic_ws.md（均在 `ops/ascendc/runbooks/compilation/`），分别支持 L2 传导缺口与规避路线、求和契约、OP_WORKSPACE 覆盖行为。
- 声明大小还需包含系统保留区的原因与常量表见 [写 workspace 就报 507035 errcode 95](err-507035-workspace-reserved.md)；plog 的打开方法与 DevMalloc 对账见 [507035 向量核异常排查](../runtime-faults/err-507035-plog-triage.md)。
