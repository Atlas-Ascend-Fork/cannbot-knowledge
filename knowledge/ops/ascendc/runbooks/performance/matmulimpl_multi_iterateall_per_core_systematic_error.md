---
type: "Runbook"
title: "同一 MatmulImpl 每核多次 IterateAll 致系统性错"
description: "单次 launch 内让每个核连续多次 IterateAll（多 M-tile）并把 tiling 加宽到 128，9 个 case 出现系统性错误；逐次 PIPE_ALL 不能修复。"
tags: [task.debugging, task.optimization, topic.implementation.api_layer.high_level_api, topic.programming_model.execution_unit.cube]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-07T10:00:00Z'
platforms: ["310p"]
---

# 同一 MatmulImpl 每核多次 IterateAll 致系统性错

## 现象

在 55_OutlookAttention 的 310P（dav-m200，CANN 9.0.0）上，入口基线的 12-case 路线明显低于目标（只有 11/12 valid），其中大量时间花在每个 128 行切片一次 kernel launch（bd=1）的 linear 上。第一轮优化（iter1+2）把 linear 改成“一次 launch、bd=min(8, M-tiles)、每核在 launch 内循环处理多个 M-tile”，并把 tiling 从 64×64 加宽到 bm/bn=128、mt=256（期望减少 ND2NZ 操作数搬运）。代码形状：

```cpp
// host（iter1+2，未采用）
auto proj_mt = [&](int64_t rows) { return rows >= 4096 ? 256 : 128; };
auto launch_linear = [&](const at::Tensor &src, const at::Tensor &wt, const at::Tensor &bias,
                         at::Tensor &dst, int64_t M, int64_t N, int64_t K) {
    const int64_t mt = proj_mt(M);
    const int64_t tilesM = (M + mt - 1) / mt;
    uint32_t bd = static_cast<uint32_t>(std::min<int64_t>(cores, std::max<int64_t>(1, tilesM)));
    const auto &til = get_tiling(x, mt, N, K, 1, true, 128, 128);
    ...
    int64_t Mv = M, Nv = N, Kv = K, mtv = mt;
    EXEC_KERNEL_CMD(ol_linear, bd, src.data_ptr(), wP, bP, dst.data_ptr(), tP, Mv, Nv, Kv, mtv, hb);
};
```

kernel 侧沿用 `for (task = GetBlockIdx(); task < tilesM; task += GetBlockNum())` 的 per-core 循环，每次 `IterateAll` 后有一个 `PipeBarrier<PIPE_ALL>()`（原以为足以让 fixpipe 落盘）。

4-case quick 之外的 13-case 全量精度直接 RED：

```
case 11 FAIL matched=0.9804 maxabs=1.006e-01 MERE=3.734e-03 viol=4
case 12 FAIL matched=0.9687 maxabs=1.473e-01 MERE=2.510e-03 viol=2826
case 20 FAIL matched=0.2028 maxabs=1.812e+00 MERE=3.102e-01 viol=983577
case 23 FAIL matched=0.5467 maxabs=9.453e-01 MERE=2.877e-01 viol=556718
case 33 FAIL matched=0.2561 maxabs=7.188e-01 MERE=3.121e-01 viol=681323
case 38 FAIL matched=0.9279 maxabs=1.121e+00 MERE=1.922e-02 viol=763302
case 40 FAIL matched=0.9522 maxabs=2.500e-01 MERE=1.301e-02 viol=13230
case 42 FAIL matched=0.8467 maxabs=3.243e+00 MERE=3.302e-02 viol=825984
SUMMARY 41/50 PASS
```

为分离“物化消除”与“linear 调度/tiling”，构建了只含 iter1（物化消除）的变体并在同样 13 个 case 上快检：

```
SUMMARY 11/13 PASS
```

11/13 中仅剩 fp32 边际两例（baseline 既有的 42/43），此前失败的 11/12/20/23/33/38/40 全部恢复。由此把回归定位到 linear 的单次 launch 多 tile / 加宽 tiling 组合。

## 适用场景

