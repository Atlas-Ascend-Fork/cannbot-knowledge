---
type: "Runbook"
title: "310b 环形 K 尾边界：chunksM 丢尾与 K%16≠0 尾块"
description: "310b 环形路线两类 K 尾错误：chunksM=K/KC 整除丢最后一段 k（确定性 mr≈0.0025，改 ceil）；K%16≠0 尾块需 kw=Ceil16(klen)、ZeroHalo 环槽补零与 A 右补零（K=2056/6888 PASS）。"
tags: [task.debugging, task.implementation, topic.precision, topic.tiling, topic.alignment, topic.programming_model.execution_unit.cube]
status: stable
sources: []
created_at: '2026-12-22T04:06:26Z'
updated_at: '2026-12-22T12:45:04Z'
platforms: ["310b"]
---

# 310b 环形 K 尾边界：chunksM 丢尾与 K%16≠0 尾块

## 现象

在 Ascend310B1（dav-m300）的「按 K 分段拆 fp32 高低位平面进环形工作区 + 硬件 Nd2Nz 读回」的环形 cube 路线上，最小复现 `off:88,2176,128,11`（二维 K=2176、N=128、G=11）在多个构建上**确定性全错**，且不同构建上的误差签名逐位相同：

```
off:88,2176,128,11: FAIL mr=0.002486 bad=11236/11264 max_abs_err=1.919e+02
```

同一个 .so 上 K 能被 256 整除的形状全对（`off:88,512,128,11: PASS mr=1.000000`、`off:88,1024,128,11` 等），而 K 不整除 256 的 K=2176 全错（`off:88,2176,128,2: FAIL mr=0.003018`）。注意当时 `gmm_v5` 绑定带 `K>=2048` guard：K<2048（如 K=512/1920）的调用实际落到 v4 运行，其 PASS 不能作为环内对照（详见 [双探针二分卡](../runtime/wrong_result_wholeb_serial_probe_bisection.md)）。两遍运行的误差签名也逐位相同（不是竞态）。

### 补充案例：环形 K%16≠0：kw=ceil16 尾块与 ZeroHalo 补零

在 2_GroupedMatmul 的环形路线跑通 K%16==0 的形状后，契约里还有大量 K 尾 8 的用例（如 K=2056 = 8×256+8、K=6888 = 26×256+232）。环形的 B 平面由 split 写进环槽，cube 用 Nd2Nz 读回；Nd2Nz 要求行距 32 B 对齐（k 方向是每个 16-half 为单位）且不补零，而 `klen = K - k0` 不是 16 的倍数时，旧的按 `k1n = klen/16` / `kw=k1n*16` 会丢尾部 8 列或读到脏数据。需要同时解决三种边界：

1. B 尾块的 k 行数 `klen` 不是 16 的倍数：Nd2Nz 的 `dValue`（k 列数）与 L1 布局都按 16 的块，必须补到 `kw = Ceil16(klen)` 且在补出的 halo 行写零；
2. A 的尾块（staged 路径）按 klen 读要右补零到 kw；
3. 各处的 `k1n`、`kw`、stride 必须统一用 `ceil` 后的量，而不是 floor。

## 适用场景

- 工程形态：torch raw-launch cube kernel（`dav-m300`，单核），按 `(group, kc)` 把 B 的 fp32 slab 拆进环形工作区、cube 以 `TileKc` 消费；`KC = 256`。
- API 路径：AscendC `DataCopyPad`/`Nd2Nz`/`Mmad`/`Fixpipe`；循环次数 `chunksM` 与 `klen = BMMin(KC, K - k0)` 的尾块推导。
- 验证过的平台与 CANN 版本：Ascend310B1 / dav-m300 + CANN 8.5.1。
- 适用粒度：`operator_family`（所有入口守卫只约束 K 对齐到 16、而 k-chunk 循环用 `K / KC` 整除的 tiling）。
- 路线优先级：`recommended_fastpath`。
- 不适用/未验证场景：`K` 不是 16 倍数的形状不进入该路线（入口 guard 挡住）；`KC`/tile 尺寸不同的其它路线未逐一验证。

