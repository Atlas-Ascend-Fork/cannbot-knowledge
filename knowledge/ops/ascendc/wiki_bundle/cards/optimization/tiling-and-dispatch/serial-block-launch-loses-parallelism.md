---
title: launch 里 for 循环逐 block 启动 <<<1>>> 退化多核并行，改单次 <<<numBlocks>>>
summary: 按行切分多核的算子精度全过却慢上百倍，常见根因是 host launch 函数用 for 循环逐个启动单 block 核函数：各核排队串行、每次 launch 再付一次 host 到 device 同步开销。改为单次 <<<numBlocks>>> 启动，kernel 内用 GetBlockIdx/GetBlockNum 自算行区间，实测 case1 从 42866us 降到 705us、精度不变。
use_when:
  - 性能评测加速比只有 0.002 到 0.025，单 case 耗时远高于基线且随行数增长劣化
  - launch 函数体里同时能搜到 <<<1, 与 for 循环头
  - 精度用例全过，性能却与切出的 block 数无关
platforms: [950]
exec_model: []
scope: [host, kernel]
tags: [domain/kernel-launch, mechanism/kernel-serialization, mechanism/launch-overhead, technique/probe, api/GetBlockIdx, api/GetBlockNum]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/block.md
---

# launch 里 for 循环逐 block 启动 <<<1>>> 退化多核并行，改单次 <<<numBlocks>>>

## 适用条件

- 按行（token）切分多核的 Ascend C 算子，launch 形态为 host 侧直调核函数（`op_kernel/*_kernel.cpp` 的 `extern "C" launch_*` 函数加 `__global__ __aicore__` kernel）。在 Ascend 950（dav-3510，16 个 AIV 核）上实测，CANN 版本未在来源中记录。
- `GetBlockIdx`/`GetBlockNum` 与 `<<<numBlocks>>>` 是 AscendC 跨平台语义，但 a2/a3 的核数与 `GetCoreNumAiv()` 返回值不同，tiling 上限需另行复核。不适用于 cube/matmul 的切分模型与非按行切分的算子。

## 要点

**先判别。** 精度全过、性能评测加速比量级 0.002 到 0.025、单 case 耗时远高于基线且随行数增长劣化，先查 launch 形态。探针是静态检查：同一个 `launch_` 函数体内同时出现 `<<<1,` 与 for 循环头即命中。实测案例：case1（M=8192 N=8192）42866us、基线 577.3us；case6（M=524288 N=128，行数最多）1484430us。

**机理。** host 侧 `for (b = 0; b < numBlocks; ++b)` 每轮 `kernel<<<1, nullptr, stream>>>(..., startRow, endRow, ...)` 只启动一个 block，行区间由 host 算好传入：各核不在同一次 launch 里并行，而是排队启动，多核并行退化为「启动开销 × block 数」的串行链，每次 launch 还各付一次 host 到 device 的同步开销。kernel 内每行的 `PIPE_ALL` 屏障、`Duplicate` 清零、gamma 重复搬运等固定开销又被行数放大。

**处理。** 改单次多块启动，行区间移进 kernel 自算，tiling 结构体只留 numBlocks：

```cpp
// host：单次启动
kernel<<<numBlocks, nullptr, stream>>>(...);

// kernel 内自算行区间
int64_t blockIdx = AscendC::GetBlockIdx();
int64_t blockNum = AscendC::GetBlockNum();
// 按 blockIdx 均分或摊匀余数，得 [startRow, endRow)
```

改后同一 case1 降到 705us（约 60 倍相对提升），20/20 精度不变；行区间计算移入 kernel 后，host 不再为每个 block 准备 startRow/endRow。

## 验证与边界

- 实测数字（42866us 到 705us、case6 1484430us、加速比 0.002 到 0.025、20/20 精度）来自 950 上 AddRmsNormDynamicQuant 一例改造前后对照，单算子成对测量，不外推为通用倍数。
- kernel 内每行的固定开销（PIPE_ALL 屏障、重复搬运）是并发放大项；修完 launch 后若仍慢，按行摊薄固定开销另查。
- a2/a3 未验证：语义跨平台，但核数、`GetCoreNumAiv()` 返回值与 tiling 上限不同，移植前先复核。

## 来源与关联

- 来源：block.md（`ops/ascendc/runbooks/performance/`），支持触发信号、launch 形态探针、机理与改造前后数字。
- 每核固定开销与核数收敛的量化规律见 [启动与初始化的固定开销](../pipeline/launch-init-overhead.md)。
- 让所有核有活干的分核配方见 [分核先核对发射核数](activate-all-cores-partitioning.md)。
- 任务数与核数错配引起的越界与路由错误见 [任务数少于核数时多余核越界](../../debugging/runtime-faults/err-507035-core-dispatch-mismatch.md)。
