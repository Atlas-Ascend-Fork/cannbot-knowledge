---
type: "Runbook"
title: "h/w GEMM 开销随 K 分块数 — kc 80→160 与 L0A 上限"
description: "同 FLOPs 的分支 GEMM 慢 11–23×，因其开销跟 K 分块数而非 FLOPs 走；把 h/w 的 k-chunk 提到 160 使 nKC 减半，但 L0A 的 MT·kExt·2≤64KB 把 fire-M 压到 64，收益与上限是同一机制的两面。"
tags: [task.optimization, topic.tiling, topic.performance.analysis, topic.programming_model.execution_unit.cube]
status: stable
sources: []
created_at: '2026-12-02T00:00:00Z'
updated_at: '2026-12-22T12:45:04Z'
platforms: [310p]
---

# h/w GEMM 开销随 K 分块数 — kc 80→160 与 L0A 上限

## 现象

在 Ascend310P3（dav-m200）上对 WeightedPermuteMLP 做 Stage-6 优化时，逐 kernel 画像显示：c 分支 GEMM 与 h/w 两个空间分支 GEMM 的理论 FLOPs 相同，但 h/w GEMM 慢 11–23 倍。具体到一个小 shape 用例，c-GEMM 的 K 约为 h-GEMM 的 1/3.6，但同一次 fire 几何（MT×NT×kExt = 128×64×240）下，c 分支 4 个 K 分块、h 分支 15 个 K 分块，耗时比约 11×。初看像是"h/w 分支的计算更重"，但两者输出元素数、K 与 N 的乘积关系并不支持这个解释。把逐 kernel 耗时与 K 分块数（K/kc，kc=80）并排后，耗时比与分块数比同向；进一步在模型内给每次 GEMM 调用计时并打印实参，确认每次 outer K 分块都固定付出一次 `Iterate + GetTensorC + AccumStrip(Add) + 屏障` 的代价。瓶颈是 per-chunk 固定开销，不是 FLOPs，也不是 DRAM 字节（此轮尚未到带宽地板）。

## 适用场景

- 工程形态：kernel 直调（raw launch），host 侧 `model_new_ascendc.py` 调自定义 `gemm3v2` 高阶 Matmul。
- API 路径：`gemm3v2(a_hi, a_lo, b_hi, b_lo, M, N, K, kc, rep, mt, nt, mp, ws, c)`；K 分块由 host 传入的 `kc` 决定，L1 分块与 fire 几何由 `mt/nt` 决定；kernel 侧 `for (k0 ...) { SetTensorA/B; Iterate(); GetTensorC(); }`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200，SOC_VERSION=Ascend310P3），CANN 9.0.0（与 frontmatter `platforms` 一致）。
- 适用粒度：`same_operator`（同一算子的 h/w 分支 GEMM；机制可迁移到其他"同一 GEMM API、K 远大于 N/M"的分支，但未验证）。
- 路线优先级：`recommended_fastpath`（先确认"开销∝K 分块数"，再只对长 K 的 GEMM 加宽 k-chunk，并同步压 fire-M）。
- 明确不适用/未验证场景：K 很短（分块数 ≤4）时收益趋零；M∈(64,128] 且 N 较大时 fire-M 从 128 降到 64 会让 tile 轮数翻倍，净收益可能转负（见失效边界）；未在 950/A2 上验证。

## 根因

两条机制叠加，收益与上限是同一件事的两面。

### 一、收益面：开销 ∝ K 分块数

`gemm3v2` 的 outer K 循环每个分块都执行一次 `Iterate → GetTensorC → AccumStrip(Add) → 屏障`。设每块固定成本 `c_fire`，则

```text
T ≈ n_chunks × c_fire
n_chunks = ceil(K_pad / kc)
```

c 分支 `n_chunks = ceil(320/80) = 4`，h 分支 `ceil(1152/80) = 15`；比值 15/4 = 3.75，实测耗时比约 11×（h 分支还多了一次 staging 与 tile 轮数差异）。方向明确：**减半分块数**比"提高算力利用率"更直接。把 kc 从 80 提到 160 使 `nKC` 减半，代价是 L0A/L0B 容量约束收紧。

### 二、上限面：kc 受 L0A/L0B 64KB 容量约束，且与 fire-M/NT 耦合

fp32 权重拆成 hi/lo limb 后，A/B 各拼三段，`kExt = 3 × kc`。

- L0A 每次 fire 存 A 的 `MT × kExt` 个 fp16：`MT × kExt × 2B ≤ 64KB`。
- L0B 存 B 的 `kExt × NT` 个 fp16：`kExt × NT × 2B ≤ 64KB`。