### 补充案例：环形 K%16≠0：kw=ceil16 尾块与 ZeroHalo 补零

- 工程形态：kernel 直调 raw launch，单 AI 核；按 K 分 chunk 的环形 GEMM，且 K 不是 16 的倍数。
- API 路径：`SplitF32Tok::Run`（写环槽）、`DataCopyPad`（A 尾块右补零 `DataCopyPadExtParams{...}`）、`Duplicate`+`DataCopyPad`（ZeroHalo 写零行）、`Nd2NzParams`、`MmadParams`（k 维度用 `k1n*C0`）。
- 验证过的平台与 CANN 版本：`310b`（Ascend310B1 / dav-m300 / DAV_3002）+ CANN 8.5.1。
- 适用粒度：`same_operator`（2_GroupedMatmul 环形路线；同构的环形/分块 GEMM 可参考）。
- 路线优先级：`recommended_fastpath`（K%16≠0 走同一套尾块路径，不另起 kernel）。
- 明确不适用 / 未验证场景：K%16≠0 且同时 N%16≠0 的宽 N 组合（tile 模式见 [宽 N 守卫卡](../runtime/dav_m300_nd2nz_params_alignment_throughput.md)）；K<16；多核；其他 dtype。

## 根因

环形引擎 `GmmRing::Run` 里：

```cpp
chunksM = sa.K / KC;   // K % 16 == 0 -> every klen a multiple of 16, no rem path
```

入口 guard 只要求 `K % 16 == 0`，不保证 `K % KC == 0`（KC=256）。K=2176 = 8×256 + 128：

- `chunksM = 2176 / 256 = 8`，循环只跑 `kc = 0..7`，覆盖 k ∈ [0, 2048)；
- 最后 128 列 k ∈ [2048, 2176) 从未被任何 `kc` 处理，B 的那 128 列贡献整段丢失，C 只等于 `A[:, :2048] · B[:2048, :]`。
- `TileKc` 本身支持尾段：`klen = BMMin(KC, K - k0)`、`k1n = klen / C0`（守卫 `K%16==0` 下尾块 klen 为 16 倍数，floor 与 ceil 等价）、`kw = k1n * C0`，只是循环到不了 `kc = 8`。

于是误差是确定的、跨构建逐位相同（与竞态相反），且只在 `K % KC != 0` 时出现。修复只需把循环次数改为向上取整：`chunksM = (sa.K + KC - 1) / KC`，尾块按 `klen = K - kc*KC` 自然走通。

### 补充案例：环形 K%16≠0：kw=ceil16 尾块与 ZeroHalo 补零

- Nd2Nz 的 L1 布局按 16 列块组织，`Mmad` 的 k 维度也按 `k1n*C0` 传入；若直接以 `klen`（非 16 倍数）去算 `k1n = klen/16`，会截掉尾部 `klen%16` 列，导致这部分 k 的乘积缺失；若把 `klen` 向上取整而不清零补出的行，Nd2Nz 会把环槽里 halo 行的旧数据/垃圾当成 0 之外的数参与乘加，造成确定性偏大误差。
- 另一侧 A 的 staged 路径 `DataCopyPad` 从 A 平面读 `klen` 个 half，若右不补零，UB 中的 halo 区残留上一步数据，同样会污染乘加。
- 算式：klen=232（6888=26×256+232 的尾块），floor 得 k1n=14、kw=224，少 232−224=8 列；ceil 得 k1n=15、kw=240，补出的 halo = 240−232 = 8 行必须在环槽两平面里写 0（每行 N 个 half，共 8×N 个 half/平面）。A 侧右补 `kpad = kw−klen = 8` 个 half。

