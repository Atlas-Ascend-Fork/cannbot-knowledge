---
type: Runbook
title: "Ascend 950 C++ 单 OpCommand 零 D2D 拷贝量化、按流暂存池、驻留复用、非 BSN2 池内转置与 S1 BSND_TVQ / Ring LSE 融合"
description: "在 Ascend 950（dav-c310 / arch35，C++ PyTorch/torch_npu 扩展层 + B=1 SBH 训练链路）中，把 MXFP8 注意力前反向 Host 打包统一为单 OpCommand 异步闭包、按 (device, acl_stream) 的持久暂存池、64 行整除的零 D2D 原位量化与 Ring CP2 跨步驻留切片复用，并对非 BSN2 反向分别走池内 aclnnPermute 与 BSND_TVQ 直读。"
tags:
  - task.optimization
  - topic.compute.quantization
  - topic.data_movement.layout_transform
  - topic.attention
status: draft
sources: []
created_at: "2026-11-28T15:30:00Z"
updated_at: "2026-12-10T03:51:00Z"
platforms:
  - "950"
aliases:
- QWEN_RING_ZERO_COPY_QUANT
- guard_4kx4k_gqa16x2_causal QWEN_RING_NONBSN2_CPP_BWD
---

# Ascend 950 C++ 单 OpCommand 零 D2D 拷贝量化、按流暂存池、驻留复用、非 BSN2 池内转置与 S1 BSND_TVQ / Ring LSE 融合