- 工程形态：kernel 直调 + MatmulImpl GM ND 操作数（C 在 GM），host 侧调度 M 方向。
- API 路径：`MatmulImpl::SetOrgShape/SetSingleShape/SetTensorA/SetTensorB/IterateAll` + 每核循环；`MatmulApiTiling::SetFixSplit`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`same_operator`（本 kernel 的 GM-ND C 路径；机制可迁移到同平台同 API，但需重测）。
- 路线优先级：`banned`（每核在单次 launch 内多次 IterateAll + 加宽 tiling 的组合）。
- 补充实例的路线优先级：host 切片单核、每 launch 一次 IterateAll 是 `safety_fallback`（正确但 launch-bound）；在竞态修复前，单 launch 多核 + 每核循环多个 M-tile 仍属 `banned`（见补充实例）。
- 明确不适用/未验证：每核只做一次 IterateAll 的 chunked 调度是安全的（见 [每核一次 IterateAll 的 host 分块多核 linear](chunked_multicore_linear_one_iterateall_per_core.md)）；其它平台未验证。

- 补充（batch3）：上一条补充实例的 `banned` 判定针对本算子的“加宽 tiling + per-tile 换 A 指针 + 复用同一 workspace”组合；[per_head_gemm 任务表卡](per_head_gemm_blockdim_single_core_task_table.md) 的“固定 64 tile + 全 shape orgShape + 子块任务表”组合在另一算子通过（case6 有 1–2 ulp）。因此不是对“每核多次 IterateAll”的一律禁用；选择条件见「补充实例二：与 per_head_gemm 任务表卡的并列条件」。

## 根因

实测归因：把“物化消除”与“linear 调度 + 加宽 tiling”分开后，只有后者导致 9 个 case 的系统性错误，且误差量级（matched 0.2–0.98、maxabs 0.1–3.2）远大于数值噪声。该组合里有两个同时变化的因素：

1. 同一 `MatmulImpl` 实例在一个 launch 内被同一个核连续多次 `IterateAll`（每次换 m0）；
2. tiling 从 64×64 加宽到 bm/bn=128、mt=256（ND2NZ 操作数搬运变化）。

两者未单独隔离；但后续的 chunked 变体（每核每次 launch 恰好一次 IterateAll、原 tiling）在同一批 case 上 11/13 通过，说明“每核多次 IterateAll”至少是危险因子之一，且 `PIPE_ALL` 不能保证 API 内部 C 通路在两次 IterateAll 之间完全排空。API 内部具体是哪一级握手 early-fire，未取得源码级证明。

补充实例进一步表明竞态是既有的：回退到 host 切片（每 launch 一次 IterateAll）的基线后仍偶发失败；且失败集 run-to-run 漂移、单跑通过，是跨 case 非确定性而非固定逻辑错。API 内部具体握手仍未定位。

## 尝试实现

```cpp
// op_kernel/outlook_attention.cpp（C2 的 per-core 循环，iter1+2 沿用）
const int64_t tilesM = (M_ + mt_ - 1) / mt_;
for (int64_t task = GetBlockIdx(); task < tilesM; task += GetBlockNum()) {
    const int64_t m0 = task * mt_;
    const int32_t mcur = static_cast<int32_t>(M_ - m0 < mt_ ? M_ - m0 : mt_);
    mm_.SetOrgShape(mcur, static_cast<int32_t>(N_), static_cast<int32_t>(K_));
    mm_.SetSingleShape(mcur, static_cast<int32_t>(N_), static_cast<int32_t>(K_));
    mm_.SetTensorA(xGM_[m0 * K_], false);
    mm_.SetTensorB(wGM_[0], true);
    mm_.IterateAll(yGM_[m0 * N_]);
    PipeBarrier<PIPE_ALL>();   // fixpipe of this tile must land before the next
}
mm_.End();
```

```cpp
// op_host/outlook_attention.cpp（iter1+2，未采用）
auto proj_mt = [&](int64_t rows) { return rows >= 4096 ? 256 : 128; };
auto launch_linear = [&](const at::Tensor &src, const at::Tensor &wt, const at::Tensor &bias,
                         at::Tensor &dst, int64_t M, int64_t N, int64_t K) {
    const int64_t mt = proj_mt(M);
    const int64_t tilesM = (M + mt - 1) / mt;
    uint32_t bd = static_cast<uint32_t>(std::min<int64_t>(cores, std::max<int64_t>(1, tilesM)));
    const auto &til = get_tiling(x, mt, N, K, 1, true, 128, 128);
    void *tP = til.data_ptr();
    void *wP = wt.data_ptr();
    void *bP = bias.data_ptr();
    int64_t hb = 1;
    int64_t Mv = M, Nv = N, Kv = K, mtv = mt;
    EXEC_KERNEL_CMD(ol_linear, bd, src.data_ptr(), wP, bP, dst.data_ptr(), tP, Mv, Nv, Kv, mtv, hb);
};
```

