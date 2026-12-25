---
title: 接口桩阶段的 tiling 失败：TilingFunc 未写 tiling 报 507035，padding 不解段错误
summary: 桩 kernel 冒烟时 GetWorkspaceSize 与 launch 都正常、aclrtSynchronizeStream 报 507035，先查 stub TilingFunc 是否调 GetTilingData 写过 tiling 字段。tiling 容量不足（opParaSize 小于 host 下发）只产生优雅报错而非崩溃，padding 补容量是必要的契约，但段错误要另查 host 侧还是设备侧。
use_when:
  - aclnn GetWorkspaceSize 与 launch 两步都 OK，aclrtSynchronizeStream 返回 507035，多 dtype 一致失败
  - kernel 是只有 InitSocState、REGISTER_TILING_DEFAULT、GET_TILING_DATA、PipeBarrier 的接口桩
  - aclnn 最小通路 Segfault（exit 139），kernel json 的 opParaSize 小于 host 下发的 sizeof(T)
  - 把 stub tiling 结构体 padding 到覆盖 host 结构后，段错误依旧
platforms: [950]
exec_model: []
scope: [host, kernel]
tags: [domain/tiling-data, symptom/device-error, symptom/crash, mechanism/uninitialized-memory, mechanism/tiling-data-layout, technique/probe, api/GetTilingData, api/REGISTER_TILING_DEFAULT, api/GET_TILING_DATA, tool/acl, error/507035, error/139]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/aclnn_507035_stub_tilingfunc_must_init_tiling_buffer.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/stub_tiling_padding_aclnn_segfault.md
---

# 接口桩阶段的 tiling 失败：TilingFunc 未写 tiling 报 507035，padding 不解段错误

## 适用条件

- aclnn 算子渐进式开发（tiling 先行、kernel 后行）的接口桩阶段：kernel 或 TilingFunc 只搭骨架不做算法。
- 两条结论都在 Ascend950（arch35）、CANN 9.1.0 实测。REGISTER_TILING_DEFAULT 与 GetTilingData 是跨架构通用 API，a2/a3 推断可迁移，未上板验证。
- 不覆盖已实现真实计算的 kernel 报 507035 的场景，那是真实越界或非法访问。

## 要点

**冒烟报 507035 时，先对齐 TilingFunc 是否写过 tiling。** 框架按 kernel 里 REGISTER_TILING_DEFAULT 的 struct 大小分配 tiling buffer，但初始化责任在 TilingFunc：必须调 `context->GetTilingData<T>()` 取指针并写入字段。stub TilingFunc 只设 BlockDim 与 workspace、不调 GetTilingData、不写任何字段时，buffer 未初始化，GET_TILING_DATA 读到未初始化数据，vector core 触发异常。即使 kernel 不使用 tilingData 的字段，buffer 也必须被写过。实测：11 dtype 冒烟全部 507035 且 `GOLD: NO_OUTPUT`，TilingFunc 补初始化后 11/11 通过，kernel 桩保持不动。

```cpp
// stub TilingFunc 的最小合法形态
TileWithAxisTilingData* tiling = context->GetTilingData<TileWithAxisTilingData>();
tiling->totalLength = totalLength;   // 至少写一个字段完成初始化
context->SetBlockDim(1);
```

对照 add_custom 模板（它调 GetTilingData 并写字段）能快速确认缺失。判别信号是系统性而非特定 case：launch 两步返回 OK、流同步才报 507035、所有 dtype 一致失败。曾怀疑 kernel 参数个数（4 对 5）或缺少 `KERNEL_TASK_TYPE_DEFAULT(KERNEL_TYPE_AIV_ONLY)`，经对照模板排除。

**容量不足与段错误是两类问题，先分侧。** 桩 kernel 注册的 tiling 结构小于 host 下发结构时（kernel json 的 opParaSize=20，host 写入 328 字节），`GetTilingData<T>()` 内部的 `GetCapacity() < sizeof(T)` 检查失败，退化为 GRAPH_FAILED 到 GetWorkspaceSize 报错、exit 255，属优雅报错。实测把 stub struct padding 到覆盖 host 最大档（opParaSize 560）后，capacity 检查通过，段错误依旧。本例段错误的真因在 host 侧：DoTilingAndSet 对 value 标量做 `std::memcpy` 时，value tensor 的 placement 是 kOnDeviceHbm，host 直接 memcpy 设备地址。两条失败路线按侧分流：

| 现象 | 层 | 下一步 |
| --- | --- | --- |
| exit 255 或 GetWorkspaceSize 报错 | 容量契约 | padding stub 或对齐 host 与 kernel 的 struct |
| exit 139，崩前有 host 侧 tiling/value 打印 | host 下发 | 查 GetTilingData 之外的标量读取，加 placement 守卫 |
| exit 139，launch OK、流同步或执行期无输出 | 设备执行 | 查 kernel 访问，含 tiling buffer 未初始化 |

**padding 仍是必要的容量契约，但别把它当段错误的修复。** 不 padding 时用例根本到不了执行段；padding 只保证 capacity 检查通过、设备 tiling 缓冲不被 host 写溢出。判别 opParaSize 直接读构建产物 json。反方向同样错：为"让 opParaSize 小"把 host tiling 结构体砍字段，host 下发字段是 kernel 计算所需，砍字段等于删数据；正确做法是 padding stub 而非削 host。

**误把 507035 当"空 kernel 硬件不接受"也是弯路。** 加无关计算逻辑掩盖，真正缺的是 tiling buffer 初始化。冒烟失败先与模板对齐 TilingFunc 写法，再怀疑 kernel 逻辑。

## 验证与边界

- 507035 条在 Ascend950（arch35）、CANN 9.1.0 的 TileWithAxis 接口桩阶段闭环：修复前 11/11 失败，补 GetTilingData 加写字段后 11/11 通过，构建检查全过。
- "至少写一个字段就够"是实测下限还是巧合未探测：最少写几个字段、能否只写 BlockDim 未做边界实验，安全做法是写满所有 kernel 会经 GET_TILING_DATA 读取的字段。
- 容量条在 Ascend950、CANN 9.1.0 单点实测：padding 后 BUILD/MAKE 退出 0、opParaSize=560 不小于 328、运行仍 exit 139。kernel 与 host tiling 结构始终同名同尺寸的单分支算子不触发容量不匹配。
- 段错误的真因修复（host 侧 value 标量读取加 placement 守卫）属于 tiling 读设备数据的另一个问题域，见关联卡。
- a2/a3 未上板验证；换 CANN 版本后 capacity 检查行为与 507035 的触发形态先重新确认。

## 来源与关联

- 来源：aclnn_507035_stub_tilingfunc_must_init_tiling_buffer.md（`ops/ascendc/runbooks/compilation/`），支持 tiling buffer 必须由 TilingFunc 初始化的判别与修复；stub_tiling_padding_aclnn_segfault.md（同目录），支持 padding 的容量契约定位与"段错误先分侧"的否定性结论。
- 507035 的 plog 取证与错误码分流见 [507035 向量核异常排查](../runtime-faults/err-507035-plog-triage.md)。
- host 侧 TilingFunc 读设备地址段错误的完整判别见 [TilingFunc 读 axes 数据段错误](tilingfunc-axes-segfault-dependency.md)。
- tiling 字节数被截断（后段字段为 0 或垃圾）的成因见 [TilingData 传到 kernel 被截断](err-561002-missing-setdatasize.md)。