> **适用平台、版本与语言范围**：Ascend 950（`Ascend950DT_9582 32C exclusive card`，`dav-c310` / `arch35`，`32` AIC + `64` AIV）、CANN `9.3.0-V100R001C12B136` 与 `9.2.0-B050`；模型/算子范围：MXFP8 `FlashAttention` / `FlashAttentionGrad`（`D = 128`，连续 `B == 1` `SBH [S, 1, N*128]`，含 `BSN2` `N_kv >= 8` 与非 `BSN2` `1 <= N_kv < 8` GQA/MQA/WAN 全形状及双卡 Ring `CP2`）。**语言与层次边界**：核心异步下发、零拷贝描述符、按流暂存池、闭包内 `aclnnPermute`、`0x42534E44` `BSND_TVQ` 直读与 Ring `LSE` 算术融合位于 **C++ PyTorch / `torch_npu` 扩展层**（`src/fag/host/raw_do_host/raw_do_extension.cpp`，调用 `at_npu::native::OpCommand`、`c10_npu::NPUCachingAllocator` 及 `libopapi.so` / `libopapi_math.so` 二段式 C 接口），跨步驻留切片与 `QwenRawDoFlashAttention` 调度位于 **Python 适配层**（`src/fag/host/qwen_sbh_packer.py`、`src/fag/host/qwen_ring_sbh.patch`）；底层 `R31` 设备内核 ELF（`4fe6e0f2...`）保持零改动。
>
> **来源说明（2026-11-28，脱敏源码与产物指纹）**：全部 `msprof` 双表追踪（`op_summary` + `task_time`）、`29` 形状 `(O, LSE, 独占写梯度)` `0-ULP` 逐位一致（`3/29` 三梯度同时逐位一致，其余 `26/29` 原子归约梯度按 `rel_l2` 门槛通过）、`20` 形状 `160/160` 数值校验及同卡 `ABCD-DCBA` 时延均来自独占物理卡实测与三轮非作者独立复核：
> - **R33 基线（`BSN2` 零拷贝 + 暂存池 + `CP2` 驻留复用）**：`mxfp8-fa-fag @ 337121158cf88fd21ee39382e7906c5a10b418fc`（静态文本定位）、CANN 9.3.0 设备核 `4fe6e0f256412d09bae1b4fd92e9d64c0cde81945f50ca6126045961ad30dc7c`、C++ 扩展 `66e30342eb4eae93ba5ee0a0abf7a2f4b80d355d116bc44ff1ed854fac60b002`、`R33_BENCHMARK_REPORT.json`（`95e3740a82cb6f3b9aa42d8fa00741f7f3b41b1869affd6d8cdc1980ec355b33`）、独立复核 `R33_INDEPENDENT_VERIFIER_REPORT.json`（`e61e4160086666d4803a7623d5723fc867abb986a8bb402476f3a0c0d7356e6a`）；
> - **R34 增补（非 `BSN2` `N_kv < 8` 池内 `ACL_UINT8`/`ACL_INT16` `aclnnPermute` 全量 `21/21` 统一）**：`mxfp8-fa-fag @ d2dee41d6c5cfc0a4cb20f73c60d34673abd2040`、同一设备核 `4fe6e0f256412d09bae1b4fd92e9d64c0cde81945f50ca6126045961ad30dc7c`、C++ 扩展 `codex04_raw_do_qwen_grad.so`（`28bc45c7b45c05f5a37b8e0c819c075270a82da01a28ba47b6a970a7a1285d78`）、`R34_BENCHMARK_REPORT.json`（`ebebfc83cf835d4ce04d706566732c0842ec495ee059bb4bf1a2bf2f6fe3b388`）、独立复核 `R34_INDEPENDENT_VERIFIER_REPORT.json`（`285ca104a6486c2d9a003ee2fe9c62d6a8cbbfa1b0e2d70f4a834ae90739582f`）；
> - **R35 增补（`S1` `BSND_TVQ` `0x42534E44` 半数转置消除 + 真实 `QwenRawDoFlashAttention` Ring `LSE` 单闭包融合）**：`mxfp8-fa-fag @ 5a2e88632d49bcfb0c818bf903a3e3939d2cf72d`、同一设备核 `4fe6e0f256412d09bae1b4fd92e9d64c0cde81945f50ca6126045961ad30dc7c`、C++ 扩展 `codex04_raw_do_qwen_grad.so`（`cef90c331d27e551e62a14cd41dd2498050d51b69ad29a1c71fbc02a652433b7`）、`R35_MSPROF_PROOF.json`（`f27a5878f41ce0e23d97047e1a010daa7dc1e5da12a21d8ec898dcb470ce9558`）、`R35_PARITY_REPORT.json`（`d02c492ec6e22f60692a459842efddacde585269b1cb8ee91bcbff977c1c1dc1`）、`R35_20CASE_PRECISION_REPORT.json`（`896e365e14ea1165d965ba9f5554de2679a15e561d23e0a293c1439e5ce19bc4`）、`R35_BENCHMARK_REPORT.json`（`4e980dffe29d91d7eafa424a3b6cfe290d29df7ef57984516ecafe6a1d735638`）及独立复核 `R35_INDEPENDENT_VERIFIER_REPORT.json`（`96457492504872d97c437a28851da716121e9e06fa2a45a1067bf989676639d4`）；本卡以 `draft` 收录。

## 适用场景

1. **清零 `Transpose` 后，全局 `8K CP2` 含打包仍卡在 `1.73–1.82 ms`（落后免量化 `BF16` `1.55–1.56 ms`）**：Python 层多次 `torch.cat` / `.view()`、同步 `GetWorkspaceSize` 或 C++ 层 `aclrtMemcpyAsync` D2D 拼接拷贝（每步前反向共 `6.0` 个 `MEMCPY_ASYNC` 任务）吃掉 `0.18–0.27 ms`。
2. **`16K–32K` 长序列含打包与纯核差距随序列平方外放大（`+1.39 ~ +1.73 ms`）**：将 `[Q, dO, K, V]` 拷入连续拼接缓冲在 `32K×32K` 单次产生 **`256–512 MiB` 暂存分配与 `512 MiB–1.02 GiB` HBM 额外读写**，冲刷 `128 MiB` L2 缓存，且每次对临时缓冲调 `at::empty` + `NPUCachingAllocator::recordStream` 引发延迟释放抖动。
3. **Ring `CP2` 跨步重复量化与真实消费端逐元素算子碎片**：Step 0 与 Step 1 共享驻留的 `Q`（前向）和 `(Q, dO)`（反向）；且真实 `QwenRawDoFlashAttention` Ring 训练每层额外拆出 `BroadcastTo / Fill / StridedSlice / Log / Add`（`lse = torch.log(sum) + maximum`），每层产生 `12` 次独立 `OpCommand` 下发。
4. **`N_kv < 8` 非 `BSN2` 形状（如 `16:2` GQA、`5:5` WAN、`16:1` MQA）打包税与冗余转置**：因 `N_kv * 128 < 1024` 不满足 `BSN2` 512 B 扇区条件，回退 Python 拼接额外付出 `2–5` 次 `ConcatD`；即便合入 C++ 池内 `4` 次 `aclnnPermute`，在 `S1 Q-Stationary` GQA/MQA 上内核原本已具备直读未转置 `[Sq, N*128]` `(Q_T, dO_T, V_T)` 的硬件分支，继续转置 `[qt, dt]` 与 `vt` 仍浪费 `50%` 转置带宽与两次算子启动。