## 补充实例：host 切片单核 launch 地板与回退基线偶发失败（同一 OutlookAttention 轨迹）

同一算子的更早一轮尝试给出补充画像与边界：线性层先是 host 切片单核 launch 地板，改单 launch 多核后又暴露既有的 per-tile `IterateAll` 竞态。

### 画像

`msprof --quick --keep-prof` 的逐 kernel 聚合显示：单轮候选侧总耗时中 `ol_linear` 占约 64%，共 153 次 launch；`ol_bmm` 占约 18%（1 次 launch）；其余为 Cast、ZerosLike、softmax、gather、pool、fold 等。也就是说，三个 `nn.Linear` 被拆成了 153 次单核 kernel launch。

host 代码确认了原因：

```cpp
    auto launch_linear = [&](const at::Tensor &src, const at::Tensor &wt, const at::Tensor &bias,
                             at::Tensor &dst, int64_t M, int64_t N, int64_t K) {
        // exactly ONE IterateAll per launch (an inner per-tile loop reusing the
        // matmul workspace races); the M tiling is therefore done on the host.
        constexpr int64_t kSlice = 128;
        const auto &til = get_tiling(x, kSlice, N, K, 1, true);
        void *tP = til.data_ptr();
        void *wP = wt.data_ptr();
        void *bP = bias.data_ptr();
        uint32_t bd = 1;
        int64_t hb = 1;
        for (int64_t m0 = 0; m0 < M; m0 += kSlice) {
            const int64_t mcur = std::min<int64_t>(kSlice, M - m0);
            void *xP = static_cast<char *>(src.data_ptr()) + m0 * K * 2;
            void *yP = static_cast<char *>(dst.data_ptr()) + m0 * N * 4;
            int64_t Mv = mcur, Nv = N, Kv = K, mtv = mcur;
            EXEC_KERNEL_CMD(ol_linear, bd, xP, wP, bP, yP, tP, Mv, Nv, Kv, mtv, hb);
        }
    };
```

而 kernel 的 `OlLinear::Process` 本身已经有跨核 tile 循环：

```cpp
        const int64_t tilesM = (M_ + mt_ - 1) / mt_;
        for (int64_t task = GetBlockIdx(); task < tilesM; task += GetBlockNum()) {
            const int64_t m0 = task * mt_;
            const int32_t mcur = static_cast<int32_t>(M_ - m0 < mt_ ? M_ - m0 : mt_);
            mm_.SetOrgShape(mcur, static_cast<int32_t>(N_), static_cast<int32_t>(K_));
            mm_.SetSingleShape(mcur, static_cast<int32_t>(N_), static_cast<int32_t>(K_));
            mm_.SetTensorA(xGM_[m0 * K_], false);
            mm_.SetTensorB(wGM_[0], true);
            mm_.IterateAll(yGM_[m0 * N_]);
            PipeBarrier<PIPE_ALL>();   // fixpipe of this tile must land before the next
        }
        mm_.End();
```

host 之所以这么切，是因为之前作者观察到“kernel 内 per-tile 复用 matmul workspace 存在 sporadic、run-to-run-different rows 的竞态”。为了省掉 launch，尝试改成单 launch 多核，结果把竞态重新暴露出来。

### 尝试：单 launch 多核

```cpp
    auto launch_linear = [&](const at::Tensor &src, const at::Tensor &wt, const at::Tensor &bias,
                             at::Tensor &dst, int64_t M, int64_t N, int64_t K) {
        // One launch; the kernel walks the M tiles across all AIV cores (the
        // per-tile IterateAll loop carries a PIPE_ALL barrier, which is what the
        // old host-side one-tile-per-launch workaround predated).
        constexpr int64_t kSlice = 128;
        const auto &til = get_tiling(x, kSlice, N, K, 1, true);
        void *tP = til.data_ptr();
        void *wP = wt.data_ptr();
        void *bP = bias.data_ptr();
        void *xP = src.data_ptr();
        void *yP = dst.data_ptr();
        const int64_t tiles = (M + kSlice - 1) / kSlice;
        uint32_t bd = static_cast<uint32_t>(std::min<int64_t>(cores, std::max<int64_t>(1, tiles)));
        int64_t hb = 1;
        EXEC_KERNEL_CMD(ol_linear, bd, xP, wP, bP, yP, tP, M, N, K, kSlice, hb);
    };
```

