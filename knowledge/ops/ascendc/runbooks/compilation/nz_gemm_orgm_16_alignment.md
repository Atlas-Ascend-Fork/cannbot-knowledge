---
type: "Runbook"
title: "NZ GEMM 的 orgM 未 16 对齐会错位，需补齐并窄化"
description: "C-in-GM NZ GEMM 在 orgM%16≠0 且 M 较大时确定性全错；改用 round_up(M,16) 作为 orgM 并写 padded C、事后 narrow 后恢复 bit-exact。"
tags: [task.debugging, topic.data_movement.layout_transform, topic.implementation.tiling, topic.alignment]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-04T03:44:48Z'
platforms: ["310p"]
---

# NZ GEMM 的 orgM 未 16 对齐会错位，需补齐并窄化

## 现象

在 55_OutlookAttention 的 310P（dav-m200，CANN 9.0.0）上，C-in-GM NZ GEMM（A6）首版通过 4-case sanity 和多数 case，但全量 50-case 在一个大 M 的用例上灾难性失败：

```
case 21 FAIL matched=0.0028 maxabs=8.266e+00 MERE=1.066e+01 viol=18075488
```

输入与权重检查都正常；换成 identity 权重 + 合成输入（同一形状）仍复现，说明不是数据问题。用 identity 权重探针对比 M 只差 8 的两个形状：

- `M=100352`（16 的倍数）：`exact-wrong=0/19267584 maxabs=0`
- `M=100344`（`M%16=8`）：`exact-wrong=16055040/19266048 maxabs=1727`，且错误图呈列块结构：

```
h111w904c192_h4k1 M=100344 C=192: exact-wrong=16055040/19266048 maxabs=1727
    r  0: [0, 256, 256, 256, 256, 256, 256, 256]
    r 16: [0, 256, 256, 256, 256, 256, 256, 256]
    ...
```

即第一列块（cols 0–15）正确，其余列块全错；把 C 换成 128/256 也复现（不是某个 K/N 的特例），但 M=24、M=1032、M=2040 等“小 M 且未对齐”又正常。最终定位为：**大 M 且 orgM 未 16 对齐**时，库的 A-NZ stride 与我们的 pack 布局漂移。

修复方式：不要用真实 M 作为 GEMM 的 orgM；用 `rowspad = round_up(M,16)` 作为 orgM 运行（A pack 的 pad 行本来就是零），把 C 写到 `[rowspad, N]` 的 padded 缓冲区，完成后 `narrow(0,0,M)` 返回。修改后：

- identity 探针 `M=100344 exact-wrong=0/19266048 maxabs=0`；
- 原先失败的 case 与 C=8 的 K 补齐 case 一起 PASS：`case 21 PASS matched=1.0000 ... viol=0`、`case 45 PASS matched=1.0000 maxabs=0.000e+00 viol=0`。

## 适用场景

- 工程形态：kernel 直调 + host 侧 NZ pack（A 操作数）与 C-in-GM GEMM。
- API 路径：`MatmulType<GM, CubeFormat::NZ, half, ...>` + `MatmulImpl::SetOrgShape/SetSingleShape`；host `MatmulApiTiling::SetOrgShape(mm,nn,kk)`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`operator_family`（310P 上所有自打包 NZ A 操作数并调用 MatmulImpl 的 GEMM）。
- 路线优先级：`recommended_fastpath`（实现简单、无精度代价：pad 行在 pack 中本来就是零）。
- 明确不适用/未验证：其它平台的 NZ stride 约定未验证；若库版本修复了对齐问题，这个 pad 仍应无害（未验证）。

## 根因

A 的 NZ 布局是 `[K/16][alignedOrgM][16]`：第 q 个 K-quantum 的基址是 `q * alignedOrgM * 16`，其中 `alignedOrgM = round_up(orgM,16)`。我们的 pack 一直按 `round_up(M,16)` 写。但当传给 GEMM 的 orgM 是真实 M（未对齐）时，库内部推导的 A quantum stride 与我们 pack 的 stride 不一致：从 identity 探针的列映射可解出，读到的位置相对 pack 有 `8q` 行的偏移（q 为 K-quantum 序号），于是 q=0（对应输出前 16 列）正确、q≥1 的列块整体错位。

关键点是：**pack 的布局是对的，GEMM 的 orgM 也必须是对齐后的值；两者必须用同一个 alignedOrgM。**

