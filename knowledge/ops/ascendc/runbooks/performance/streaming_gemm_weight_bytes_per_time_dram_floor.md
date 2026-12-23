---
type: "Runbook"
title: "判 GEMM 是否到等效带宽上限：每 fire 字节/耗时反推"
description: "用每个 GEMM 实际搬运的权重字节除以 msprof 耗时反推等效带宽；三个规模落在约 90–105 GB/s 的同带，结合冷态驱逐探针，可推断权重流已贴住 DRAM 上限，继续调 tiling 收益有限。"
tags: [task.optimization, topic.performance.analysis, topic.memory, topic.data_movement.memory_access]
status: stable
sources: []
created_at: '2026-12-02T00:00:00Z'
updated_at: '2026-12-22T12:45:04Z'
platforms: [310p]
---

# 判 GEMM 是否到等效带宽上限：每 fire 字节/耗时反推

## 现象

在 Ascend310P3 上优化 WeightedPermuteMLP 的 Stage-6 后期，大 shape 用例的逐算子画像显示 GEMM 占 74%–95%。此时已经做过 k-chunk 放大（80→160，相对上一轮 geomean 1.0531）与屏障瘦身；继续调 tiling 是否还有空间，需要区分"计算/调度未吃满"与"权重流已贴住 DRAM"。直觉上会看 cube 利用率或 FLOPs，但本算子的 GEMM 是**权重流式**的：h/w 分支每层要流一份远大于真实权重的高维展开权重（两个 limb），时间由权重字节而非 FLOPs 决定。

做法：在模型内给每次 GEMM 调用计时并打印实参，拿到每个分支的 M/N/K/kc；再用 msprof 的 Task_Duration 拿 kernel 时间；按"该次 GEMM 实际从 GM 读入的权重字节（hi+lo 两个 limb，各 2 B/元素）÷ 时间"反推等效带宽。三个不同规模的用例分别得到约 91、102、104 GB/s，稳定在 90–105 GB/s 的带内。

**注意**：这里得到的是"等效带宽"，不是平台 DRAM 峰值；把它解读为"已到 DRAM 地板"是**推断**，不是实测事实（见失效边界）。

## 适用场景

- 工程形态：kernel 直调，自定义高阶 Matmul；host 侧可拿到每次调用的实参与权重打包形状。
- API 路径：msprof Task_Duration；`gemm3v2` 的 `M/N/K/kc/nseg` 参数与 NZ 权重 buffer 形状。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200），CANN 9.0.0（与 frontmatter `platforms` 一致）。
- 适用粒度：`platform_wide`（判定方法）；具体带宽带只适用于本平台。
- 路线优先级：`recommended_fastpath`（用于决定"停止调 tiling / 转向减字节"）。
- 明确不适用/未验证场景：权重可驻留 L1/L2、或 A 复用主导的 GEMM（此时带宽公式不同）；未在 950/A2 验证。

## 判别方法

**触发**：GEMM 已是大头，且 tiling（kc/MT/NT）调整的收益开始落在噪声内（<5%）。此时不要继续盲调，先判是否贴住带宽上限。

**可执行步骤**：

1. 在模型内包一层计时/打印，记录每次 `gemm3v2` 的 `(M, N, K, kc, nseg, mt, nt)` 与权重 buffer 形状。
2. 计算该次 GEMM 实际搬运的权重字节：

   ```text
   weight_bytes ≈ ceil(N/16)·kp·16 · 2 B · nlimb
   kp = ceil16-then-kc-multiple(K)
   nlimb = 2 (hi + lo)
   ```

   注意 B 操作数按 N 方向分块，每个 m-tile 可能重读同一份 B，因此实际流量还要乘 `ceil(M/mt)`；先用单 m-tile 或已知 tile 轮数校正。
3. 用 msprof `Task_Duration` 取该 kernel 的时间（同 case、同窗口、ref-drift 归一）。
4. `等效带宽 = weight_bytes / time`。若多个不同规模都落在同一带附近（本平台观测 90–105 GB/s），且提高 tiling 不再提升，则**推断**权重流已贴住 DRAM。
5. 关键排除步骤：用冷态驱逐探针（每次新张量 + 64 MB 驱逐缓冲）复测同一量级——若冷态仍落在同带，才排除"读数被 L2 缓存"的假象。

**原始观测**（tool output / 会话记录）：

```text
用例规模 A：等效带宽约 104 GB/s
用例规模 B：约 102 GB/s
用例规模 C：约 91 GB/s
```

（按该次 GEMM 的 hi+lo 权重字节 ÷ 同窗口 msprof 耗时计算；单例耗时与字节属任务内部数据，按跨算子纪律不写入卡内。）

**解释（推断）**：三种规模等效带宽稳定，说明不是"staging 形态"或"fire 调度"造成的大幅浪费，而是 GM→L1 的权重流已接近 DRAM 可提供的上限。此结论是推断，因为本卡没有直接测平台峰值，也没有把 L2 命中率量化到 0；冷态驱逐探针只用来排除明显的 L2 假象。此时继续放大 kc/改 MT 只能改变分块数与 tile 轮数，不能减少字节，收益必然有限。

## 解决配方（判据 + 减字节的唯一方向）

- 先停止 tiling 微调，把优化目标改为"减少权重字节"。
- 本算子的字节数由语义决定：h/w 分支是稠密 `(H·S)×(H·S)` 线性层，权重按 2 个 fp16 limb 存储 = **4 B/参数**，与参考实现的 fp32 权重**等量**；因此与 reference 相比没有字节优势。
- 唯一能减半字节的办法是只流 hi limb（单 limb + fp32 累加）。该路线被精度契约否决：`max_abs_error` 只有 ~1e-3，但 `matched_ratio` 0.76/0.77 < 0.99。
- 因此在本算子上，GEMM 侧的可优化空间已经封闭；剩余优化应转向向量胶水层（acast/restore/combine）的搬运粒度。