### 客观失败

```text
全量精度运行 1：44/50 PASS，失败集 6 例（其中 5 例为 k=7 用例）
全量精度运行 2：47/50 PASS，失败集 3 例
全量精度运行 3：47/50 PASS，失败集 3 例（与前一次的成员不完全相同）
单例复跑：三个曾失败的用例各自 PASS twice
```

失败集随运行变化 + 单例通过 = 跨 case 非确定性；回退基线也复现同类偶发，确认竞态为既有。

### 回退

```bash
# host 恢复 host 切片 + bd=1；kernel 恢复原 gather（fp32）
# 回退后全量严格口径 47/50，失败为三个 fp32 MERE 边际用例
```

### 结论与边界

- 线性层性能缺口首先是 launch 地板（153 次单核 launch），但把 M 切片收回 kernel、改单 launch 多核会触发既有的 per-tile `IterateAll` 竞态，表现为跨 case 的非确定精度失败；在修掉竞态之前，任何“单 launch 多核”改造都不安全。
- 本卡不宣称“单 launch 多核一定不可行”；它只证明在当前 `MatmulImpl` 复用方式下不安全。竞态修复后（例如每 tile 重新 Init、或使用独立的 workspace/tiling）可能可行，但未验证。
- 不覆盖 `ol_bmm`（约占单轮 18%）的优化：BMM 的 per-task IterateAll 也是热点，未在本轮改。
- 不覆盖 op55 的 fp32 MERE 边际（三个边际用例，属精度口径问题）。
- 未决项（优先）：把 per-tile IterateAll 的竞态追到库内部（workspace/event/tiling 哪一部分被跨 tile 复用），并用最小 kernel 复现“run-to-run-different rows”；这是任何单 launch 多核改造的前置条件。

## 补充实例二：ol_linear per-tile workspace 复用与 vProj 首个非确定阶段（batch3 合并）

同一 OutlookAttention 轨迹的更深一轮定位（310P，CANN 9.0.0）：`ol_linear` 的 host 启动方式是按 128 行一个 tile、在 kernel 内用 grid-stride 循环多次 `IterateAll`：

```cpp
const int64_t tasks = (M + 127) / 128;
uint32_t bd = static_cast<uint32_t>(std::min<int64_t>(cores, std::max<int64_t>(1, tasks)));
...
int64_t Mv = M, Nv = N, Kv = K, mtv = 128, hb = 1;
EXEC_KERNEL_CMD(ol_linear, bd, xP, wP, bP, yP, tP, Mv, Nv, Kv, mtv, hb);
```

精度对拍在 case 42（fp32）上出现**非确定性**：

```text
case42 run2 vs run0: max=1.683e+01 mean=4.174e-03 nz=4096
vProj    run1-vs-run0 max=2.789e+00 nz=640
```

逐段 bisect（同一 case、同一输入，连续 3 次运行）：`pooled`、`logits`、`attn` 三次运行 0 差异；**`vProj` 是第一个出现非确定性的阶段**（`max 2.789, nz 640`）；`oPatch`、`folded` 的差异随后由 vProj 传播。尝试过的缓解：

- 在 `IterateAll` 之后加 `PipeBarrier<PIPE_ALL>`：仍有 `vProj nz 640`；
- 把 `vProj` 从 `at::empty` 改成 `at::zeros`：仍有 `nz 768`——排除“GEMM 没写满”的洞，确认是 race。

### 根因