## 一、C++ 单 `OpCommand` 零 D2D 拷贝原位量化与按流持久暂存池（C++ 扩展层）

在 C++ 扩展中用单个 `at_npu::native::OpCommand` 异步闭包统一缓存 `GetWorkspaceSize` 并串联量化与注意力主核，彻底移除 `ConcatD`；配合按流持久暂存池消去 `at::empty + recordStream` 分配开销后，在全部 `64` 行整除形状上启用零 D2D 拷贝原位量化：

1. **前向零 D2D 拷贝原位量化（`sbh_fwd_mxfp8_fused`，`Sq % 64 == 0 && Skv % 64 == 0`）**：`aclnnDynamicMxQuant(axis=-1)` 沿 `128` 尾维逐行独立规约，直接对原始 `q_sbh` 与 `k_sbh` 原位量化（`32K` 省 `256 MiB` 显存与 `512 MiB` HBM 读写）。
2. **反向 `64` 行整除零 D2D 拷贝原位双轴量化（`sbh_bwd_mxfp8_fused`，`Sq % 64 == 0 && Skv % 64 == 0 && min(Sq, Skv) >= 128`）**：`aclnnDynamicMxQuantWithDualAxis` 在每 `64` 行超块边界严格解耦，`64` 整除形状直接原位下发 `4` 次双轴量化（`MEMCPY_ASYNC` 归零）；非 `64` 整除尾块自动回退至 `aclrtMemcpyAsync` + 尾行 `aclrtMemsetAsync(0)` 清零，确保数值安全。

```cpp
// C++ PyTorch/torch_npu 扩展 (raw_do_extension.cpp): 按 (device, acl_stream) 隔离的持久暂存池
struct StreamScratchEntry { at::Tensor buf; size_t cap_bytes = 0; };
static at::Tensor AcquireStreamScratchBuf(const at::Tensor& ref, aclrtStream stream, size_t total_bytes) {
    if (!ReuseScratchEnabled()) { return at::empty({static_cast<int64_t>(total_bytes)}, ref.options().dtype(at::kByte)); }
    const int dev_idx = ref.device().index();
    const auto key = std::make_pair(dev_idx, reinterpret_cast<uintptr_t>(stream));
    std::lock_guard<std::mutex> lk(g_scratch_mu);
    auto& entry = g_scratch_pool[key];
    if (!entry.buf.defined() || entry.cap_bytes < total_bytes) {
        if (entry.buf.defined()) {
            c10_npu::NPUCachingAllocator::recordStream(entry.buf.storage().data_ptr(), c10_npu::getCurrentNPUStream(dev_idx));
        }
        entry.buf = at::empty({static_cast<int64_t>(total_bytes)}, ref.options().dtype(at::kByte));
        entry.cap_bytes = total_bytes;
    }
    return entry.buf;
}
```

## 二、Ring `CP2` 驻留 `Q` / `(Q, dO)` 64 行超块预量化跨步复用（C++ + Python 协同）

