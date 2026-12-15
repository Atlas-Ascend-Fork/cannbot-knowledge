---
type: "Runbook"
title: natural-B 在 Dp=128 双 64 面装载错位，全量失败时必须回退
description: 用"K 保持自然 [S,Dp] 布局 + V 只做一次 transpose"替换两处 fractal 镜像 permute，探针 6/6 绿但全量 37/50，13 个失败全部落在 Dp=128（双 64 面）；应整体回退并永久缩小到 Dp=64 子集。
tags: [task.optimization, task.debugging, topic.data_movement.layout_transform, topic.tiling, topic.attention]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_load/DataCopy_GMToL1_ND2NZ.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_load/LoadData_2D.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-07T15:49:00Z'
platforms: ["310p"]
---

# natural-B 在 Dp=128 双 64 面装载错位，全量失败时必须回退

## 现象

310P 纯 kernel 双轴注意力做完 attention 行 max 向量化之后，剖析显示中例仍有约四分之一时间在 host staging，其中占前几位的是 `PadV*`、`Transpose*`、`AsStrided*` 一连串搬运——它们来自"把 K/V 预先排成 310P 立方侧需要的 fractal 镜像布局"（每个 `[Bp,heads,CBC,4,16,NDt,4,16]` 视图 + permute + `contiguous`）。

思路是让 K 直接消费已经 pad 好的自然 `[S,Dp]`，只用一条 `Nd2NzParams`（`ndK`）做装载；V 只做一次简单的 `v.transpose(2,3).contiguous()`，从而删掉两处八维 fractal 镜像 permute。

探针（case1/4/7/11/36/46，覆盖三 dtype、hd196、hd477、超长 W）首次运行就出现长键块失败：

```
..case 46 json_line=47 x=[2, 1186, 9, 1848] dim=1186 heads=16 hd=74 inner=1184 dtype=float32 err=6.6896e-03/5.1515e-05 gate=1.0000e-03 FAIL
==== 5/6 PASS; FAIL=1 ====
```

把启用条件收紧到 `Dp<=128 && CBC<=4`（把所有 `mode1` 长键块路径退回旧 Z 镜像）后重建并重跑同一批探针——6/6 全绿、误差与基线逐点一致：

```
.case  1 json_line=2 x=[2, 256, 7, 9] dim=256 heads=16 hd=16 inner=256 dtype=bfloat16 err=1.1779e-03/2.8625e-03 gate=5.7251e-03 PASS
case  4 json_line=5 x=[1, 64, 13, 13] dim=64 heads=4 hd=16 inner=64 dtype=float16 err=1.9306e-04/2.3901e-04 gate=1.0000e-03 PASS
case  7 json_line=8 x=[2, 640, 9, 19] dim=640 heads=10 hd=64 inner=640 dtype=float32 err=1.5890e-04/1.6976e-04 gate=1.0000e-03 PASS
.case 11 json_line=12 x=[3, 1568, 9, 11] dim=1568 heads=8 hd=196 inner=1568 dtype=float32 err=6.1385e-05/6.4066e-05 gate=1.0000e-03 PASS
case 36 json_line=37 x=[1, 4776, 11, 13] dim=4776 heads=10 hd=477 inner=4770 dtype=float16 err=3.4094e-04/6.3860e-04 gate=1.2772e-03 PASS
.case 46 json_line=47 x=[2, 1186, 9, 1848] dim=1186 heads=16 hd=74 inner=1184 dtype=float32 err=5.1409e-05/5.1515e-05 gate=1.0000e-03 PASS
==== 6/6 PASS; FAIL=0 ====
```

注意 case46 那一行：它的 `err` 回到了基线的 5.1409e-05，这不是"修好了"，而是**这条 case 被新条件排除、退回旧 Z 路径**。它是这批探针里唯一 `Dp=128` 的例——收紧条件把唯一能暴露 Dp=128 的探针也一起关掉了。

按流程跑全量 50 例：

```
{'total': 50, 'pass': 37, 'fail': 13, 'mixed_tolerance_pass': 31, 'mixed_tolerance_fail': 19}
```

13 例失败，误差 0.0335–0.1866（比精度门高两个数量级，属布局错）。列出失败例的几何：

```
10 json_line=11 x=[2, 1536, 17, 27]  dim=1536 heads=12 hd=128 inner=1536 dtype=bfloat16 err 0.0549068... gate 0.00155538...
12 json_line=13 x=[2, 1152, 9, 31]   dim=1152 heads=16 hd=72  inner=1152 dtype=float32 err 0.0335310... gate 0.001
13 json_line=14 x=[4, 1280, 11, 29]  dim=1280 heads=10 hd=128 inner=1280 dtype=float16 err 0.0500235... gate 0.001
18 json_line=19 x=[2, 1184, 9, 31]   dim=1184 heads=16 hd=74  inner=1184 dtype=float32 err 0.0979093... gate 0.001
30 json_line=31 x=[2, 5736, 11, 31]  dim=5736 heads=12 hd=128 inner=1536 dtype=float32 err 0.0916168... gate 0.001
37 json_line=38 x=[2, 2864, 11, 31]  dim=2864 heads=12 hd=128 inner=1536 dtype=float32 err 0.1866315... gate 0.001
```