`MatmulImpl` 内部有一块用于 ND2NZ / K 链的 workspace（由 `SetLocalWorkspace` 绑定）。当 kernel 在同一个实例上连续调用 `IterateAll`、且每次的 A 指针不同（不同 tile 的 `xGM_[m0*K]`）时，下一次 `IterateAll` 可能在上一轮的 workspace 转换/搬运还没完成时就复用了同一块 workspace，导致某些行读到旧数据/半成品。证据：`PipeBarrier<PIPE_ALL>` 不能解决（它不是 `MatmulImpl` 内部的 workspace 同步点）；`at::zeros` 不能解决（说明不是“没写到的洞”，而是写入了错误值）；把 M 切片放到 host、每次 launch 只做一次 `IterateAll` 后，`vProj run1-vs-run0 max=0.000e+00 nz=0`、`run2 vs run0` 也 0。

### 解决配方

before（kernel 内 per-tile 循环）：

```cpp
const int64_t tasks = (M + 127) / 128;
uint32_t bd = static_cast<uint32_t>(std::min<int64_t>(cores, std::max<int64_t>(1, tasks)));
...
int64_t Mv = M, Nv = N, Kv = K, mtv = 128, hb = 1;
EXEC_KERNEL_CMD(ol_linear, bd, xP, wP, bP, yP, tP, Mv, Nv, Kv, mtv, hb);
```

after（host 侧按 128 行切片，每次 launch 一次 IterateAll，verbatim）：

```cpp
// exactly ONE IterateAll per launch (an inner per-tile loop reusing the
// matmul workspace races); the M tiling is therefore done on the host.
constexpr int64_t kSlice = 128;
const auto &til = get_tiling(x, kSlice, N, K, 1, true);
void *tP = til.data_ptr();
void *wP = wt.data_ptr();
void *bP = bias.data_ptr();
uint32_t bd = 1;
int64_t hb = 1;
for (int64_t m0 = 0; m0 < M; m0 += kSlice) {
    const int64_t mcur = std::min<int64_t>(kSlice, M - m0);
    void *xP = static_cast<char *>(src.data_ptr()) + m0 * K * 2;
    void *yP = static_cast<char *>(dst.data_ptr()) + m0 * N * 4;
    int64_t Mv = mcur, Nv = N, Kv = K, mtv = mcur;
    EXEC_KERNEL_CMD(ol_linear, bd, xP, wP, bP, yP, tP, Mv, Nv, Kv, mtv, hb);
}
```

关键点：

1. tiling 按 `kSlice`（这里 128）生成，所有切片复用同一份 tiling；
2. 每次 launch 的 `Mv` 是切片实际行数 `mcur`，`mtv = mcur`——kernel 内只做一次 IterateAll；
3. A/C 指针按 `m0 * K * 2` / `m0 * N * 4` 字节偏移（A 是 half、C 是 fp32）；
4. 如果 M 不是 128 的倍数，最后一片的 `mcur` 较小；tiling 仍按 128 生成，运行时 `SetSingleShape(mcur,...)` 使用实际行数。

### 与 per_head_gemm 任务表卡的并列条件

[每核任务表分块卡](per_head_gemm_blockdim_single_core_task_table.md) 中的 BsaGemm 在单次 launch 内同样让每个核循环多次 `IterateAll`、复用同一个 MatmulImpl 实例与 workspace，但精度 50/50 通过（case6 dk/dv 有 1–2 ulp 差异）。两例的差异正是判断条件：

- **tiling 是否加宽**：ol_linear 失败组合把 tiling 从 64×64 加宽到 bm/bn=128、mt=256；BsaGemm 保持 `SetFixSplit(64,64,64)`，外层任务按 mt=nt=128 只做子块切分。
- **是否复用同一 workspace**：两者都复用同一 MatmulImpl/workspace，但 BsaGemm 每个子块用 `SetOrgShape(全 shape)` + `SetSingleShape(mr,nr,K)` 保持 K 归约与 row stride 语义，ol_linear 的 per-tile 循环每次换 A 指针。
- 因此不能给“每核多次 IterateAll 一律可用/一律禁用”的绝对结论：本卡把“加宽 tiling + per-tile 换 A 指针 + 复用 workspace”的组合判为 `banned`；per_head_gemm 的“固定 64 tile + 全 shape orgShape + 子块任务表”组合在本 trace 中可用（但 case6 仍有 1–2 ulp，需走精度门）。两个变量未被单变量隔离，选择前应在目标 kernel 上做同样的 A/B。

### 设计决策