Step 0 调用 `sbh_fwd_mxfp8_emit_q` / `sbh_bwd_mxfp8_emit_qdo` 直接产出驻留量化缓存；Step 1 当 `q_step1` 为同一底层存储的 `64` 行对齐连续切片（`row_offset % 64 == 0 && sq_sub % 64 == 0`）时，零拷贝切片传入 `sbh_fwd_mxfp8_qpre` / `sbh_bwd_mxfp8_qpre`，仅量化新收到的 `K, V`（Step 1 `DynamicMxQuant` `3.0 -> 2.0`、双轴量化 `4.0 -> 2.0`，同时覆盖 `BSN2` `16:16` 与非 `BSN2` `16:2` GQA），并在消费后立即清空缓存释放显存。

## 三、非 `BSN2`（`N_kv < 8`）闭包内字节保序 `aclnnPermute` 与全形状统一（C++ `libopapi` 层）

CANN `9.3.0` 官方头文件 `aclnn_permute.h` 的 `aclnnPermuteGetWorkspaceSize(self, dims, out, ...)` **不支持 `ACL_FLOAT8_E4M3FN` 与 `ACL_FLOAT8_E8M0`**（且对 `E8M0` 调转置会落入 `libtf_kernels.so` TF AICPU `Transpose` 报 `errorCode=0x2a`）。在 `sbh_bwd_mxfp8_impl`（`is_bsn2 == false`）的同一 `OpCommand` 闭包内，利用字节搬运等价性将 5 个转置槽直接切分在 `AcquireStreamScratchBuf` 连续 512 B 对齐槽位上：
1. **`qt, dt` 相邻槽 4D 合并转置（`ACL_UINT8`）**：将 `ys_q_sc_p` 与 `ys_do_sc_p` 在暂存池中紧邻排列；当 `Sq % 64 == 0 && Nq > 1` 时合并为 **1 次** 4D `aclnnPermute`（`{2, Sq, Nq, 128} -> dims={0,2,1,3} -> {2, Nq, Sq, 128}`，`ACL_UINT8`），省去 1 次算子启动；`Nq == 1` 时直接省去转置。
2. **`kt` 2D 矩阵转置与 `vt` 3D 转置（`ACL_UINT8`）**：`kt` 走 2D `{Skv, Nkv*128} -> dims={1,0} -> {Nkv*128, Skv}`（`ACL_UINT8`）；`vt` 在 `Nkv > 1` 时走 3D `{Skv, Nkv, 128} -> dims={1,0,2} -> {Nkv, Skv, 128}`（`Nkv == 1` MQA 直接省去 `vt` 转置）。
3. **`k_descale_t` 奇偶对保序 3D 转置（`ACL_INT16`）**：双轴量化输出的 `ss_k` 形状为 `[sc_kv, Nkv, 128, 2]`（末尾 `2` 字节为奇偶 `E8M0` 对），将其视作 **3D `ACL_INT16` `{sc_kv, Nkv, 128}`** 执行 `dims={2,1,0} -> {128, Nkv, sc_kv}`，100% 运行在 `AI_VECTOR_CORE`（`AI_CPU == 0.0`），随后在 `fag_descs` 中零拷贝重标为连续 `ACL_FLOAT8_E8M0` `{128, Nkv, sc_kv, 2}`。
4. **零 D2H 同步判据**：由 Host Python 直接传入已知布尔常量 `is_bsn2`（严禁在 NPU `metadata` 张量上调 `.item<int32_t>()` 触发每步同步 D2H 拷贝）。

## 四、`S1` 非 `BSN2` `BSND_TVQ`（`0x42534E44`）半数转置消除与 Ring `CP2` `LSE` 单闭包融合（C++ + Python 协同）