## 判别方法

1. **确定性 vs 竞态**：同一输入两遍签名逐位相同（`mr=0.002486, max_abs_err=1.919e+02` 跨四个构建不变）⇒ 确定性逻辑错，不是令牌竞态；先查整除/索引/循环边界。
2. **K 扫描**：固定 N/G，用绕过绑定 guard 的环内探针（`gmm_v5_p1`/`gmm_v5_p2`，见 [双探针二分卡](../runtime/wrong_result_wholeb_serial_probe_bisection.md)）扫 K：K=256/512（1–2 chunk）PASS、K=1792/2176 出错 ⇒ 指向尾块未处理（普通 `gmm_v5` 绑定在 K<2048 时回退 v4，K<2048 的 PASS 不能当环内对照）。
3. **隔离数据流**：用全串行全屏障版本（无令牌）跑同一最小复现，若通过则令牌记账无错；根因在 TileKc/循环本体（同 probe 双开关二分法见 [双探针二分卡](../runtime/wrong_result_wholeb_serial_probe_bisection.md)）。

## 解决配方

循环次数改为向上取整：`chunksM = (sa.K + KC - 1) / KC`，并靠既有的 `BMM::BMMin(KC, sa.K - k0)` 逻辑处理尾块（无需新增路径）；现有实现是 `k1n = klen / C0; kw = k1n * C0`（守卫 `K%16==0` 下尾块 klen 必为 16 倍数，floor 与 ceil 等价），只要循环能走到尾块即可。K%16≠0 的 `kw=Ceil16(klen)`/ZeroHalo 补零是后续另一项改动，见本卡〈解决配方〉补充案例「环形 K%16≠0：kw=ceil16 尾块与 ZeroHalo 补零」。

### 补充案例：环形 K%16≠0：kw=ceil16 尾块与 ZeroHalo 补零

1. 所有 k 维统一 `ceil`：`k1n = (klen + C0 - 1) / C0; kw = k1n * C0; kpad = kw - klen;`。
2. **B 尾块**（完整代码的 `PackSlab`）：split 仍只拆 `klen*N` 个 fp32 写前 klen 行；若 `kw > klen`（`tailPad`），调用 `ZeroHalo` 在环槽 hi/lo 两平面的 `[klen, kw)` 行写零。`ZeroHalo` 用 32 KB UB 零（`Duplicate(zf, 0.0f, 8192)`）按最多 16384 half 一块写，前后 `PipeBarrier<PIPE_ALL>()`；`PackSlab` 在 `ZeroHalo` 之后再 `SetFlag<MTE3_MTE2>(evPkM[slot])`（`ZeroHalo` 的 `PIPE_ALL` 已排空 MTE3）。
3. **A 尾块**（`TileKcFast` staged 分支与 `WideKc`）：`DataCopyPad(ubAtM, aGm[aBaseM + k0], DataCopyExtParams{ma, klen*sizeof(half), (K-klen)*sizeof(half), 0, 0}, DataCopyPadExtParams<half>{kpad > 0, 0, (uint8_t)kpad, (half)0})`，把每行补零到 kw。
4. `wa`/`kw` 进入 Nd2Nz（`dValue=kw` 或 `kw` 行）、staged 条带（条数由 `kw/16`）、Mmad（`k=k1n*C0`）。
5. 用 K 尾 dev 网格 + 39 例网格两遍回归。

## 设计决策

- 用 ceil 而不是在入口 guard 里加 `K % KC == 0`：guard 加严会把大量长 K 形状打回旧路线（丢失整条环形路线的收益）；`TileKc` 的尾段支持已经存在，ceil 是零成本正确性修复。
- 保留 `klen = min(KC, K - k0)` 语义：尾块不足 KC 时由 Nd2Nz/补零处理；后面扩展 `K%16!=0` 时再用 `ZeroHalo` 补零行。

