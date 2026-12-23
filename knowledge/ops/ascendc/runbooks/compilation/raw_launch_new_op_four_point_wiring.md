---
type: "Runbook"
title: "raw-launch 新增 op 的四处接线"
description: "torch-extension raw-launch 工程新增一个 kernel 要同时改 kernel 入口、ops.h 声明、host 的 EXEC_KERNEL_CMD 启动器与 register 的 m.def/m.impl，四者缺一不可且不动既有 schema。"
tags: [task.implementation, topic.compilation, topic.implementation.api_layer.c_api]
status: stable
sources: []
created_at: '2026-12-02T00:00:00Z'
updated_at: '2026-12-02T00:00:00Z'
platforms: [310p]
---
# raw-launch 新增 op 的四处接线

## 现象

在 Ascend310P3（dav-m200，CANN 9.0.0）的 torch-extension raw-launch 工程里（模型侧 `torch.ops.wpmm310p.<op>` 直调自研 `__aicore__` kernel），需要临时加一个诊断算子：一个隔离核 `wpmm_mdprobe`，用来验证多块 DMA 语义。工程里已有一组既有 op（acast / gemm3v2 / restore / meanlim / gelu / softmax3 / combine / final），它们的 schema 与调用方都不能动。

只写 kernel 入口、或只加 `m.def` 都会出现“编译能过但 `torch.ops` 里没有/不可调用”的问题；正确的接法是**四处同时改**，并且让新 op 拥有独立 schema。

## 适用场景

- 工程形态：torch-extension raw-launch（CMake 构建 `ascendc_library` + `torch.ops.load_library`，kernel 由 `EXEC_KERNEL_CMD` 直接拉起，不经 aclnn/op_host tiling 框架）。
- API 路径：`EXEC_KERNEL_CMD(<kernel>, blockDim, args...)`、`torch::Library m`、`m.def` / `m.impl`、`TORCH_FN`、`PrivateUse1` dispatch key、`extern "C" __global__ __aicore__`。
- 验证过的平台与 CANN 版本：Ascend310P3（注册平台 `310p`）+ CANN 9.0.0 + torch 2.9.0+cpu / torch_npu 2.9.0.post2.dev20260410。
- 适用粒度：`platform_wide`（工程接线形态与代际无关，本 trace 在 310P 上实测）。
- 路线优先级：`recommended_fastpath`。
- 明确不适用 / 未验证场景：不适用于 registry-invoke（aclnn）工程——那种形态还要 op_host tiling、proto、IR 等；本卡只覆盖 raw-launch。

## 解决配方

四处缺一不可：

### ① kernel 入口（`kernel/op_kernel/wpmm_probe.cpp`）

```cpp
extern "C" __global__ __aicore__ void wpmm_mdprobe(GM_ADDR src, GM_ADDR dst, GM_ADDR dmp,
                                                   int64_t mode, int64_t nBlocks,
                                                   int64_t blkFloats, int64_t strideFloats,
                                                   int64_t elems, int64_t rep)
{
    TPipe pipe;
    wpmm::MdProbe body;
    body.Run(src, dst, dmp, mode, nBlocks, blkFloats, strideFloats, elems, rep, &pipe);
}
```

### ② `kernel/ops.h` 声明（C++ 侧签名，供 host 启动器调用）

```cpp
void wpmm_mdprobe(const at::Tensor &src, const at::Tensor &dst, const at::Tensor &dmp,
                  int64_t mode, int64_t nBlocks, int64_t blkFloats, int64_t strideFloats,
                  int64_t elems, int64_t rep);
```

### ③ host 启动器（`kernel/op_host/wpmm_host.cpp`）

```cpp
#include "aclrtlaunch_wpmm_mdprobe.h"     // 构建生成的 launch 头

void wpmm_mdprobe(const at::Tensor &src, const at::Tensor &dst, const at::Tensor &dmp,
                  int64_t mode, int64_t nBlocks, int64_t blkFloats, int64_t strideFloats,
                  int64_t elems, int64_t rep)
{
    const uint32_t bd1 = 1;
    EXEC_KERNEL_CMD(wpmm_mdprobe, bd1, src, dst, dmp, mode, nBlocks, blkFloats,
                    strideFloats, elems, rep);
}
```

### ④ 注册（`kernel/register.cpp`）

```cpp
m.impl("gemm3v2n1", c10::DispatchKey::PrivateUse1, TORCH_FN(ascend_kernel::wpmm_gemm3v2n1));
m.def("mdprobe(Tensor src, Tensor dst, Tensor dmp, int mode, int nBlocks, int blkFloats, int strideFloats, int elems, int rep) -> ()");
m.impl("mdprobe", c10::DispatchKey::PrivateUse1, TORCH_FN(ascend_kernel::wpmm_mdprobe));
```

调用侧：

```python
torch.ops.load_library(f'{TASK}/kernel/build/wpmm_ext.cpython-311-aarch64-linux-gnu.so')
OPS = torch.ops.wpmm310p
OPS.mdprobe(src, dst, dmp, mode, NBLK, BLK, STRIDE, ELEMS, REP)
torch.npu.synchronize()
```

### 一个真实的接线细节：kernel 有未用参数时也要给 device 指针

另一个新增 op `combine_t` 的 kernel 签名里有 `ws` 与 `tiling` 两个参数（本实现不用），host 启动器仍然必须传**设备张量**，于是直接复用现有张量：