在不改动 `R31` 设备内核 ELF（`4fe6e0f2...`）的前提下，同时打通两处残余 Host/设备开销：
1. **激活内核既有 `0x42534E44`（`"BSND"` `bsndTvqMode`）消除 `[qt, dt]` 与 `vt` 转置（`Transpose/step` `4.0 -> 2.0`）**：
   - 当 `1 <= N_kv < 8` 非 `BSN2` 形状命中 `S1-Q-Stationary` 路由（`Sq >= 256 && Skv >= 128 && Nq >= 8 && 1 <= Nkv < 8 && Nq % Nkv == 0 && (Nq*128) % 512 == 0` 且满足 `IsCleanS1BsndTvqEligible` 瓦片数判据，涵盖 `4K×4K` / `8K×8K` `16:2` GQA 等 `64` 整除形状及 **`504×504` `16:2` GQA、`504×504` `16:1` MQA 等 `8` 整除非 `64` 整除掩码尾块守门形状**）时，Host 传入预缓存的 `metadata = [0x42534E44, Nq*128, Nkv*128, 0]`；
   - C++ `sbh_bwd_mxfp8_impl` 直接将双轴量化产出的连续 `[Sq, Nq*128]` `(ys_q, ys_do)` 与 `[Skv, Nkv*128]` `ys_v`（非 `64` 整除时取对齐填充槽内的精确前 `Sq` / `Skv` 有效行）零拷贝重标喂入 `Codex04MxFlashAttnGrad`，仅保留 `kt`（2D `ACL_UINT8`）与 `k_descale_t`（3D `ACL_INT16`）**2 次**池内 `aclnnPermute`（对 `4K×4K` `16:2` GQA 单步省去 `36 MiB` HBM 搬运与 `2` 次算子下发）。
2. **真实 `QwenRawDoFlashAttention` Ring `CP2` `(maximum, sum) / LSE` 单 `OpCommand` 融合（默认 `QWEN_RING_DIRECT_DUAL_SBH=1`，每层 `12 -> 4` 次 `OpCommand`）**：
   - **前向 `sbh_fwd_mxfp8_ring` / `sbh_fwd_mxfp8_emit_q_ring` / `sbh_fwd_mxfp8_qpre_ring`**：在注意力主核的同一 C++ `OpCommand` 闭包内用 `lse_scratch -> aclnnExpand` 生成 `maximum [1, Nq, Sq, 8]` 并用 `aclnnInplaceOne` 初始化连续 `sum [1, Nq, Sq, 8]`（供 `aclnnRingAttentionUpdate` 原位累加），消去 Python 侧独立 `BroadcastTo / Fill` 下发；
   - **反向 `sbh_bwd_mxfp8_ring` / `sbh_bwd_mxfp8_emit_qdo_ring`**：在同一 C++ `OpCommand` 闭包内通过 `libopapi_math.so` 的 `aclnnLog(total[..., 0])` + `aclnnAdd(maximum[..., 0], alpha=1.0f)` 直接还原连续 `lse [1, Nq, Sq]`，并在 Step 0 产出 `lse_cache` 供 Step 1 零开销切片复用 `lse_c[:, :, r0:r1]`（Step 1 `0` 次 `Log/Add`；非连续 `lse` 亦可在闭包内经 `aclnnInplaceCopy` 归整），彻底消去每层胶水算子与额外流下发气泡。

## 验证信号

- **`msprof` 双表实证（`MEMCPY_ASYNC` `6.0 -> 0.0`，`ConcatD -> 0.0`，`AI_CPU == 0.0`，`16:2` GQA `Transpose/step` `4.0 -> 2.0`）**（来源平台：Ascend 950；证据等级：artifact_verified）：
  - `4K×4K` 与 `16K×16K`（`BSN2`）：每步前反向 `MEMCPY_ASYNC` 由 **`6.0` 次（`85.50 / 299.52 us`）降至 `0.0` 次**；
  - `4K×4K` `16:2` GQA（非 `BSN2` `S1`）：`ConcatD/step` `2.0 -> 0.0`、`Transpose/step` 由 `R34` 的 `4.0` 再降至 **`2.0`（`-50%`）**，`MEMCPY_ASYNC = 0.0`，`AI_CPU = 0.0`；热 5 步整反向硬件设备跨度由 `R33` `710.60 us` -> `R34` `517.07 us` -> **`R35` `492.64 us`（较 `R34` 再降 `-24.43 us`，较 `R33` 累计 `-30.7%`）**；真实 Ring E2E 单步消去全部 `BroadcastTo / Fill / StridedSlice`（设备跨度 `720.94 -> 699.05 us`）；
  - `WAN 32760` `5:5`（非 `64` 整除 + 非 `BSN2` `S2`）：`ConcatD/step` `5.0 -> 0.0`，`ZerosLike` `4.0 -> 0.0`，`AI_CPU = 0.0`，热 5 步整反向硬件跨度 `11,422.15 -> 11,295.40 us`。