## 解决配方

Before（A6.1：用真实 M 作为 orgM，C 直接写 `[M,N]`）：

```cpp
// op_host/outlook_attention.cpp（A6.1）
const int64_t rowspad = (M + 15) / 16 * 16;
at::Tensor aNz = at::empty({Kpad / 16, rowspad, 16}, src.options());
launch_pack_rows(aNz, aSrc, M, rowspad, Kpad, Kpad);
at::Tensor bNz = cached_weight_nz(wtSrc, wtRows, Kpad, wtNz);
const auto &til = get_tiling_nzgm(src, M, N, Kpad, kNzTile, true, true);
const int64_t nTasks = ((M + kNzTile - 1) / kNzTile) * ((N + kNzTile - 1) / kNzTile);
uint32_t bd = static_cast<uint32_t>(std::min<int64_t>(8, std::max<int64_t>(1, nTasks)));
void *aP = aNz.data_ptr();
void *bP = bNz.data_ptr();
void *cP = dst.data_ptr();
void *biasP = bias.data_ptr();
void *tP = til.data_ptr();
int64_t groups = 1, mm = M, nn = N, kk = Kpad, aBatch = 0, bBatch = 0;
int64_t cPitch = N, cBatch = 0, useBias = 1;
EXEC_KERNEL_CMD(ol_gemm_nz, bd, aP, bP, cP, biasP, tP, groups, mm, nn, kk, aBatch, bBatch,
                cPitch, cBatch, kNzTile, useBias);
```

```cpp
// 调用点（A6.1）：vProj/logits/outP 都按真实 M 分配
at::Tensor vProj = at::empty({b * h * w, innerF}, x.options().dtype(at::kFloat));
launch_linear(xh, wv, buildWv, innerF, bvF, vProj, b * h * w, innerF, c);
...
at::Tensor logits = at::empty({b * L, nLogit}, x.options().dtype(at::kFloat));
launch_linear(pooledH, wa, buildWa, nLogit, baF, logits, b * L, nLogit, c);
...
at::Tensor outP = at::empty({b * h * w, cP}, x.options().dtype(at::kFloat));
launch_linear(folded, wp, buildWp, cP, bpPad, outP, b * h * w, cP, innerF);
```

After（A6.2：GEMM orgM 用 rowspad，C 写 padded 缓冲，调用点 narrow）：

```cpp
// op_host/outlook_attention.cpp（A6.2）
// Run the GEMM with an org M aligned to 16 so the library's A-NZ
// stride formulas (aligned chunk base vs runtime quantum stride)
// coincide with the pack layout; the pad rows are zero in the pack.
// dst must have rowspad rows; callers narrow to M afterwards.
const int64_t rowspad = (M + 15) / 16 * 16;
TORCH_CHECK(dst.size(0) >= rowspad, "nz linear dst rows");
at::Tensor aNz = at::empty({Kpad / 16, rowspad, 16}, src.options());
launch_pack_rows(aNz, aSrc, M, rowspad, Kpad, Kpad);
at::Tensor bNz = cached_weight_nz(wtSrc, wtRows, Kpad, wtNz);
const auto &til = get_tiling_nzgm(src, rowspad, N, Kpad, kNzTile, true, true);
const int64_t nTasks = ((rowspad + kNzTile - 1) / kNzTile) * ((N + kNzTile - 1) / kNzTile);
uint32_t bd = static_cast<uint32_t>(std::min<int64_t>(8, std::max<int64_t>(1, nTasks)));
void *aP = aNz.data_ptr();
void *bP = bNz.data_ptr();
void *cP = dst.data_ptr();
void *biasP = bias.data_ptr();
void *tP = til.data_ptr();
int64_t groups = 1, mm = rowspad, nn = N, kk = Kpad, aBatch = 0, bBatch = 0;
int64_t cPitch = N, cBatch = 0, useBias = 1;
EXEC_KERNEL_CMD(ol_gemm_nz, bd, aP, bP, cP, biasP, tP, groups, mm, nn, kk, aBatch, bBatch,
                cPitch, cBatch, kNzTile, useBias);
```

