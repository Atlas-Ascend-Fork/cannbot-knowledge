---
title: DataCopyPad CopyIn 小输入时 DMA 按 32B 粒度读 GM 越界，报 507035
summary: DataCopyPad 搬入有效数据不足 32B 的输入时，底层 DMA 引擎仍按 32 字节（1 DataBlock）粒度读 GM；blockLen 只约束逻辑搬运量，不缩小物理读取粒度。Host 只按有效元素分配（如 shape=[1] int32 的 4 字节）时 DMA 越过已映射内存，报 device error 507035 或段错误。修法是 Host 侧把输入分配对齐到 32B，标量输入改走 tiling 传入。
use_when:
  - 输入只有几个元素的小 shape 用例报 device error type 3, error code is 507035，大 shape 正常
  - kernel 里 SetGlobalBuffer(ptr, N) 的 N 等于有效元素数，Host 按元素数分配了输入缓冲
  - torch 通路报 CopyKernelOpApi.cpp:57 NPU function error 加 ERR00100 PTA call acl api failed
platforms: [950]
exec_model: [simd]
scope: [host, kernel]
tags: [domain/data-movement, symptom/device-error, symptom/oob, mechanism/dma-alignment, technique/align-tile, api/DataCopyPad, api/SetGlobalBuffer, tool/acl, error/507035]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/datacopypad_copyin_32b_dma.md
---

# DataCopyPad CopyIn 小输入时 DMA 按 32B 粒度读 GM 越界，报 507035

## 适用条件

- kernel 用 `DataCopyPad` 从 GM 搬入有效数据不足 32B 的输入（有效元素数 × sizeof(T) < 32），且 Host 侧按有效元素数分配输入缓冲。输入天然不小于 32B 的算子不触发。
- 实测平台：Ascend950PR（dav-3510）、CANN 9.1.0（bisheng clang 15.0.5），kernel 直调流程，shape=[1] 的 int32 输入（4 字节）稳定复现。a2/a3 同为 32B DataBlock 粒度 DMA，行为预期一致，未实测。
- 不覆盖搬运尾块的丢字节与补齐语义（DataCopyPad 的 padding 规则另查），不覆盖 UB 侧的 32B 对齐约束。

## 要点

**判别三点逐条核对。**

1. `SetGlobalBuffer((__gm__ T*)ptr, N)` 的 N 只声明"逻辑可读元素数"，不改变 GM 物理分配；物理分配由 Host 侧 `aclrtMalloc` 或 tensor 构造决定。
2. `DataCopyExtParams` 的 blockLen/burstLen 只约束逻辑搬运量；DataCopyPad 底层 DMA 引擎以 32 字节（1 DataBlock）为最小读取粒度访问 GM，参数写多小都不缩小物理读取。
3. Host 为小输入分配的字节数未对齐到 32B。三者同时成立即命中。

复现原文（shape=[1] int32，4 字节有效数据）：

```
copy_between_host_and_device_opapi:../torch_npu/csrc/aten/ops/op_api/CopyKernelOpApi.cpp:57
NPU function error: device error type 3, error code is 507035
[ERROR] ... ERR00100 PTA call acl api failed
```

对应 kernel 写法（问题形态）：

```cpp
inGlobal.SetGlobalBuffer((__gm__ T*)xRaw_, 1);          // 声明 1 个元素 = 4B
AscendC::DataCopyExtParams copyInParams{1, 1 * sizeof(T), 0, 0, 0};
AscendC::DataCopyPadExtParams<T> padInParams{false, 0, 0, 0};
AscendC::DataCopyPad(inLocal, inGlobal, copyInParams, padInParams);
```

机制链：Host 分配 4B → SetGlobalBuffer 只声明 4B → DMA 实读 32B → 越过已映射内存（越页时段错误或 507035，未越页时读到相邻 GM 脏数据）。

**处理：让物理分配匹配 DMA 读取粒度。** Host 侧把输入缓冲向上对齐到 32B（最小改动、最稳），kernel 侧无需改；只把 `SetGlobalBuffer` 的 N 改大到 8 元素而不动 Host 分配没有用，DMA 仍越界读 32B，实测从段错误转为挂起。标量输入还有一条彻底规避路径：改走 tiling 结构体传值，完全不做 GM 小数据搬运。dtype 为 fp16/bf16 时 32B 等于 16 个元素，按 `ceil(32/sizeof(T))` 换算最小对齐元素数。

## 验证与边界

- 507035 复现、kernel CopyIn 段代码与根因结论均来自 950 上 shape=[1] int32 的 RepeatInterleave 实测；"潜在段错误"是推断（缓冲落在物理页边界附近时），未单独构造验证。
- 修复后的"507035 消失/bitwise match"信号与同轮的 tiling 尾块修复混在一起验证，未做单项归因拆分；提交 Host 侧对齐修复后应单独复跑小输入用例确认。
- 只改 kernel 的 SetGlobalBuffer 声明而 Host 分配不变时由段错误转挂起，是一次观测的结论，机制未进一步追查。
- a2/a3 未实测，迁移前先用同款小输入用例复验。

## 来源与关联

- 来源：datacopypad_copyin_32b_dma.md（`ops/ascendc/runbooks/compilation/`），支持判别三点、机制链与全部边界。
- DMA 最小 32B 粒度在标量与短数组搬运上的另一类静默失败见 [950 上 DMA 的最小 32B 粒度](../../implementation/data-movement/dma-32b-minimum-granularity.md)。
- DataCopy 与 DataCopyPad 的对齐与尾块陷阱汇总见 [DataCopy 的 32B 对齐陷阱](../../implementation/data-movement/datacopy-32b-alignment-traps.md)。
- DataCopyPad 的 32B 打包偏移与首 launch 残留见 [DataCopyPad 32B 打包偏移与首次 launch 残留](datacopypad-packing-first-garbage.md)。