- **`29/29` 形状独占写张量 `0-ULP` 逐位一致与 `20/20` 形状 `160/160 PASS`**：在 `20` 个 Qwen 形状、`WAN 32760`、`8` 个非 `64` 整除 / `S1 BSND_TVQ` 边界形状（含 `504×504` `16:2` GQA 与 `16:1` MQA 尾块守门，`cpp_bwd_bsnd_tvq_active = true`）及真实 `QwenRawDoFlashAttention` Ring `LSE` 融合上，前向 `(O, LSE)` 与按调度独占写的反向梯度（`S1` 下 `dQ`、`S2` 下 `dK/dV`）均为 **`29/29` 逐位一致（`0-ULP`，`torch.equal`）**，三梯度同时逐位一致为 `3/29`，其余 `26/29` 例跨核 `SetAtomicAdd<float>` 原子归约梯度按 parity runner `rel_l2` 门槛全部通过（非有限值 `0`）；另表 `20/20` Qwen 形状双标杆复核 **`160/160 PASS`**（`cpp_bwd_bsnd_tvq_cases = 1/20`）（来源平台：Ascend 950；证据等级：artifact_verified）。
- **同卡 `ABCD-DCBA` 20 热样本端到端提速**（来源平台：Ascend 950；证据等级：artifact_verified）：
  - `4K×4K` `16:2` GQA 含打包反向由 `R33` `0.829 ms` -> `R34` `0.692 ms` -> **`R35` `0.609 ms`（较 `R34` 再快 `-11.9%` / `-0.083 ms`，较 `R33` 累计 `-26.5%`；含打包总耗时 `0.854 ms` 达 `HiF8` `1.470 ms` 的 `1.72x`）**；
  - 真实 `QwenRawDoFlashAttention` 双步 Ring `CP2`（含 `(max, sum) / LSE` 合并）：`8K`（`16:16`）由 `1.697 -> 1.622–1.625 ms`（`-0.075 ms`）、`8K_GQA16x2` 由 `1.754 -> 1.640 ms`（`-0.114 ms`，`0.97x` BF16）、`16K` 由 `4.720 -> 4.606 ms`（`-0.114 ms`，`1.13x` BF16）、`32K` 由 `16.822 -> 16.584 ms`（`-0.238 ms`，`1.27x` BF16）、`64K` 达 **`62.349 ms`（`1.34x` BF16）**；纯算子双步串联 `CP2` `64K` 达 **`61.861–62.054 ms`（`1.34x–1.35x` BF16）**。

## 失效边界