代入 `kc=160`（`kExt=480`）：

```text
L0A: MT ≤ 65536 / (480 × 2) = 68.27  → fire-M 只能取 64（此前是 128）
L0B: NT ≤ 65536 / (480 × 2) = 68.27  → NT=64 时 480 × 64 × 2 = 61440 B，仍在 64KB 内
```

代入 `kc=80`（`kExt=240`）：L0A 允许 `MT ≤ 136`，所以原来的 MT=128 合法。若只把 kc 提到 160 而仍用 MT=128：`128 × 480 × 2 = 122880 B > 65536 B`，L0A 放不下——这条必须先算，不能只改 kc。反过来，L0B 给出 kc 的硬上限：`kc ≤ 64KB/(3·64·2) = 170.7`，所以 160 是靠上限的合法值。

收益的判别式是**K 分块数下降比 − tile 轮数上升比**，不是单看 K。K 长的用例分块数直接减半；M∈(64,128] 的用例因为 MT 64 会把 m-tile 数从 1 变 2，tile 轮数翻倍，收益被吃掉。

## 解决配方

改动只在 host 侧（`model_new_ascendc.py`），kernel 与 8 个已交付 op 的 schema 不变。

before（修复前，所有六个 GEMM 共用 `KC=80`，h/w 的 K padding 也走 `_kp()`，fire-M 可到 128）：

```python
KC = 80          # gemm k-chunk (kExt = 240; L0A/B caps validated on device)
...
def _kp(k8):
    return _ceil(_ceil(k8, 16), KC)
...
        OPS.gemm3v2(aHh, aHl, w['bh'], w['bl'], Mh, NHP, SHP, KC, 1, hMt, NT, MHP, self._sysws(dev, 'h'), hC)
        OPS.gemm3v2(aWh, aWl, w['bwh'], w['bwl'], Mw, NWP, SWP, KC, 1, wMt, NT, MWP, self._sysws(dev, 'w'), wC)
```

after（逐字取自会话中的 patch：h/w 两路单独用 KCHW=160，fire-M 上限压到 64；c/fc/proj 不动）：

```python
def _kp(k8):
    return _ceil(_ceil(k8, 16), KC)


# opt_iter_32: the h/w branch GEMMs have K = H*S8 / W*S8 (much larger than the
# c GEMM's K on the same FLOPs), and their measured cost scales with the number
# of K-chunks, not with FLOPs.  A wider k-chunk cuts the chunk count at the
# price of MT<=64 (L0A: MT*kExt*2 <= 64KB).
KCHW = 160


def _kph(k8):
    return _ceil(_ceil(k8, 16), KCHW)
```

h/w 的权重打包、K padding 与调用点切到 `_kph`/`KCHW`，c/fc/proj 保持 `_kp`/`KC`，h/w 的 fire-M 固定为 64：

```python
        w['bh'], w['bl'] = pack(dev, spatial_weight('mlp_h.weight', H), _ceil(H * S8, 64), _kph(H * S8))
        w['bwh'], w['bwl'] = pack(dev, spatial_weight('mlp_w.weight', W), _ceil(W * S8, 64), _kph(W * S8))
...
        CP, SHP, SWP = _kp(C), _kph(SH), _kph(SW)
...
        hSmall = Mh <= 32
        wSmall = Mw <= 32
        # kc=160 caps fire M at 64 (L0A MT*kExt*2 <= 64KB)
        hMt = 32 if (hSmall and not wSmall) else 64
        wMt = 32 if (wSmall and not hSmall) else 64
...
        OPS.gemm3v2(aHh, aHl, w['bh'], w['bl'], Mh, NHP, SHP, KCHW, 1, hMt, NT, MHP, self._sysws(dev, 'h'), hC)
        OPS.gemm3v2(aWh, aWl, w['bwh'], w['bwl'], Mw, NWP, SWP, KCHW, 1, wMt, NT, MWP, self._sysws(dev, 'w'), wC)
```

注意：加宽 k-chunk 会改 K 的 padding（`_kph`），务必同步所有权重打包与 limb 数组的 K 尺寸；只改 GEMM 调用会读越界。

## 设计决策