### 补充案例：环形 K%16≠0：kw=ceil16 尾块与 ZeroHalo 补零

- **为什么在环槽内补零（ZeroHalo）而不是让 cube 读到一个更短的 kw**：Nd2Nz 与 L1 布局都是 16 块粒度；把 kw 向下截断会丢列，向上取整必须给 halo 行干净的零。环槽内补零只发生每组的最后一个 chunk（`tailPad` 只一次），成本可控；若每 chunk 都补会浪费。
- **为什么 A 用 DataCopyPad 右补零而不是也写零 halo 平面**：A 走 staged 时本来经 UB，DataCopyPad 的 `rightPadding` 一次完成读+补零；走 Nd2Nz 的 A 要求 K%16==0，K%16≠0 时本来就回退 staged。
- **为什么 `ZeroHalo` 用阻塞 `PIPE_ALL`**：每 launch 每组最多一次，且要在其后重设 `evPk`；为其引入令牌只会增加复杂度。
- **被放弃的**：按 floor 的 kw 计算（错）；把整个 B 平面零填充到 K 的 16 倍数再进环（额外读写全量）。

## 系统信息

- 平台：Ascend310B1 / dav-m300，CANN 8.5.1，1 AI 核；UB 253,952 B，L0C 128 KB。
- 相关文件：`kernel/gmm_kernel_v5.h`（`GmmRing::Run` 的 `chunksM`、`TileKc` 的 `klen/k1n/kw`）、`kernel/gmm_entries.cpp`（`gmm_v5_f32` 入口 guard）、`torch_binding.cpp`。
- 复现/验证工具：`dev_check one off:88,2176,128,11`、`probe_s6e.py`（`PROBE_OP=gmm_v5_p2` serial 版）、`run_grid_s6e.sh`/网格批（39 例）。

### 补充案例：环形 K%16≠0：kw=ceil16 尾块与 ZeroHalo 补零

- 平台：板 90，Ascend310B1 / dav-m300 / DAV_3002，CANN 8.5.1，单 AI 核。
- 文件：`2_GroupedMatmul/kernel/gmm_kernel_v5.h`（`GmmRingV2::PackSlab`、`ZeroHalo`、`TileKcFast`、`WideKc`、`TileKc` 的 k1n/kw 计算）；驱动 `probe_s6e.py`、`run_grid_s6g.sh`。
- 关键形状：`off:88,2056,128,11`（尾 8）、`off:44,6888,128,11`（尾 232）、`offu:88,2056,128,5,3`、`off:88,2056,64,11`。

## 完整代码

修复前（verbatim，`GmmRing::Run`）：

```cpp
        chunksM = sa.K / KC;   // K % 16 == 0 -> every klen a multiple of 16, no rem path
```

修复后（verbatim）：

```cpp
        chunksM = (sa.K + KC - 1) / KC;
```

### 补充案例：环形 K%16≠0：kw=ceil16 尾块与 ZeroHalo 补零

修复前的 `PackSlab`（verbatim，无尾块概念，直接按 KC 铺满且不补零）：

```cpp
    // Pack the B slab [k0, k0+klen) x N of the current group into ring slot `slot` (fire-and-forget).
    __aicore__ inline int64_t PackSlab(int32_t kc, int32_t slot)
    {
        const int32_t k0 = kc * KC;
        const int32_t klen = BMM::BMMin(KC, sa.K - k0);
        const int64_t so = static_cast<int64_t>(slot) * slotElemsM;
        const bool waitFree = slotUsed[slot];
        split_.Run(sa.bPtr + (bGmBaseM + static_cast<int64_t>(k0) * sa.N) * 4,
                   sa.ringPtr + so * 2,
                   sa.ringPtr + (so + static_cast<int64_t>(KC) * sa.N) * 2,
                   static_cast<int64_t>(klen) * sa.N,
                   waitFree, evSlotFM[slot], true, evPkM[slot]);
        if (waitFree) {
            pendingSlotF[slot] = false;
        }
        slotUsed[slot] = true;
        return so;
    }
```