```cpp
const uint32_t bd8 = 8;
EXEC_KERNEL_CMD(wpmm_combine_t, bd8, cE, hE, wE, wt, aPh, aPl, aPl, aPl,
                B, H, W, C, seg, s8, cp, mpad);
```

（对应 kernel 形参 `..., GM_ADDR aPh, GM_ADDR aPl, GM_ADDR ws, GM_ADDR tiling, ...`；`ws`/`tiling` 实际不读，但传 `nullptr` 或标量会出问题，传一个已存在的 device 张量最省事。）

## 设计决策

- **新 op 独立 schema，不改既有 op 集合**：诊断核只是临时工具，不应该改变交付 schema；每一轮改动的离线检查都核对“既有 schema 集合与基线完全一致”（本例固定 8 个），新 op 只在需要时额外出现。
- **blockDim 固定 1**：探针只关心指令语义，不需要多核；`const uint32_t bd1 = 1`。
- **参数全部走标量**：`mode/nBlocks/blkFloats/strideFloats/elems/rep` 都是 int64 标量，避免在探针里引入 tiling 结构体，保持“只测 DMA 语义”的单一变量。
- **kernel 入口用 extern "C"**：与工程里其它 op 一致，保证生成 `aclrtlaunch_<name>.h` 时符号名不修饰。
- 被放弃的候选：把探针写进已有 op（例如给 combine 加一个 `mode` 参数）。会污染交付 schema 与调用方，且失败时要回滚两处，放弃。

## 系统信息

- 平台：Ascend310P3（dav-m200 / NpuArch=2002），CANN 9.0.0，torch 2.9.0+cpu，torch_npu 2.9.0.post2.dev20260410。
- 构建：`cmake -S kernel -B kernel/build -DSOC_VERSION=Ascend310P3 -DASCEND_CANN_PACKAGE_PATH=/usr/local/Ascend/cann-9.0.0 -DCMAKE_BUILD_TYPE=Release` + `make -C kernel/build -j8`；新增 kernel 会自动生成 `aclrtlaunch_wpmm_mdprobe.h`。
- 相关文件：`kernel/op_kernel/wpmm_probe.cpp`、`kernel/ops.h`、`kernel/op_host/wpmm_host.cpp`、`kernel/register.cpp`、`CMakeLists.txt`、`scripts/mdprobe_run.py`。
- 离线 schema 检查：独立 `python3 -I` 进程 `torch.ops.load_library` 成功、既有 schema 集合均可解析（每轮改动的固定门禁）。

## 完整代码

见“解决配方”四段，均逐字取自事件流。探针核主体（`wpmm::MdProbe`）的完整实现见同批“多块跨步 DMA 隔离可用、集成失稳”卡的 `## 完整代码`。

## 性能影响

无（诊断 op 不进入交付路径；`mdprobe` 不被模型调用）。

## 预防

- 新增 op 后先做**离线检查**：独立进程 `load_library` + 打印目标 schema + `callable()`，不创建 NPU tensor；通过后再上板。
- 每轮改动都核对既有 schema 集合与基线一致（本例固定 8 个），避免“为了加工具动了交付接口”。
- kernel 形参里有不用的 `ws`/`tiling` 时，host 仍要传一个合法 device 指针；把这条写进代码注释，否则下一个人会传 `nullptr`。
- `EXEC_KERNEL_CMD` 的 blockDim 与 kernel 内的 `GetBlockNum()/GetBlockIdx()` 必须自洽（探针用 1；业务 op 用 8）。
- 新增 kernel 的头文件由构建生成（`aclrtlaunch_<name>.h`），因此必须先构建一次才能编译 host；冷启动顺序不能反。

## 验证信号

问题与验证来源：为验证多块 DMA 语义，需要在 raw-launch 工程里临时新增一个隔离探针 op；按四处接线后构建并实际调用，既有 schema 集合保持不变。

- 构建：`cmake + make -j8` 退出码 0，无 error（来源平台：310p；证据等级：tool_observed）。
- 新 op 可调用并逐 mode 输出探针结果：`{"mode": 1, ...}` 到 `{"mode": 5, ...}`（来源平台：310p；证据等级：tool_observed）。
- 既有 schema 未变：离线检查 `load_library: PASS`、`schema_count: 8`，覆盖 acast/gemm3v2/restore/meanlim/gelu/softmax3/combine/final（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只覆盖 torch-extension raw-launch；registry-invoke（aclnn）与 Kernel 直调-flash 形态的接线不同，未验证。
- 新增 op 的头文件由构建生成（`aclrtlaunch_<name>.h`），因此必须先构建一次才能编译 host；冷启动顺序不能反。
- 未验证，推断可迁移：其他代际的 torch-extension raw-launch 工程；`schema_count` 的具体数字随工程而变，判别标准是“与基线集合一致”，不是固定 8。
- 未决项：无（接线形态已被两次使用验证：探针 op 与 combine_t）。

## 坏实践

- 只加 `m.def` 不加 `m.impl`（或反过来）：schema 存在但调用时报 dispatch 错。
- 只加 kernel 入口，不改 host：`EXEC_KERNEL_CMD` 找不到符号或链接失败。
- 在 host 启动器里给未用的 `ws`/`tiling` 传 `nullptr` 或整数。
- 为加诊断工具去修改交付 op 的 schema，导致调用方与门禁一起漂移。

## 误诊

- 无（本卡是成功配方的完整记录）。