- 只动 h/w 两个 K 重分支，c/fc/proj 保持 `KC=80/MT=128`：c 分支 K 短，分块数小，放大会无谓收紧 fire 几何。
- 没有采用"全 GEMM 统一 160"：fc1/fc2/proj 的 M 常为 batch 行数（小），MT 降到 64 会让小 M 的 tile 更碎。
- 没有把 `baseK`（L0 分块）与 L1 分块解耦：单独解耦实测无收益（opt36 geomean 0.982，见 baseK 解耦无收益卡）。
- 没有做"KCHW 开关按 K 与 M 配对细化"：估算只能再贡献 ~0.4%，不值得再占一次共享卡窗口。
- 保留 32 的窄带：当 h/w 只有一路的 M≤32 时用 32，避免另一路被无谓压低。
- 被放弃的候选：把 KC 提到 160 但保持 MT=128（L0A 放不下，122880 B > 64KB）；把 KC 提到 256（`kExt=768`，MT ≤ 42，fire 轮数上升太多）。
- 属 `recommended_fastpath`（host-only、可回退、有 50 例门禁）。

## 系统信息

- 工具链：CANN 9.0.0（`/usr/local/Ascend/cann-9.0.0/set_env.sh`），bisheng 编译，CMake `-DSOC_VERSION=Ascend310P3`。
- 目标平台：Ascend310P3（dav-m200 / NpuArch=2002），8 个 AI Core；torch 2.9.0+cpu，torch_npu 2.9.0.post2.dev20260410。
- 目录布局：`model_new_ascendc.py`（host 打包/调用）、`kernel/op_kernel/wpmm_glue.cpp`（自定义 GEMM/向量核）、`kernel/build/wpmm_ext*.so`；不改 kernel 时 DSO sha 与改动前逐字节一致。
- 相关文件：`model_new_ascendc.py`（`KC`/`_kp`/`_kph`/`hMt`/`wMt`/`gemm3v2` 调用点，改动）、`kernel/op_kernel/wpmm_glue.cpp`（`Gemm3V2::Run` 的 `nKC` 循环与 `MT/NT/kc` 形参）、`scripts/compare_lane3_pair.py`（同芯片成对比较）。
- 测量方法：同一物理设备、10 例代表性子集、`msprof --quick`、参考臂漂移做负载对照。

## 完整代码

改前调用点（verbatim）：

```python
        OPS.gemm3v2(aHh, aHl, w['bh'], w['bl'], Mh, NHP, SHP, KC, 1, hMt, NT, MHP, self._sysws(dev, 'h'), hC)
        OPS.gemm3v2(aWh, aWl, w['bwh'], w['bwl'], Mw, NWP, SWP, KC, 1, wMt, NT, MWP, self._sysws(dev, 'w'), wC)
```

改后完整因果单元（常量 + padding + 打包 + 调用点）：

```python
KCHW = 160


def _kph(k8):
    return _ceil(_ceil(k8, 16), KCHW)


        w['bh'], w['bl'] = pack(dev, spatial_weight('mlp_h.weight', H), _ceil(H * S8, 64), _kph(H * S8))
        w['bwh'], w['bwl'] = pack(dev, spatial_weight('mlp_w.weight', W), _ceil(W * S8, 64), _kph(W * S8))
        CP, SHP, SWP = _kp(C), _kph(SH), _kph(SW)
        hSmall = Mh <= 32
        wSmall = Mw <= 32
        # kc=160 caps fire M at 64 (L0A MT*kExt*2 <= 64KB)
        hMt = 32 if (hSmall and not wSmall) else 64
        wMt = 32 if (wSmall and not hSmall) else 64
        OPS.gemm3v2(aHh, aHl, w['bh'], w['bl'], Mh, NHP, SHP, KCHW, 1, hMt, NT, MHP, self._sysws(dev, 'h'), hC)
        OPS.gemm3v2(aWh, aWl, w['bwh'], w['bwl'], Mw, NWP, SWP, KCHW, 1, wMt, NT, MWP, self._sysws(dev, 'w'), wC)
```

kernel 侧的 K 分块循环（逐字，仅作机制参照）：

```cpp
        const int32_t nKC = (kp + kc - 1) / kc;
        const int32_t lastKC = kp - (nKC - 1) * kc;
        for (int64_t it = 0; it < rep; ++it) {
            for (int32_t tile = core; tile < nMT * nNT; tile += cores) {
                ...
            }
        }
```

## 性能影响

成对相对对比（参照路线 = 同一候选的 KC=80 / MT=128 版本；来源平台 310P）：同芯片 10 例配对 geomean 1.0531（即相对快约 5.3%），参考臂漂移 1.003（说明两臂负载一致）。逐例相对增益：K 长的小 shape +21.8%/+12.0%/+11.5%/+8.2%，M∈(64,128] 的用例 −3.6%。收益集中在 K 大或 M 小的例；M 在 (64,128] 的例为负。

## 预防

