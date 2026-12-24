---
type: Runbook
title: 57·H UB 超预算 -> 运行时 507015
description: 软件 exp 新增多个 N 级临时缓冲后，按行 UB 估算的 chunk 越过 253952B，触发 AICore exception 507015。
tags:
- task.debugging
- topic.memory
- topic.compilation
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-14T07:04:05Z'
platforms:
- 310b
---

# 57·H UB 超预算 -> 运行时 507015

## 现象

11_DequantSwigluQuant 的 310B kernel 在加入软件 exp 后出现设备侧异常：

```
wait for compute device to finish failed, runtime result = 507015.
[FUNC:ReportCallError][FILE:log_inner.cpp][LINE:148]
(function npuSynchronizeDevice)
```

同时在性能采集里表现为：参考路全部出数，而 AscendC 路最大 shape 的那一例 `asc_us=None`（该例被判无效），其余例正常。异常不是每次都发生，而是与 H 较大、UB 预算吃紧的用例相关。

出错版本的 host 侧分块估算把每一行按 58·H 字节计：

```cpp
const int64_t perRowBytes = 58 * H;   // 57 N-sized UB buffers + fixed reserve
int64_t chunkR = (240000 - 8192) / perRowBytes;
```

## 适用场景

- 工程形态：单 kernel 承载整条 dequant+swiglu+quant 链，行批量（chunkR 行）做扁平 elementwise，行粒度只留 amax 归约与 scale 广播。
- API 路径：`TPipe::InitBuffer(TBuf, AlignBytes(N*4))` 分配多个 N 级缓冲；`ExpF32` 软件 exp 需要 4~5 个 N 级 float 临时量 + 1 个 int32 指数缓冲。
- 已验证平台：310B（Ascend310B1），UB 用户预算 253952B（物理 262144B）。
- 粒度：整个 kernel 的 UB 布局与 host 分块公式。
- 路线优先级：safety_fallback（先把缓冲数压回预算内，再谈性能）。

## 根因

每个 N 级（N = chunkR × H）缓冲都要按 `AlignBytes(N*4)` 占 UB，host 的分块公式必须逐项求和所有 N 级缓冲，而不是按“大约几十个 H”的粗估。软件 exp 第一版给 `ExpF32` 传了 5 个独立 float 临时量并另加 int32 指数缓冲，使每行占用从 45·H 涨到 57~58·H：当 `R·57H + 固定开销 > 253952` 时（H 约 4.4k 以上），最大的 chunk 的 DataCopy/向量写就越过 UB 边界，AICore 报 507015。

这不是“某条指令不支持”，而是纯 UB 容量算术错误：H 越大、host 估算越乐观，越界越确定。

## 解决配方

修复前（缓冲布局与 exp 调用）：

```cpp
// 两个 half 一起进入 UB，gate/up 同时占 N 级缓冲
LocalTensor<int32_t> gi = inG_.AllocTensor<int32_t>();
LocalTensor<int32_t> ui = inU_.AllocTensor<int32_t>();
...
ExpF32(of, of, scratchF, tmp1, tmp2, tmp3, tmp4, ibufI, N);

// host
const int64_t perRowBytes = 58 * H;   // 57 N-sized UB buffers + fixed reserve
```

修复后（先 gate 后 up，复用 uf 作 exp scratch，删掉两个独立临时量）：

```cpp
// ---- gate half first: the activation only needs gate, and after it is
//      computed `uf` is free to serve as a software-exp work buffer.
//      (Keeps the UB footprint at 45*H bytes/row; the previous 57*H
//       layout overflowed for H>4455 -> AICore exception 507015.)
LocalTensor<int32_t> gi = inG_.AllocTensor<int32_t>();
...
Cast(gf, gi, RoundMode::CAST_NONE, N);
...
// 激活先算完
Muls(of, gf, -1.0f, N);
ExpF32(of, of, scratchF, tmp1, uf, expT4, ibufI, N);   // t4 复用 int 缓冲
...
// ---- up half（此时 uf 已可作为目标缓冲）
LocalTensor<int32_t> ui = inU_.AllocTensor<int32_t>();
...
```

```cpp
// host：45 个 N 级缓冲 + 固定预留
const int64_t perRowBytes = 46 * H;   // 45 N-sized UB buffers + fixed reserve
int64_t chunkR = (240000 - 8192) / perRowBytes;
```

## 设计决策

- 选择“先算 gate 半、再装 up 半”，让 `uf` 在激活期间空出来当软件 exp 的 scratch；这比新增独立临时量省两个 N 级缓冲，且不改变数值路径。
- 软件 exp 的 `t4` 直接复用 int32 指数缓冲的 float 视图（`ibufI.ReinterpretCast<float>()`），因为 `n` 在写回指数位之前才需要，前段可安全复用。
- host 预算保留 8192B 固定预留（reduce partial / scale 暂存 / TQue 元数据），并按 45·H 精确求和，而不是继续用旧公式“碰巧够用”。

## 系统信息

- 平台：310B / Ascend310B1（dav-m300 / DAV_3002），UB 用户 253952B。
- CANN：8.5.1；bisheng，C++17。
- 采集：msprof `--quick`（Task_Duration），单设备。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 修复前的性能采集：10 例中 9 例有效，最大 H 的那一例仅参考路有耗时、AscendC 路无耗时（无效）。来源平台：310b；证据等级：tool_observed。
- 修复前的多例脚本在设备同步处报 `runtime result = 507015`，进程 rc=1。来源平台：310b；证据等级：tool_observed。
- 修复后 host 公式为 `perRowBytes = 46 * H`（45 个 N 级缓冲）。来源平台：310b；证据等级：tool_observed。
- 修复后的完整 69 例精度测试全部执行完成（无设备异常、无进程崩溃）。来源平台：310b；证据等级：tool_observed。
- 修复后对最大 H 的性能单例补采成功，该例由无效变为有效。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 507015 是通用的 AICore 异常码，不是 UB 越界专属：同一 trace 里修复 UB 之后，另一段“单进程连跑多例”的探针脚本仍在某个大 H 例上复现 507015，最终归因为探针进程的 host shmem/多例累积压力，未追到指令级机制。遇到 507015 必须先区分“kernel UB 越界”与“host shmem/多例进程”两类来源。
- 本卡的修复是压缩缓冲数，不是提高 UB 上限；若后续再给 exp 加临时量，必须重新做 45·H 的逐项求和。
- 未决项：多例单进程 507015 的根因未定位（见上）；未采集 per-pipe timeline 证明越界发生在哪条指令。

## 坏实践

- 用“大约几十个 H”的粗估维护 host 分块公式，没有把每个 `InitBuffer` 的 N 级缓冲逐项列账；在加临时量时只改 kernel 不改 host 预算。
- 用 `bash build_and_install.sh | tail -6` 取末行判断构建结果：管道退出码是 `tail` 的，构建失败也显示 0，曾导致误判“已构建”。

