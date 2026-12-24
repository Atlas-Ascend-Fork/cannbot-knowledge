---
type: Runbook
title: DataCopy 通道部分和：cpad 需按元素宽度对齐 32B
description: DataCopy 以 32B 为搬运粒度，按元素计数时 cpad 必须按 32/sizeof(T) 对齐；fp16/bf16 的 align8
  在 ceil(C/8) 为奇数时不满足 32B，且 GlobalTensor 声明长度要覆盖实际拷贝宽度。
tags:
- task.implementation
- topic.data_movement
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-14T07:04:05Z'
platforms:
- 310b
---

# DataCopy 通道部分和：cpad 需按元素宽度对齐 32B

## 现象

AdaIN2DBackward 的通道部分和用固定长度数组在 GM 与 UB 之间搬运：主 kernel 把 per-channel 部分和写到 GM，第二个 kernel 用 `DataCopy` 读回并汇总，最后 `DataCopy(gw_[0], ow2, cpad_)` 把结果写回 per-channel 输出。

初版在主 kernel 里用「fp32 部分和的 32B 对齐」计算通道长度：

```cpp
// per-channel partial sums: Cpad = 32B-aligned element count for fp32
cpad_ = (C_ + 7u) / 8u * 8u;
```

并把同一个 `cpad_` 复用到第二个 kernel 的 T 输出（`DataCopy(gw_[0], ow2, cpad_)`）。设计审阅时发现两个独立缺陷。其一，当 `ceil(C/8)` 为奇数时，`cpad_` 的字节数（`cpad_ × sizeof(T)`）不是 32B 的倍数，fp16/bf16 输出按 align8 搬运会破坏 32B 对齐（例如 C=8 → `cpad_`=8 元素=16B；C=24 → `cpad_`=24 元素=48B）；反过来 C=9~16 时 `ceil(C/8)=2`、`cpad_`=16 元素=32B，恰好对齐，C=11 也不例外。其二，`gw_` 的 `SetGlobalBuffer` 长度仍是 `C_`，而 `DataCopy` 实际拷贝 `cpad_` 个元素，描述符长度小于拷贝宽度。前者违反 32B 搬运粒度，后者使描述符范围与实际访问不一致。该问题是设计期静态发现的，没有留下运行时报错文本。

## 适用场景

- 工程形态：AscendC kernel 用 `DataCopy` 在 GM↔UB 搬运固定长度的 per-channel 数组，且输出 dtype 与中间 dtype 不同（fp32 部分和 → fp16/bf16 输出）。
- API 路径：`DataCopy(dst, src, count)`（count 为元素数，非字节数）；`GlobalTensor::SetGlobalBuffer(ptr, len)`。
- 已验证平台：310B / dav-m300（DAV_3002）+ CANN 8.5.1。
- 粒度：通道维（长度 C），C 常为 3/4/11 等非 8/16 倍数；其中 C=3/4 等 `ceil(C/8)` 为奇数时触发对齐破坏，C=11 的 `cpad=16` 恰为 32B，只触发描述符长度缺陷。
- 路线优先级：safety_fallback（host 统一算 cpad 传给两个 kernel；非对齐尾部改用 DataCopyPad）。
- 不适用：C 恰好是 `32/sizeof(T)` 的倍数；或全部改用 `DataCopyPad`（按字节长度）的场景。

## 根因

`DataCopy` 的搬运粒度是 32 字节，按元素计数时要求「元素数 × sizeof(T)」是 32B 的倍数；用一个按 fp32 推导的 `cpad = align8(C)` 去搬运 fp16/bf16 输出：当 `ceil(C/8)` 为奇数时，`cpad` 字节数是 16B 的奇数倍（16B、48B…），不是 32B 的倍数，违反该约束；`ceil(C/8)` 为偶数时（如 C=9~16）恰好是 32B 的倍数。另外 `GlobalTensor` 的声明长度（`C_`）小于 `DataCopy` 的拷贝宽度（`cpad_`）时，描述符范围与实际访问不一致（与对齐问题独立，凡 `cpad_>C_` 都触发）。310P 同题（fp16 的 32B 量子应按 16 元素计）见 [相关卡片](datacopy_32b_quantum_fp16_burst_507015.md)。

机制：fp32 的 `32/4 = 8` 个元素正好 32B，所以 align8 在 fp32 下碰巧成立；fp16/bf16 的 `32/2 = 16` 个元素才是 32B，align8 只在 `ceil(C/8)` 为奇数时退化为 16B 的奇数倍（并非所有非 8 倍数都如此）。正确做法是由 host 按输出 dtype 的元素宽度计算 `align = 32 / elem_size`、`cpad = ceil(C/align)*align`，并把同一个 `cpad` 传给主 kernel（部分和布局）与 reduce kernel（读取与输出）。

## 解决配方

Before（kernel 内固定 align8；host 未传 cpad）：