修复后的 `PackSlab` 与 `ZeroHalo`（verbatim，`gmm_kernel_v5.h`）：

```cpp
    // Pack the B slab [k0, k0+klen) x N of the current group into ring slot `slot` (fire-and-forget).
    // K % 16 != 0: the last chunk is zero-padded inside the slot to kw = ceil16(klen) rows (the halo rows
    // [klen, kw) of both planes are zeroed after the split, once per group, with a blocking helper).
    __aicore__ inline int64_t PackSlab(int32_t kc, int32_t slot)
    {
        const int32_t k0 = kc * KC;
        const int32_t klen = BMM::BMMin(KC, sa.K - k0);
        const int64_t so = static_cast<int64_t>(slot) * slotElemsM;
        const bool waitFree = slotUsed[slot];
        const int32_t kw = BMM::BMMCeil16(klen);
        const bool tailPad = kw > klen;
        split_.Run(sa.bPtr + (bGmBaseM + static_cast<int64_t>(k0) * sa.N) * 4,
                   sa.ringPtr + so * 2,
                   sa.ringPtr + (so + static_cast<int64_t>(KC) * sa.N) * 2,
                   static_cast<int64_t>(klen) * sa.N,
                   waitFree, evSlotFM[slot], !tailPad, evPkM[slot]);
        if (waitFree) {
            pendingSlotF[slot] = false;
        }
        slotUsed[slot] = true;
        if (tailPad) {
            ZeroHalo(sa.ringPtr, so, klen, kw);
            SetFlag<HardEvent::MTE3_MTE2>(evPkM[slot]);   // MTE3 pipe is drained by ZeroHalo's PIPE_ALL
        }
        return so;
    }

    // Zero the halo rows [klen, kw) at the end of a tail slab's hi and lo planes in the ring slot.
    // K % 16 != 0 only (once per group); blocking on purpose — its PIPE_ALL also orders the following
    // evPk Set. The scratch is ubT_ (the splitter's shared V-only temp, 32 KB), reused while drained.
    __aicore__ inline void ZeroHalo(GM_ADDR ringBase, int64_t so, int32_t klen, int32_t kw)
    {
        const int32_t halo = (kw - klen) * sa.N;   // halves in each plane
        if (halo <= 0) {
            return;
        }
        PipeBarrier<PIPE_ALL>();
        LocalTensor<float> zf = ubT_.Get<float>();
        Duplicate(zf, 0.0f, 8192);                 // 32 KB of zero bytes = 16384 half zeros
        PipeBarrier<PIPE_ALL>();
        LocalTensor<half> zh = ubT_.Get<half>();
        GlobalTensor<half> hiGm, loGm;
        hiGm.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(ringBase + so * 2));
        loGm.SetGlobalBuffer(reinterpret_cast<__gm__ half*>(ringBase + (so + static_cast<int64_t>(KC) * sa.N) * 2));
        const int64_t off = static_cast<int64_t>(klen) * sa.N;
        int32_t done = 0;
        while (done < halo) {
            const int32_t cnt = BMM::BMMin(16384, halo - done);
            DataCopyPad(hiGm[off + done], zh, DataCopyExtParams{1, static_cast<uint32_t>(cnt * 2), 0, 0, 0});
            DataCopyPad(loGm[off + done], zh, DataCopyExtParams{1, static_cast<uint32_t>(cnt * 2), 0, 0, 0});
            done += cnt;
        }
        PipeBarrier<PIPE_ALL>();
    }
```

A 尾块的右补零（verbatim，`WideKc` 的 staged A 分支）：