1. **非 `64` 整除序列长度严禁走原位零拷贝量化（`zero_copy_bwd`），但命中 `S1` 准入的 `8` 整除尾块仍正常激活 `BSND_TVQ`**：当 `Sq % 64 != 0` 或 `Skv % 64 != 0`（如 `WAN 32760`、`504`）时，必须走 `aclrtMemcpyAsync` + 尾行 `aclrtMemsetAsync(0)` 路径；若该形状回落 `metadata[0] == 0`（如 `WAN 32760`），`ys_q` 与 `ys_do` 之间隔有对齐填充行，不可合并 `[qt, dt]` 4D `Permute`，须分别按精确有效行数 `Sq` 转置；若该形状命中 `S1` 准入（如 `504×504` `16:2` GQA 与 `16:1` MQA），其前 `Sq` / `Skv` 有效行在各自槽位内仍满足 `rowStride = N*128` 连续排布，可安全激活 `0x42534E44` 直读并由内核掩码裁剪 `504 % 64 = 56` 尾行。
2. **`0x42534E44` `BSND_TVQ` 仅限命中内核 `S1-Q-Stationary` 准入判据的 `1 <= N_kv < 8` 形状**：内核仅在 `S1` 分支实现了 `bsndTvqMode` 的 `rowStride = N*128` 2D DMA 切片；在走 `S2-KV-Stationary` 的长序列非 `BSN2` 形状（如 `32K×32K` `16:2` GQA 或 `WAN 5:5`）以及 `Sq < 256` 极短块（如 `128×128` `16:2`）上**严禁强开 `0x42534E44`**，必须保持 `R34` 的 `4` 次池内 `aclnnPermute`。此外，Host 侧 `bsnd_s1_tvq_supported` 与 `IsCleanS1BsndTvqEligible` 默认按 `32-AIC` SKU（`n_blocks=32`）判定 `total_k2 <= 2*n_blocks`；若迁移至 `24/28-AIC` SKU，必须显式传入运行时 `cube_core_num` 以防 `48 < total_k2 <= 64` 形状在设备侧回落 `S2`。
3. **按流暂存池、`aclnnPermute` 与 `libopapi_math.so` 类型铁律**：暂存池键必须包含 `(device_index, acl_stream)`，扩容替换旧 `entry.buf` 前必须调 `NPUCachingAllocator::recordStream`；`aclnnPermute` 描述符**严禁传 `ACL_FLOAT8_E4M3FN` 或 `ACL_FLOAT8_E8M0`**（数据面统一用 `ACL_UINT8`、双字节 `E8M0` 对统一用 3D `ACL_INT16`）；`aclnnLog` 符号位于 `libopapi_math.so`（主 `libopapi.so` 未导出），且 `aclnnAdd` 的 `alpha` 必须用 `aclCreateScalar(&one_f, ACL_FLOAT)` 构造并在 `Process` 后 `aclDestroyScalar`。
4. **Ring 跨步切片复用的 `64` 行对齐与长序列计算主导边界**：仅当 `row_offset % 64 == 0 && sq_sub % 64 == 0` 且共享连续底层存储时才可切片复用 `E8M0` 尺度；在主核长达 `10.8–30.8 ms` 且计算管线饱和的超长块（如 `WAN 32760`、`64K CP2`）上，Host 融合主要消除流下发气泡与瞬态分配，墙钟相对变化在 `±0.5%` 量级属正常物理现象。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`OpCommand aclnnDynamicMxQuantWithDualAxis zero-copy`、`MEMCPY_ASYNC 6.0 to 0.0 msprof MXFP8 SBH`、`NPUCachingAllocator recordStream deferred free scratch arena`、`8K CP2 With-Packing slower than BF16 1.554 ms`、`QWEN_RING_ZERO_COPY_QUANT 64-aligned in-place MXFP8 quant`、`Ring CP2 stationary Q dO quant slice reuse`、`aclnnPermute ACL_INT16 E8M0 k_descale_t non-BSN2 GQA`、`BSND_TVQ 0x42534E44 S1 GQA Transpose 4 to 2`、`QwenRawDoFlashAttention sbh_fwd_mxfp8_ring sbh_bwd_mxfp8_ring aclnnLog`

## 相关知识

- [Ascend 950 E8M0 转置 0x2a 异常与分页逐输入视图守卫](../runtime/mxfp8_e8m0_transpose_aicpu_0x2a_and_pa_per_input_view_stride_950.md)：揭示 `E8M0` 直接转置落入 `libtf_kernels.so` `0x2a` 的根因；漏看并在 C++ `aclnnPermute` 传 `ACL_FLOAT8_E8M0` 会直接报错或回退 AICPU。
- [Ascend 950 BSN2 五张量零转置直读与 LoadDataToL0BMx 对角块步距修正](bsn2_zero_transpose_kt_loadl0bmx_srcstride16_and_s1_s2_direct_read_950.md)：提供 `N_kv >= 8` 时 `0x42534E32` 五张量零转置内核契约与 `S1` `bsndTvqMode` 设备侧 DMA 机制；漏看会在 `N_kv >= 8` 误付 `4` 次转置或在 `S2` 形状误开 `0x42534E44`。
- [Ascend 950 因果互补波次均衡、KV 饥饿 S1 路由与拼接双轴量化](causal_complementary_wave_balance_s1_kv_starvation_and_concat_sbh_quant_950.md)：提供 `16:2` GQA 命中的 `S1-Q-Stationary` 路由判据（`Sq <= 16384`）；本卡在此判据内激活 `0x42534E44` 再省 `50%` 转置。