每个失败例的 `hd` 满足 `round64(hd) == 128`（hd=72/74/128），即 `Dp=128`；13/13 无例外，`Dp=64` 的例全过。

## 适用场景

- 工程形态：raw-launch 纯 AscendC kernel，Cube 侧需要 `Nd2Nz`/`LoadData2D` 的 L1 组布局；host 侧用 tensor 视图/permute 做 staging。
- API 路径：`Nd2NzParams`（`nValue`/`dValue`/`srcDValue`/`dstNzC0Stride`）、`DataCopy(L1, GM, Nd2NzParams)`、`LoadData2DParams(..., transpose=false)`。
- 验证过的平台与 CANN 版本：Ascend310P3（DAV_2002 / dav-m200），CANN 9.1.0，上板实测。
- 适用粒度：`operator_family`（310P 上任何试图用"自然布局 + 单条 Nd2Nz"替换 fractal 镜像 staging 的 Cube kernel）。
- 路线优先级：`banned`（natural-B 用在 `Dp>=128`）；`safety_fallback` = 保留 Z 镜像布局（成对代价见「性能影响」）。
- 不适用/未验证：`Dp<=64` 且 `CBC<=4`（单面、少组）路径本 trace 内已验证可用；其他 `Dp` 值未逐一验证。

## 根因（现象边界）

- 出错条件与 `Dp` 强绑定：失败 13/13 全部 `Dp=128`，`Dp=64` 全过。`Dp = round64(hd)`，所以 `Dp=128` 意味着每个 L1 组片要装 **两个 64 面**（`nValue=64` 而 `dValue=128`，或等价的双面拼装）。
- 错误不是"全错"而是"部分行/块错"（误差 3e-2–1.9e-1、非 NaN、量级稳定），符合"L1 里的第二面位置与 `LoadData2D` 读取时假定的位置的错位"，而不是数学或索引计算错。
- 本 trace **未**把错位定位到具体面/地址（没有逐面 dump `l1k` 内容），因此机制层只到"双面装载的面一致性"这一现象边界。

真正可复用的结论不是"为什么错"，而是**错误包络的判据**：`Dp = round64(hd)`；只要 `Dp ≥ 128`（本 trace 仅实测 Dp=128；Dp=192/256 按判据推断，未验证），自然 B 的 L1 组布局就不再自洽。这条判据在全量里是 13/13 + 37 例通过的严格二分，可直接作为 gate。

## 解决配方（回退与收窄）

**整体回退（先恢复已知正确形态）**

```cpp
    // Iteration-2 natural-B mode0 path was reverted after 13/50 precision
    // failures on the full battery. Keep the proven Z-mirror path everywhere.
    const bool naturalB = false;
```

**只保留已证明的子集（最终形态）**

```cpp
    // Natural B is valid only for the empirically proven single-face Dp=64,
    // mode0 path. Dp=128 had 13/13 failures and is permanently excluded.
    const bool naturalB = (Dp == 64 && CBC <= 4 && Sp < 65535);
```

被回退的尝试本体（host staging 分支，`Dp<=128` 这一上限正是 bug 的来源）：

```cpp
    auto q16 = stage(0);
    auto k16 = stage(1);
    auto v16 = stage(2);
    const bool naturalB = (Dp <= 128 && Sp < 65535);
    if (naturalB) {
        // Natural-B recipe: K stays [Bp,heads,Sp,Dp]; only V needs a simple
        // transpose to [Bp,heads,Dp,Sp], replacing both fractal Z permutes.
        v16 = v16.transpose(2, 3).contiguous();
    } else {
        // Validated fallback for large Dp and uint16 srcDValue overflow shapes.
        v16 = v16.view({Bp, heads, CBC, 4, 16, NDt, 4, 16})
                  .permute({0, 1, 2, 5, 3, 6, 4, 7})
                  .contiguous();
        k16 = k16.view({Bp, heads, CBC, 4, 16, NDt, 4, 16})
                  .permute({0, 1, 2, 5, 6, 3, 7, 4})
                  .contiguous();
    }
```

## 设计决策

- 为什么整体回退而不是保留 Dp=64 子集继续推进：验收硬门要求全量 50/50 才允许测性能，37/50 的失败批不能用于性能结论；先回退取得确定的 50/50，再在已知边界内重启子集。
- 为什么最终仍保留 `Dp==64 && CBC<=4` 子集：该子集全量 50/50 且确定性通过，而且它的收益确凿（见「性能影响」：host staging 降幅大于 kernel 增慢）。
- 为什么把条件写成 `Dp == 64` 而不是 `Dp <= 128`：`Dp` 只会是 64 的倍数（`round64(hd)`），`Dp<=128` 把 128 也放进来了——这正是失败条件。等价的写法是 `Dp < 128`，但显式 `== 64` 更能防止未来再加"面"时误放行。
- 放弃的候选：为 `Dp=128` 写一条双面专用的 `Nd2NzParams`（`nValue=64` 两次 + 面偏移）——在没定位到错位地址之前，任何"修法"都只能靠全量试；而且这条路线即使修好，收益也只是把 staging 再压一点，不如把精力放到 N-tile（见另一张卡）。