```cpp
            DataCopyPad(ubAtM, aGm[aBaseM + k0],
                        DataCopyExtParams{static_cast<uint16_t>(ma),
                                          static_cast<uint32_t>(klen * sizeof(half)),
                                          static_cast<uint32_t>((static_cast<int64_t>(sa.K) - klen) * sizeof(half)),
                                          0, 0},
                        DataCopyPadExtParams<half>{kpad > 0, 0, static_cast<uint8_t>(kpad),
                                                   static_cast<half>(0)});
```

## 性能影响

纯正确性修复；尾块补齐后环形路线可覆盖 `K % 256 != 0` 的长 K 形状。整个环形路线换用新引擎（含本修复）后，长 K 代表形状相对旧环形路线墙钟约 0.53x、相对 v4 路线约 0.40x（参照：gmm_v5 旧环形 / gmm_v4；来源平台：310b）。

### 补充案例：环形 K%16≠0：kw=ceil16 尾块与 ZeroHalo 补零

- 每个组只有最后一个 chunk 触发一次 `ZeroHalo`（两组 `PIPE_ALL` + 至多 16384 half 的分块写）；满块路径与 K%16==0 相同，无每 chunk 额外开销。
- 解锁的 K 尾形状：`off:88,2056,128,11`、`off:44,6888,128,11`、`offu:88,2056,128,5,3` 等均进入同一环形路线；这些形状原先不在环形覆盖范围内。

## 预防

- 循环次数用「ceil + 尾块 `min`」公式；只要数据布局允许非整除 k-chunk，就不要写 `K / KC`。
- 入口 guard 的约束（K%16）与内部循环步长（KC）不是同一粒度时，必须显式处理两者之间的尾段。
- 在新路线首次拿数前，先用 `K` 尾（如 K=2176）与整除 K 成对用例验证。

## 验证信号

以下读数来自 310B 开发板（dav-m300，CANN 8.5.1，1 AI 核）上 `probe_s6e.py` / `dev_check` 的实测输出。

- 修复前：`off:88,2176,128,11: FAIL mr=0.002486 bad=11236/11264 max_abs_err=1.919e+02`，两遍输出逐位相同；跨四个构建同签名；`off:88,2176,128,2: FAIL mr=0.003018`（来源平台：310b；证据等级：tool_observed）。K<2048 的 `off:88,512`/`off:88,1920` PASS 来自 v4 回退（`gmm_v5` 绑定 guard），不作为环内证据。
- 修复后（serial 无令牌版 `gmm_v5_p2`）：`off:88,2176,128,11: PASS mr=0.999822 bad=2/11264 max_abs_err=7.719e-04`，两遍（各一进程）逐位相同（来源平台：310b；证据等级：tool_observed）。
- serial 版网格 39/39 全绿（`mr ≥ 0.9996`，批内两遍逐行逐位相同）：批A 17/17、批B 17/17、批C 5/5（来源平台：310b；证据等级：tool_observed）。
- 生产全令牌配置 39/39 网格 PASS、两遍逐位相同；随后 `GMM_ROUTE=v5` 正式抽样 20 例的环形族 8 例全部提速（相对 v4 路线约 1.03–1.65x，来源平台：310b；证据等级：tool_observed）。

### 补充案例：环形 K%16≠0：kw=ceil16 尾块与 ZeroHalo 补零

以下信号来自 310B 环形引擎的 dev 网格与生产采样。

- `off:88,2056,128,11` PASS mr=1.000000；`off:44,6888,128,11` PASS mr=0.999645 bad=2/5632；`offu:88,2056,128,5,3` PASS mr=0.999865；`off:88,512,640,11` PASS mr=0.999982；`offu:88,2304,640,5,11` PASS mr=0.999953；同次 8 个 dev spec `PROBE_ALL_PASS`。（来源平台：310b；证据等级：tool_observed）
- 扩展网格（含 K 尾 2056/6888/952/728、宽 N、多 tile）两遍 27 行 PASS、逐位一致。（来源平台：310b；证据等级：tool_observed）
- 生产入口 `gmm_v5` 的 ct25（K=6888）/ct26（K=7288）/ct10/ct13 全 PASS（mr 0.999645/1.000000/1.000000/0.999911）。（来源平台：310b；证据等级：tool_observed）