```cpp
// 主 kernel
cpad_ = (C_ + 7u) / 8u * 8u;                 // 只对 fp32 是 32B 对齐
...
// reduce kernel
CPad_ = (C_ + 7u) / 8u * 8u;
gw_.SetGlobalBuffer(reinterpret_cast<__gm__ T*>(gw_gm), C_);   // 长度 < 拷贝宽度
gb_.SetGlobalBuffer(reinterpret_cast<__gm__ T*>(gb_gm), C_);
...
DataCopy(gw_[0], ow2, cpad_);                // 拷贝 cpad_ 个 T
```

After（host 按元素宽度算 cpad 并传入；两 kernel 共用；输出描述符覆盖 cpad）：

```cpp
// host binding
const int64_t elem  = grad_output.element_size();
const int64_t align = 32 / elem;                        // 8 (fp32) / 16 (fp16, bf16)
const int64_t cpad_i = (C + align - 1) / align * align; // 32B-aligned channel count
...
const uint32_t cpad = static_cast<uint32_t>(cpad_i);
ret = launch_main(bd, stream, ..., inv_hw, cpad);
ret = launch_red(1, stream, gm(partial), gm(gw_full), gm(gb_full), active, C, cpad);
```

```cpp
// 主 kernel Init
cpad_ = cpad;   // 由 host 传入；部分和布局与 T 输出共用同一 32B 对齐宽度
partial_global_.SetGlobalBuffer(reinterpret_cast<__gm__ float*>(partial_gm),
                                static_cast<uint64_t>(block_num_) * 2u * cpad_);
pipe_.InitBuffer(b_chanb_, cpad_ * sizeof(float));
pipe_.InitBuffer(b_chanw_, cpad_ * sizeof(float));
```

```cpp
// reduce kernel Init：描述符长度覆盖实际拷贝宽度
gw_.SetGlobalBuffer(reinterpret_cast<__gm__ T*>(gw_gm), cpad_);
gb_.SetGlobalBuffer(reinterpret_cast<__gm__ T*>(gb_gm), cpad_);
```

host 侧 `gw_full`/`gb_full` 按 `cpad_i` 分配，返回时 `narrow(0, 0, C)`，保证物理分配覆盖尾部对齐元素。

## 设计决策

- 让 host 计算 cpad 并把同一个值传给两个 kernel，而不是让每个 kernel 各自推导：部分和布局必须完全一致，集中计算避免两处规则漂移。
- 选「按输出 dtype 对齐」而不是「统一按 fp32 align8 再补零」：前者让 `DataCopy` 的字节数天然为 32B 倍数，减少额外补零指令。
- 输出张量按 `cpad` 分配再 `narrow` 到 C：`DataCopy` 会写 `cpad` 个元素，物理分配必须覆盖，否则是越界写；声明长度也同步到 `cpad` 使描述符与访问一致。
- 非对齐的平面内 tile 仍用 `DataCopyPad`（按字节长度）；本卡只约束 per-channel 固定长度数组。

## 系统信息

- 平台：Ascend310B1 / dav-m300（DAV_3002）+ CANN 8.5.1。
- 形态：raw-launch 双 kernel；host 计算 tiling 标量并分配 padded 输出。
- UB/搬运：`DataCopy`（32B 粒度）+ `DataCopyPad`（任意字节长度，用于非对齐 tile）。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 修正后编译/安装 PASS（`[build_and_install] PASS`，`LOAD_AND_REGISTER_PASS`）。来源平台：310b；证据等级：tool_observed。
- 最终精度 82/82 通过，包含 C=3 等非 8/16 倍数的通道用例；grad_weight/grad_bias matched_ratio 全部 1.0。来源平台：310b；证据等级：tool_observed。
- 最终 pytest 4 项全过（含 50 JSON 全量 + 边界/非对齐 shape + subnormal + 确定性）。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 未决项：没有构造「故意用 align8 跑 fp16」的失败复现；本卡的根因来自静态约束与 API 文档，运行期是否报错/静默截断未在 device 上单独验证。
- `DataCopy` 在 310B 上的具体越界行为（报错 vs 静默写坏相邻内存）未实测；工程上按「必须满足 32B」处理。
- 若 C 很大（`cpad` 超过 UB 预算）需分块；本算子的 C 远小于预算。
- 若改用 `DataCopyPad` 搬 per-channel 数组，可按任意字节长度，不再需要 cpad 对齐（但仍需 32B 的 UB 分配）。

## 坏实践

- 用「fp32 下碰巧对齐的 align8」推导所有 dtype 的搬运宽度——fp16/bf16 会少一半。
- 只改 `DataCopy` 的 count 而不改 `GlobalTensor` 的声明长度/物理分配——描述符与访问不一致，或尾部越界写进相邻张量。

## 误诊

- 通道输出尾部出现随机值/相邻张量被改写时，先怀疑 part 和索引错位；如果只发生在 fp16/bf16 输出且 `ceil(C/8)` 为奇数（`cpad` 字节数非 32B 倍数）的 C，应优先检查 cpad 的元素宽度对齐；若同时 `cpad>C`，还要检查输出描述符长度（两者是独立缺陷，C=9~15 只可能命中后者，C=16 两者都不触发）。