- 选择 host 侧切片而不是“每 tile 重新 Init/End MatmulImpl”：后者会引入大量重复初始化开销，且 `End/Init` 的生命周期语义未验证。
- 选择每次 launch `bd=1`：切片本身已经按 128 行；本轨迹优先确定性。
- 保留一个 MatmulImpl 实例（不按 tile 新建对象）：模板类型固定，按 tile 新建对象会放大编译/运行开销。

## 预防

- 在 310P 上做多核 linear 时，默认让每个核在每次 launch 内只做一次 `IterateAll`；把多个 M-tile 分到多次 launch（chunked），不要赌 `PIPE_ALL` 能清干净 API 内部 C 通路。
- 任何 linear 调度/tiling 改动，先跑“此前失败过的 13-case 子集”而不是只看 4 个 sanity case；系统性错误在小样本里可能不出现。
- 把物化消除与调度变更分包构建，便于二分（本 trace 正是靠 iter1-only 变体定位）。
- 若 kernel 内每核循环多个 M-tile，必须先修 per-tile IterateAll 竞态；host 切片单核只作为正确性 fallback，不是性能解。
- 用全量 + 重复运行验证跨 case 稳定性，不要只看单跑多次；失败集漂移 + 单例通过是竞态指纹。

- 在 m200 上，`MatmulImpl` 的多次 `IterateAll` 不要共享同一个实例的 workspace；要么 host 切片、每次 launch 一次，要么每 tile 用独立实例（未验证）。
- 看到“某些行随机损坏、重跑不同、PipeBarrier 无效、zeros 无效”时，优先怀疑 matmul workspace 复用。
- 分段对拍时，先找“第一个出现非确定性的阶段”，不要从最终输出反推。
- 若坚持单 launch 多 tile，先对照 per_head_gemm 任务表卡检查 tiling 是否加宽、是否换 A 指针复用同一 workspace，并做单变量 A/B；不要从一例成功直接外推。

## 验证信号

### iter1+2 vs iter1-only（既有轨迹）

以下信号来自 55_OutlookAttention 在 310P/device 5 上的 iter1+2 与 iter1-only 消融：同一 13-case 子集，唯一差别是 linear 调度/tiling 组合。

- iter1+2 全量精度 `SUMMARY 41/50 PASS`，9 个 case 出现系统性错误（如 matched=0.2028、maxabs=1.812e+00、viol=983577）（来源平台：310p；证据等级：tool_observed）。
- iter1-only 变体在同一批 case 上 `SUMMARY 11/13 PASS`，此前失败的 11/12/20/23/33/38/40 全部 PASS（来源平台：310p；证据等级：tool_observed）。
- 两个变体的二进制分别为 `f21fd4a7…`（iter1+2）与 `f74ea39c…`（iter1-only），构建均成功（来源平台：310p；证据等级：artifact_verified）。

### 补充实例：host 切片 vs 单 launch 多核（本 trace 增补）

- kernel 画像：单轮 `ol_linear` 153 次 launch、占总耗时约 64%；`ol_bmm` 1 次 launch、占约 18%（来源平台：310p；证据等级：tool_observed）。
- 单 launch 多核后全量精度：44/50 → 47/50 → 47/50，失败集在三次运行间变化；失败用例单跑 PASS（来源平台：310p；证据等级：tool_observed）。
- 回退基线全量严格 47/50，失败为三个 fp32 MERE 边际用例；其中一个单例复跑在 matched 0.992–0.999 间波动（来源平台：310p；证据等级：tool_observed）。

### 补充实例二：ol_linear per-tile workspace 复用（batch3 合并）