## 失效边界

- 本修复（主案例）只解决「循环次数整除丢 k 尾」；`K % 16 != 0` 的尾块补零 halo 已作为同一卡片的补充案例合入（见下文〈解决配方〉/〈失效边界〉「环形 K%16≠0：kw=ceil16 尾块与 ZeroHalo 补零」），两者边界不同：主案例覆盖 `K%16==0` 时 `chunksM = K/KC` 整除丢尾，补充案例覆盖 `K%16!=0` 的 `kw=ceil16`/ZeroHalo 路径。
- 只在 KC=256 的环形引擎验证；其它 KC 值同理适用但未逐一上板。
- 未决项：无。

### 补充案例：环形 K%16≠0：kw=ceil16 尾块与 ZeroHalo 补零

- 只覆盖 K%16≠0 但 N%16==0 的窄 N 路径；K%16≠0 + N%16≠0 的宽 N tile 需要另一套 `TilePackTok`（见 [wide N 守卫卡](../runtime/dav_m300_nd2nz_params_alignment_throughput.md)）。
- A 的 Nd2Nz 要求 K%16==0，因此 K%16≠0 时 A 必须走 staged（本配方已覆盖）；若 A 走另一条不支持右补零的路径会错。
- `ZeroHalo` 假定每组最多一次尾块；多 chunk 的尾块只出现在最后一个 chunk（由 `tailPad` 判定）。
- 未验证场景：K<16、K 尾块 > 15 行的宽 N 组合（除宽 N tile 模式外）、多核。
- 未决项：K%16≠0 与 K%8==0 的宽 N 尾块组合（`N%8==0` 守门）之外，任意 N 的处理（`rightPadding` 上限 ≤8，见 [rightPadding 上限卡](../runtime/dav_m300_nd2nz_params_alignment_throughput.md)）未验证。
- 相关卡：K 整除丢尾列（`chunksM = K/KC`）见本卡主文；小形状 K≤64 的 K3 单 mad 见 [tiny 快路径卡](../performance/tiny_shape_gmm_tiny_np_ab_stream_k3_mad.md)。

## 坏实践

- 入口 guard 只保证 `K % 16 == 0`，循环却按 `K / KC` 整除切分，靠注释“every klen a multiple of 16”忽略尾 chunk。
- 面对“跨构建逐位相同的全错”先按竞态排查多轮令牌/同步；确定性同签名应优先查整除、索引、循环边界。

### 补充案例：环形 K%16≠0：kw=ceil16 尾块与 ZeroHalo 补零

- 用 `klen/16` 向下取整算 kw：丢掉尾部列。
- 向上取整但不给 halo 行写零：环槽第一次用可能巧合零、第二次残留脏数据，误差随调用变化。
- 每 chunk 都调用 `ZeroHalo`（含两个 `PIPE_ALL`）：无谓串行化整条流水。

## 误诊

- 前一轮把该签名的原因怀疑为「evPk 首次 Set 语义 / 同槽复用序列 / TileKc 全排空指令流」等同步问题，做了 5 轮令牌改造仍未消除；读码发现 `chunksM` 整除后，全串行版最小复现一次通过，确定同步不是根因（`agent_reported` 的同步假说被证伪）。

### 补充案例：环形 K%16≠0：kw=ceil16 尾块与 ZeroHalo 补零

- 初版把尾块错误归因于「Nd2Nz 不支持非对齐 K」并打算把 K%16≠0 整体排除出环形路线；实际 Nd2Nz 只需要行距 32 B 对齐，而环槽内的打包平面行距已经是 N/NB（与 K 无关），问题只在 kw 的 ceil 与 halo 补零。