## 系统信息

- 平台/工具链：Ascend310P3、CANN 9.1.0、torch_npu 2.10.0.post3；`build.sh` + CMake raw-launch。
- 相关文件：`host/op76_host.cpp`（staging 分支与 `naturalB` 判据、`Dp = round64(hd)`）、`kernel/op76_attn_310p.cpp`（`ndK`/`ndV` 与 `loadV` lambda、`pBNatural`）、`tests/test_op76.py`（全量 50 例与探针子集）。
- 判据来源：50 例的 `dim_heads` 需显式取（部分用例 `dim % heads != 0` 且显式覆盖 `dim_heads`），`hd = dim_heads or dim//heads`，`Dp = round64(hd)`。

## 验证信号

来源：natural-B staging 探索，同一二进制在不同启用条件下的三组全量数据（来源平台：310p；证据等级：tool_observed）。

- 自然 B 全开（`Dp<=128 && Sp<65535`）：`{'total': 50, 'pass': 37, 'fail': 13}`（来源平台：310p；证据等级：tool_observed）。
- 收紧到 `Dp<=128 && CBC<=4` 后的风险探针：6/6 PASS、误差与基线逐点一致，其中唯一的 `Dp=128` 例（case46）因为属 `mode1` 已退回旧路径、`err` 回到 5.1409e-05，探针因此对 Dp=128 完全失明（来源平台：310p；证据等级：tool_observed）。
- 全回退（`naturalB=false`）后全量：`{'total': 50, 'pass': 50, 'fail': 0}`（来源平台：310p；证据等级：tool_observed）。
- 只启用 `Dp==64 && CBC<=4` 子集后全量：`{'total': 50, 'pass': 50, 'fail': 0}`，确定性通过（来源平台：310p；证据等级：tool_observed）；代表集几何平均相对基线路线仍有提升（见「性能影响」）。
- 失败分布：13 例全部 `Dp=128`（hd=72/74/128），`Dp=64` 例无一失败（来源平台：310p；证据等级：tool_observed）。

## 性能影响

natural-B 路线的两段方向相反，必须成对看（来源平台：310p；成对对比：natural-B 路线 vs Z 镜像 staging 路线）：

- kernel 侧变慢：attention kernel 每调用相对基线路线上升约 14.5%（因为 K 的自然布局装载退化成 Nd2Nz 软件模拟，每 8 KB 一轮流水）。
- host 侧变快：整轮 device 时间在代表例上分别下降约 15.4% 与 10.8%，净收益来自 staging 的降幅大于 kernel 的涨幅。

也就是说，这条路线的价值完全取决于"host staging 在全量中的占比"；一旦把 staging 的其它部分也压掉，它的边际收益会转为负。

## 预防

- 凡是"用宿主布局替代 fractal 镜像"的尝试，先把失败条件表达成**几何判据**（本例 `Dp = round64(hd) > 64`），再用全量按该判据分桶核对；分桶后若一个桶 100% 失败，就不要在该桶里继续调。
- **收紧启用条件后必须重算探针覆盖**：本例把 `mode1` 排除后，探针里唯一覆盖 `Dp=128` 的 case46 恰好退回旧路径，于是 6/6 全绿而全量 13 例红。探针集必须始终至少命中每一个"仍被启用"的边界条件。
- 全量失败时先做"整体回退 + 复验 50/50"，再决定是否窄化子集；不要带着红批去测性能。
- 判断"布局错"还是"数值漂移"：误差 1e-2 以上、量级稳定、非 NaN → 布局/地址；1e-3 贴在门口 → 数值轨迹。

## 失效边界

- `Dp=128` 的失败机制只到"双 64 面装载的面一致性"这一现象边界，**未**定位到具体错位地址/面编号；因此本卡不能给出"如何修好 Dp=128"的配方。
- `Dp=64` 子集虽然 50/50 通过，但仍是"经验成立的子集"，不是"证明正确的子集"；后续改动（tile 宽、装载参数）时必须重跑全量。
- 未验证：`Dp=192/256`（多面）是否同样失败（按判据推断是，但没有数据）。
- 未验证，推断可迁移：其它需要"多 64 面装载"的 Nd2Nz/LoadData2D 场景（不仅 attention），面一致性风险同样存在。
- 未决项（优先项）：复现 `Dp=128` 并逐面 dump L1 内容，把"面错位"追到机制层（是 `dValue` 跨面 stride、还是 `LoadData2D` 的 `n` 分片与面边界不齐），是本卡的第一接续点。

## 坏实践

- 用"探针全绿"代替全量门去做性能结论（本例 6/6 绿但 37/50）。
- 收紧启用条件后不重算探针是否还覆盖边界（case46 被条件排除，探针失明）。
- 把 `Dp<=128` 这种"看起来安全"的上界写进启用条件，而不检查该上界自己就是失败面数。
- 局部性能收益已量到但全量失败时，应整块回退，不做局部保留。