## 设计决策

- 用"字节/时间"而不是 cube 利用率作为主判据：流式 GEMM 的时间由字节决定，cube 利用率会被等待掩盖。
- 用多个规模交叉验证，而不是单点：单点可能恰好被 L2/调度影响；三个规模同带才可信。
- 用冷态驱逐探针作为排除 L2 的关键证据，而不是只凭热态读数；但冷态探针不是峰值标定，因此结论仍标"推断"。
- 没有把参考实现的 fp32 权重也算作"多于我们"：它同样流 4 B/参数，且还要每 forward 做 cast/transdata。
- 没有继续尝试"压缩权重/更低精度"：精度契约要求 fp32 级真值，单 limb 数学上不可行。

## 系统信息

- 工具链：CANN 9.0.0，`SOC_VERSION=Ascend310P3`。
- 目标平台：Ascend310P3（dav-m200），8 核；HBM 43 GB。
- 相关文件：`model_new_ascendc.py`（GEMM 调用与权重打包）、`scripts/gemm_call_timing.py`（模型内计时/打印实参）、`scripts/gemm_stage_probe.py`（冷/热态探针）、msprof quick 采集目录。
- 观测：msprof `Task_Duration`；`gemm3v2` 的实参与 NZ 权重形状。
- 冷态探针：每次新张量 + 64 MB 驱逐缓冲。

## 性能影响

- 判定为贴住带宽上限后，继续调 tiling 的实验（baseK 解耦、kc 放大）确实只得到 −1.8%～+1.35% 的净结果，并有可复现单例回退（见 baseK 卡），支持"已封死"的结论。
- 与参考实现相比：同一 GEMM 的权重字节均为 4 B/参数，带宽上没有优势；端到端差异主要来自参考实现的 per-forward cast/transdata（见 [vendor 对比卡](vendor_compare_kernel_vs_operator_transdata_share.md)）。
- 参照路线：opt32 的 GEMM 形态；来源平台：310P。

## 预防

- 在看到"GEMM 占比高"时，先算字节/时间，再决定调 tiling 还是减字节；不要用 FLOPs 或 cube 利用率直接下结论。
- 权重流量的公式要乘上 m-tile 轮数（B 在不同 m-tile 间可能重读），否则会低估字节、误判未到上限。
- 多规模交叉：至少两个数量级差异的用例，等效带宽应落在同一带内。
- 用冷态驱逐探针排除 L2 假象，不要把热态读数直接当 DRAM 上限。
- 若发现等效带宽明显低于平台上限（例如只有一半），才值得查 staging 形态/重叠。

## 验证信号

来源说明：以下为该会话在 Ascend310P3 上的模型内计时、msprof quick 采集与冷/热态探针；只列可算的字节/时间与等效带宽，不列绝对单跑耗时。

- 三个不同规模的 h/w GEMM，按权重字节/耗时反推的等效带宽分别约为 104、102、91 GB/s，稳定在 90–105 GB/s（来源平台：310P；证据等级：tool_observed）。
- 冷态探针（每次新张量 + 64 MB 驱逐缓冲）仍复现同一量级的等效带宽，排除了"探针被 L2 缓存"的假象（来源平台：310P；证据等级：tool_observed）。
- 降低字节的唯一尝试（单 limb）在精度契约上失败（matched_ratio 0.76/0.77）（来源平台：310P；证据等级：tool_observed）。

## 失效边界

- **"已到 DRAM 地板"是推断，不是实测平台峰值**：本卡只证明三个规模的等效带宽落在 90–105 GB/s 同带，并用冷态驱逐探针排除了明显 L2 假象；没有做峰值标定，也没有量化残余 L2 命中率。
- 只适用于"权重流式、B 远大于 A"、且 B 不能驻留 L1/L2 的 GEMM；若权重可缓存（如参考实现刚被 TransData 写入 L2），等效带宽可高于 DRAM 上限，此时不能判"已到地板"。
- 公式中的字节需要按实际 m-tile 轮数校正；不同 tile 分发策略会改变 B 的重读次数。
- 90–105 GB/s 是 310P 的观测带；其他平台/其他 HBM 配置未验证。
- 未验证，推断可迁移：其他 310P 上的流式 Matmul；950/A2 的带宽与缓存层级不同，不可套用。
- 未决项：A 操作数的冗余重读（每个 n-tile 重搬 A）未被本卡量化；它属于另一条优化线，未在本 trace 追到底。

## 坏实践

- 用 FLOPs 解释流式 GEMM 的耗时：同 FLOPs 的 h/w 分支可以慢 11–23×，因为字节与分块数不同。
- 单点测等效带宽就下结论：必须多规模交叉，并排除 L2 命中。
- 把"等效带宽落在同带"直接写成"平台 DRAM 峰值"：这是推断，缺少峰值标定。
- 到了带宽上限还继续调 kc/MT：只会改变分块数，不会减少字节；收益落在噪声内。

## 误诊

- 曾按"每核 5.75 GB/s"的历史记录估算上限，得出"还有 3.6× 空间"的错误结论；那是 Nd2Nz 软件路径的数，不是 DataCopy/DRAM 的实际上限。实测等效带宽 90–105 GB/s 后该估算被推翻。
- 曾把 vendor 的 GEMM 更快归因为"vendor 实现更强"；实际更可能是它的 B 刚被 TransData 写入、读数命中缓存（该缓存解释是推断，见 vendor 对比卡）。