```cpp
// 调用点（A6.2）
const int64_t vM = b * h * w;
const int64_t vMpad = (vM + 15) / 16 * 16;
at::Tensor vProjPad = at::empty({vMpad, innerF}, x.options().dtype(at::kFloat));
launch_linear(xh, wv, buildWv, innerF, bvF, vProjPad, vM, innerF, c);
at::Tensor vProj = vProjPad.narrow(0, 0, vM);

const int64_t lM = b * L;
const int64_t lMpad = (lM + 15) / 16 * 16;
at::Tensor logitsPad = at::empty({lMpad, nLogit}, x.options().dtype(at::kFloat));
launch_linear(pooledH, wa, buildWa, nLogit, baF, logitsPad, lM, nLogit, c);
at::Tensor logits = logitsPad.narrow(0, 0, lM);

at::Tensor outPPad = at::empty({vMpad, cP}, x.options().dtype(at::kFloat));
launch_linear(folded, wp, buildWp, cP, bpPad, outPPad, vM, cP, innerF);
at::Tensor outP = outPPad.narrow(0, 0, vM);
```

## 设计决策

1. **选择“pad orgM”而不是“改 pack 的 stride”**：库的 stride 由 orgM 推导，用户无法直接指定；把 orgM 对齐是唯一能同时满足 pack 布局和库公式的方式。pad 行在 pack 里本来就是零，数学上无副作用。
2. **选择“padded C + narrow”而不是“pad 后 copy 回”**：`narrow` 只是视图，不产生额外拷贝；代价只是 C 缓冲区多 `(rowspad-M)*N*4` 字节。
3. **缓存 key 与 tiling key 都用 rowspad**：避免对齐/未对齐两种 orgM 复用同一 tiling。
4. **在 `launch_linear` 内部统一处理**：三个投影（vProj/logits/outP）都走同一入口，调用点只需按 padded 尺寸分配。

## 系统信息

- 工具链/平台：CANN 9.0.0，Ascend310P3（dav-m200），`__NPU_ARCH__==2002`，device 5。
- 文件：`op_host/outlook_attention.cpp`（`launch_linear` 与三个调用点）；`op_kernel/outlook_attention.cpp` 的 `ol_pack_rows`/`ol_gemm_nz` 不变。
- 诊断脚本：`perf/55_OutlookAttention/diag_identity.py`（identity 权重 + 值编码 (row%r, col) 解码布局）、`scripts/check55.py`。

## 验证信号

以下信号来自 55_OutlookAttention 在 310P 上的 A6 修复前后：identity 探针在同一 C/K/heads 下只改变 M 的对齐性，随后跑原先失败的 case。

- 修复前 `M=100344`（未对齐）identity 探针 `exact-wrong=16055040/19266048 maxabs=1727`，第一列块 0 错、其余列块 256/256 错；`M=100352`（对齐）`exact-wrong=0`（来源平台：310p；证据等级：tool_observed）。
- 修复后 `M=100344` identity 探针 `exact-wrong=0/19266048 maxabs=0`（来源平台：310p；证据等级：tool_observed）。
- 修复后原失败 case 与 K 补齐 case：`case 21 PASS matched=1.0000 maxabs=1.562e-02 MERE=3.505e-07 viol=0`、`case 45 PASS matched=1.0000 maxabs=0.000e+00 MERE=0.000e+00 viol=0`，`SUMMARY 2/2 PASS`（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在 Ascend310P3 + CANN 9.0.0 验证；其它版本的 NZ tiling 是否也有同样的未对齐行为未验证。
- 该修复对 aligned M 无影响（rowspad==M），但会为未对齐 M 的每个 linear 输出多分配至多 15 行 C；极小 M 的固定开销可忽略。
- 未决项（优先）：在库源码/反汇编中确认 A-NZ quantum stride 的确切公式（是 `orgM*16` 还是别的），把“未对齐会漂移”从观测规律升级为机制结论；同时验证该问题是否只出现在大 M（本 trace 中 M 在 2040 以下未对齐仍正常）。

## 坏实践

- 只把 A pack 的 rowspad 对齐，却把真实 M 传给 `SetOrgShape`/tiling；两者必须用同一个 alignedOrgM。
- 用 identity 探针只测对齐 M 就宣布 NZ 路径正确；未对齐的大 M 才是隐藏触发点。
- 看到“第一列块正确、其余全错”就怀疑 B 布局或 C pitch；在 NZ A 布局里这也可以是 A quantum stride 漂移的特征。