- 先看"每 fire 固定开销 × 分块数"是否主导，再决定调 kc；不要用 FLOPs 或 tile 铺满率解释。
- 调 kc 前先算两条 L0 约束：`kc·nseg·NT·2 ≤ 64KB` 与 `MT·kc·nseg·2 ≤ 64KB`；两者会同时收紧 kc 与 MT。
- 看到"同 fire 几何、不同 K、耗时差很多"时，先数 `n_chunks`，不要先怀疑算力或带宽。
- 加宽 k-chunk 会改 K 的 padding（`_kph`），务必同步所有权重打包与 limb 数组的 K 尺寸。
- 改完先做小规模正确性探针（本会话用 4 例，含最大 K 与边界 M），确认 max_abs_error 与旧版一致，再跑精度门与配对性能。
- 收益判定要用"分块数下降比 − tile 轮数上升比"，不要只看平均 geomean。

## 验证信号

来源说明：以下均来自该会话在 Ascend310P3（device 3）上的同芯片背靠背配对采集与完整精度门；数字为工具输出，不是转述。

- 逐算子 profile：c 分支（K=320、4 个 K 分块）与 h 分支（K=1152、15 个 K 分块）在同一 fire 几何（128×64×240）下耗时比约 11×（来源平台：310P；证据等级：tool_observed）。
- 正确性预检 4/4 PASS 且逐位一致（含最大 K 与边界 M）（来源平台：310P；证据等级：tool_observed）。
- 10 例配对：候选/基线 geomean 1.0531，参考臂漂移 1.003；逐例相对增益：K 长的小 shape +21.8%/+12.0%/+11.5%/+8.2%，M∈(64,128] 的用例 −3.6%（来源平台：310P；证据等级：tool_observed）。
- 晋升前的 50 例精度门：50/50 PASS、确定性 50/50 bit-exact（来源平台：310P；证据等级：tool_observed）。

## 失效边界

- M∈(64,128] 且 N 较大时，MT 由 128 降到 64 使 m-tile 数翻倍，tile 轮数上升可能抵消分块收益（本 trace 中一例 −3.6%）；未验证按 M 细化的开关是否值得。
- kc 的硬上限由 L0B/L0A 决定：NT=64、nseg=3 时 kc ≤ 170；再往上会溢出，不能仅凭"分块更少"继续加。
- 若 M 很小（≤32）且已用 MT=32，则 kc 放大不受 MT 变化影响，仍可能受益；未在本 trace 单独验证。
- 只在 dav-m200 上实测；其他代际的 L0A/L0B 容量与 fire 固定成本不同，**推断可迁移但未验证**。
- 未验证，推断可迁移：其他 310P 上手工高阶 Matmul、以及同样"K 远大于 M/N"的分支式 GEMM；950/A2 的分块成本模型不同，不可直接套用。
- 未决项：把 KCHW 开关从"只看 K"细化为"K 与 M 配对"的收益估计仅 ~0.4%，未实测。

## 坏实践

- 只把 fire-M 带宽从 M≤64 放宽到 M≤128（opt31）：tile 铺满率从 4 tile 提到 8 tile，但每核 fire 次数不变，实测整体 +1.0%、只对实际触达的 3 例约 +1.2%，落在同二进制 ±12% 的例级散差内，不能算收益。不要用"铺满 8 核"推断加速。
- 只改 kc 不改 MT：L0A 超容量（本例 122880 B > 65536 B）。
- 只改 GEMM 调用而不改 `_kph` 的 K padding 与权重打包，导致读越界或尺寸不匹配。
- 对所有 GEMM 一刀切加宽 k-chunk，把小 K 路径也拖亏。
- 在未做同窗口配对的情况下把单臂小增益当结论：同一二进制重复测量时个别用例可散差 −12%，单臂数据不足以判定 5% 以下的改动。

## 误诊

- 最初把 h/w 慢归因为"分支计算更重/FLOPs 更大"。实际同 FLOPs；真正的乘数是 per-chunk 固定开销（`Iterate + GetTensorC + Add + 屏障`）随 `nKC` 线性增长。
- 把 `baseK` 与 L1 分块绑定误认为可一并放宽：单独解耦 `baseK=256` 实测 geomean 0.982，没有收益。
- 误诊（agent_reported）：一度认为 h/w 的慢是"结构上限"，因为 c 分支证明同一 kernel 能跑到更高算力；真正原因是分块数。
- 误诊（agent_reported）：先试过 MT=64/KC=160/128 的旧组合被否，把"加宽 kc"整体当成不可行；后来区分出"只对长 K 加宽"才成立。