- 修复前：`case42 run2 vs run0 max=1.683e+01 mean=4.174e-03 nz=4096`；`vProj run1-vs-run0 max=2.789e+00 nz=640`；加 `PipeBarrier<PIPE_ALL>` 后仍 `nz=640`；`vProj=at::zeros` 后仍 `nz=768`（来源平台：310p；证据等级：tool_observed）。
- 修复后（host 侧切片）：`run2 vs run0 max=0.000e+00 mean=0.000e+00 nz=0`，`vProj run1-vs-run0 max=0.000e+00 nz=0`（来源平台：310p；证据等级：tool_observed）。
- 切片并修正 `mt` 16 对齐后，case 25（bf16）与 case 44 通过，case 25 的 `run2 vs run0 max=0.0`（来源平台：310p；证据等级：tool_observed）。
- 全量 50 例最终 47/50；case 42 仍有间歇性 4096 元素差异（残余 race，见失效边界）（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在 Ascend310P3 + CANN 9.0.0、该 MatmulImpl GM-ND C 路径上实测；其它平台/版本可能允许每核多次 IterateAll。
- 加宽 tiling 与多次 IterateAll 的影响未单独隔离；本卡只把“组合”判为 banned。
- 未决项（优先）：用“每核多次 IterateAll + 原 tiling”和“每核一次 + 加宽 tiling”两组单独实验，确定是调度、tiling 还是两者共同导致系统性错误；并在 API 源码中定位两次 IterateAll 之间未被 `PIPE_ALL` 覆盖的握手。
- **补充实例边界**：本卡不宣称“单 launch 多核一定不可行”；它只证明在当前 `MatmulImpl` 复用方式下不安全。竞态修复后（例如每 tile 重新 Init、或使用独立的 workspace/tiling）可能可行，但未验证。
- 不覆盖 `ol_bmm`（约占单轮 18%）的优化；不覆盖 op55 的 fp32 MERE 边际（三个边际用例，属精度口径问题）。
- **补充实例未决项（优先）**：把 per-tile IterateAll 的竞态追到库内部（workspace/event/tiling 哪一部分被跨 tile 复用），并用最小 kernel 复现“run-to-run-different rows”；这是任何单 launch 多核改造的前置条件。

- **补充实例二边界**：本修复消除的是 `ol_linear` 的 per-tile workspace 竞争；case 42 在最终全量中仍有间歇性 4096 元素差异，来源未定位（可能是 output projection 或其他 kernel 的残余 race），因此不能宣称“op 55 完全确定”。
- host 侧切片要求 `kSlice` 与 tiling 的 M 一致；若 `mcur` 不是 16 的倍数，cube 的 M 粒度可能越界写（本轨迹曾因 `mt=285` 非 16 倍数导致 case 25 回归，改成 `kSlice=128` 后正常）。
- 未验证 GM-fed NN 路径在这个模式下是否也有 workspace 竞争（见 transb0 卡）；未决项（优先）：复现 case 42 的残余 4096 元素非确定性，定位是 output projection、`ol_bmm` 还是其他 kernel 的 workspace/同步问题。

## 坏实践

- 认为“每次 IterateAll 后加了 PIPE_ALL 就安全”；本 trace 证明该假设不成立。
- 只跑 4 个 sanity case 就认为多核调度可用；系统性错误可能只在特定 C/K 组合出现。
- 把物化消除、调度、tiling 三类改动打成一个包，出了问题无法归因。
- 把 host 端“一次 launch 只做一个 tile”当成性能优化（其实是用 launch 换正确性）；在 launch 数成为主耗时后仍不修根因。
- 只看单例精度就接受多核改造；跨 case 的竞态必须用全量/重复运行验证。
- 在设备被其它会话的 msprof 占用时做性能与精度判断，导致失败/成功归因混乱。

- 在 kernel 内对同一个 MatmulImpl 连续 `IterateAll`、每次换 A 指针；用 `PipeBarrier<PIPE_ALL>` 或 `at::zeros` 掩盖 workspace 竞争。
- 把“行级随机损坏”归因于输入数据/golden；或只凭 per_head_gemm 任务表的成功就认为“每核多次 IterateAll 一律可用”。

## 误诊

- 最初认为“kernel 内已经有 PIPE_ALL 屏障，per-tile 循环应该安全”，并把 host 切片视为历史遗留的保守写法；实际上竞态仍在，屏障不足以消除。
- 另：首次 44/50 的失败集（k=7 用例）后续发现还叠加了 data_ptr 权重缓存碰撞（同批单独成卡），修复缓存后消失；说明那一次失败不是单一根因。

- 误诊为“GEMM 没写满，at::empty 留下旧值”：改成 `at::zeros` 后仍有 768 个元素差异。
- 误诊为“tiling 的 M 不对”：tiling 是按 mt=128 生成的，per-tile 循环也用了 mcur；真正的问题是 workspace 复用。
- 误诊为“DataCopy 尾部落数据”：坏的是整行/多行，不是固定 128B 尾部。
