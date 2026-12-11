---
type: "Runbook"
title: host 必须按 kernel 声明 dtype 精确 cast
description: kernel/GEMM 只按声明的窄 dtype 解释 data_ptr；host 漏 cast 或提前 promote 后未转回，会造成整块乱码/全错（fp32-only softmax 误读 fp16 指针；FIA bf16 vT 未转 half）；修复是 host 按 kernel 声明 dtype 精确 cast。
tags: [task.migration, task.debugging, topic.precision, topic.data_movement.data_copy]
status: stable
sources: []
created_at: '2026-12-07T02:20:02Z'
updated_at: '2026-12-07T10:00:00Z'
platforms: [310p]
---

# host 必须按 kernel 声明 dtype 精确 cast
## 现象

CrissCrossAttention 的 `gamma=1` 结构自检在修完对角掩码后为 9/10，唯一的失败是 fp16 case 04 `[1,32,9,11]`：

```
[gamma=1 case 04] [1, 32, 9, 11] float16: matched=0.003157 maxabs=7.015e+02 pass=False
STRUCTURAL 9/10
```

同一批 case 里的 fp32（case 12/15/20/27/33/44/48）全部 `maxabs=0.0`，fp16 case 01（h=5,w=5，走 vendor 回退）也通过。只有“fp16 + 走自研 `cc_softmax` 路径”的 case 产生 701 这种量级的乱码，不是 1e-3 级的舍入误差。

## 适用场景

- 工程形态：Kernel 直调（torch 扩展 + AscendC kernel），kernel 只实现了 fp32 变体。
- API 路径：`EXEC_KERNEL_CMD` 传 `data_ptr()`、kernel 内 `reinterpret_cast<__gm__ float *>`、host `Tensor::to(at::kFloat)`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0（与 frontmatter `platforms` 一致）。
- 适用粒度：operator_family（所有“单一 dtype kernel + host 侧 cast”的实现）。
- 路线优先级：recommended_fastpath（host 先 promote 到 kernel dtype，算完再 cast 回输入 dtype）。
- 明确不适用 / 未验证场景：大 shape 下多 4 个 cast kernel 的开销未单独计量；bf16 结构自检用 fp32 路径，未验证 bf16 kernel 变体。

## 根因

通用合同：`data_ptr()` 不携带 dtype，kernel/GEMM 按其声明的操作数类型（如 `float*`、`half` A/B）解释内存。host 侧只要出现以下任一方向就会破合同：

- **kernel 固定窄 dtype，host 传入不同 dtype 的缓冲**：本节 cc_softmax 例子——fp16 bmm 输出按 `float*` 解引用。
- **host 为布局/精度把操作数 promote 成更宽 dtype，喂 kernel 前忘记转回**：附录 FIA bf16 例子——fp32 `vT` 喂给 `half` GM GEMM。

两种方向的共同规则：host 在调用 kernel/GEMM 前，按其对操作数的声明 dtype 精确转换；`reinterpret_cast` 不会改变位模式。

下面先看本节的主例：

`cc_softmax` 的 kernel 签名与指针解释固定为 fp32：

```cpp
eHGm_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(eH), ...);
eWGm_.SetGlobalBuffer(reinterpret_cast<__gm__ float *>(eW), ...);
```

host 在快速路径里直接把 `eH`/`eW` 的 `data_ptr()` 传给 kernel，但 `eH`/`eW` 是 `at::bmm` 的输出，dtype 跟随输入 `x`：fp16 输入时它们是 fp16。kernel 把 fp16 指针按 `float*` 解引用，读到的不是 bmm 的数值，而是把 2 个 half 拼成一个 float 的乱码，因此 softmax 输出完全错误（maxabs 701，matched 0.003）。

fp32 输入时 `eH/eW` 是 fp32，指针解释正确，所以 fp32 case 全部 bit-exact。fp16 的 fallback case（h<8 或 w<8）走的是 golden 的 vendor 表达式，不经过该 kernel，所以 case 01 通过。

## 解决配方

before（host 直接传原始 dtype 的 bmm 输出）：

```cpp
    if (h >= 8 && w >= 8 && h <= 32 && w <= 32) {
        aH = at::empty_like(eH);
        aW = at::empty_like(eW);
        void *eHP = eH.data_ptr();
        void *eWP = eW.data_ptr();
        void *aHP = aH.data_ptr();
        void *aWP = aW.data_ptr();
        const uint32_t cores = core_num();
        EXEC_KERNEL_CMD(cc_softmax, cores, eHP, eWP, aHP, aWP, b, h, w);
    } else {
```

after（非 fp32 先 promote 到 float，kernel 后再 cast 回输入 dtype）：

```cpp
    if (h >= 8 && w >= 8 && h <= 32 && w <= 32) {
        // cc_softmax is fp32-only: promote the bmm outputs for fp16/bf16 (the
        // device golden also runs this stage in fp32 after `_INF` promotion),
        // then round the probabilities back to the input dtype.
        const bool needCast = (x.scalar_type() != at::kFloat);
        auto eHf = needCast ? eH.to(at::kFloat) : eH;
        auto eWf = needCast ? eW.to(at::kFloat) : eW;
        aH = at::empty_like(eHf);
        aW = at::empty_like(eWf);
        eH = eHf; eW = eWf;
        void *eHP = eH.data_ptr();
        void *eWP = eW.data_ptr();
        void *aHP = aH.data_ptr();
        void *aWP = aW.data_ptr();
        auto mask = build_diag_mask(h, eH.options());
        void *mkP = mask.data_ptr();
        const uint32_t cores = core_num();
        EXEC_KERNEL_CMD(cc_softmax, cores, eHP, eWP, aHP, aWP, mkP, b, h, w);
        if (needCast) {
            aH = aH.to(x.scalar_type());
            aW = aW.to(x.scalar_type());
        }
    } else {
```

修复后 case 04 变为 `matched=1.000000 maxabs=0.000e+00`，结构自检 10/10。

## 设计决策

- 选择 host 侧 cast 而不是给 kernel 加 fp16 模板：fp16/bf16 只多 4 个 cast kernel（eH/eW 各一次、aH/aW 各一次），仍比 golden 的 ~11 个 launch 少；加模板会让 kernel 代码翻倍，且 softmax 内部本来就要在 fp32 里算。
- 这与 device golden 的行为一致：golden 的 `_INF` 是 fp32，设备上该段本来就会被提升到 fp32 计算。
- 当前方案属 recommended_fastpath（对 fp16/bf16）；fp32 路径不需要 cast。

## 系统信息

- 平台：Ascend310P3（dav-m200），CANN 9.0.0。
- 相关文件：
  - `44_CrissCrossAttention/op_host/cc_attention.cpp`（`cc_pipeline` 快速路径）
  - `44_CrissCrossAttention/op_kernel/cc_softmax.cpp`（fp32-only）
  - `44_CrissCrossAttention/precision/structural_check.py`
- 构建：`cmake .. -DSOC_VERSION=Ascend310P3` + `make -j6`。

## 预防

- 任何 `data_ptr()` 传给 kernel 前，检查 `tensor.scalar_type()` 与 kernel 期望的 dtype 是否一致；指针本身不携带 dtype。
- kernel 内的 `reinterpret_cast<__gm__ T *>` 不会做 dtype 检查，host 是唯一防线。
- 精度测试要按 dtype 分组看：fp32 全 bit-exact 不能证明 fp16 路径正确。
- 对“混合 dtype 的 graph”先确认 golden 在同一段是否也做了提升（如 `_INF` fp32 导致整段 fp32），再决定 cast 方向。

- host 封装的每个 GEMM 调用点，检查 A/B 的 dtype 是否与 kernel 的 `SetGlobalBuffer<T>` 一致；最好在封装里加断言。
- 看到 logits/中间激活全 NaN，先检查“是不是 fp32 被当成 half 读”，再查 tiling/地址。
- 在 dtype 矩阵测试里加入 fp32/bf16/fp16 三种输入；bf16 还要注意 host 的承载方式（本轨迹用 fp16 承载 bf16 值）。
- 统一规则：`data_ptr()` 不携带 dtype，host 必须按 kernel 声明 dtype 转换；FIA vT、fp32-only softmax 指针、fp32 pooled→half MatmulImpl 三例都按这一条检查。

## 验证信号

本卡来自 CrissCrossAttention 的 gamma=1 结构自检与 host cast 修复。

- 修复前 fp16 case 04 `[1,32,9,11]`：`matched=0.003157 maxabs=7.015e+02 pass=False`，同批 fp32 case 全部 `maxabs=0.0`（来源平台：310p；证据等级：tool_observed）。
- 修复后 case 04：`matched=1.000000 maxabs=0.000e+00 pass=True`；结构自检 `STRUCTURAL 10/10`（来源平台：310p；证据等级：tool_observed）。
- 全量精度随后 50/50（来源平台：310p；证据等级：tool_observed）。

- OutlookAttention fp32 pooled 直接当 half MatmulImpl A：before `pooled max=0`、`vProj max=2.384e-07`、`logits max=nan`，case 2 `maxabs 1.391e+05`；显式 `pooled.to(at::kHalf)` 后 `logits max=5.960e-08`，case 2 PASS（matched=0.9987 maxabs=2.434e-04 MERE=1.916e-06）（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只覆盖 fp16 输入走 fp32 kernel 的场景；bf16 的 host 路径是 widen 到 fp32，结构自检也走 fp32，未验证 bf16 kernel 变体。
- 多出的 4 个 cast kernel 在大 shape 上的开销未单独 profiling；在 #44 的性能口径里仍整体优于 golden。
- 若 kernel 内部有依赖输入 dtype 的分支，host cast 可能改变语义；本 kernel 没有。
- 未决项：无。

- fp32 pooled→half MatmulImpl 补充边界：只覆盖“kernel 固定 half、host 传 fp32”的 A 操作数错配；B/bias 同型错配未单独复现；bf16 由 fp16 承载时需检查数值范围（>65504 / <6e-5 会溢出）。

## 坏实践

- 只按地址传张量，host 不校验 dtype；kernel 里 `reinterpret_cast<float*>` 对 fp16 指针不会报错，只会产生乱码。
- 用 fp32 case 全部 bit-exact 推断 kernel 对所有 dtype 正确。
- 把 fp16 的 701 量级误差当成“舍入/溢出”，去调 `Exp` 或 `kNegInf`。

- 把 fp32 中间结果直接传给 half kernel，靠“编译能过”判断正确；或用 `reinterpret_cast` 在 host 侧把 fp32 指针转成 half 指针。

## 误诊

- 最初怀疑 fp16 的 exp 溢出（701 接近 fp16 max 65504 的量级），尝试在 kernel 内处理 fp16；实际是 host 传错指针 dtype。
- 结构自检里 fp16 的 fallback case 通过，进一步说明问题只在“自研 kernel + fp16”组合。

## 补充实例：FIA bf16 路径 vT 未转 half 致全错

### 现象

在一次 310P（Ascend310P3）的 FusedInferAttentionScore（FIA）迁移优化里（`op_host/fia.cpp`），PV 刚刚从 UB-staged 改成 NT GM-fed（A=probs fp16，B=Vᵀ），fp16 用例表现正常，但精度子集出现稳定的 bf16 失败：

```text
case  0 PASS max=0.003906 matched=1.0000      # fp16
case  1 PASS max=0.01562  matched=1.0000      # bf16
case  5 FAIL max=7.281    matched=0.0334      # bf16
case  6 PASS max=0         matched=1.0000      # fp16
case 11 PASS max=0         matched=1.0000      # bf16
case 35 FAIL max=8.016    matched=0.0483      # bf16
case 45 FAIL max=4.957    matched=0.0585      # bf16
```

（原始输出含各用例 shape，按跨算子纪律隐去；case 编号为基准用例索引。）特征：

- 失败**稳定复现**（同一子集连跑两次，失败集完全相同），所以不是竞态。
- 失败集中在 bf16 用例，但并非所有 bf16 都失败（同批还有 bf16 用例通过），说明不是 bf16 整条路径坏。
- 失败用例的输出量级和 torch 参考几乎不相关，像“输入是另一块内存的垃圾”。
- 在 PV launch 后加 `c10_npu::getCurrentNPUStream().synchronize()` 做诊断，失败不变——排除 lazy-exec 乱序/生命周期。

### 适用场景

- 工程形态：Ascend C host 调度 + 自研 cube kernel（fp16 GM-fed GEMM），attention 的 PV/GEMM。
- API 路径：`LaunchGemmGm` / `MatmulImpl`（A/B 为 fp16 GM 操作数）、host 侧 `Tensor::to(at::kHalf)`、`view/transpose/contiguous`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-2002）+ CANN 9.0.0；`platforms: [310p]`。
- 适用粒度：`operator_family`（attention/GEMM 的 host dtype 适配）。
- 路线优先级：`recommended_fastpath`（显式转换 dtype 后再喂 GEMM）。
- 明确不适用/未验证：其他 SoC；非 bf16/fp32 混合路径未验证。

### 根因

FIA 的 host 对 bf16 输入走 `ToBnsdFloat` 分支：先把 bf16 `.to(at::kFloat)` 做布局/转置，得到 **fp32** 的 `vb`；再在 PV 里 `vb.view(...).transpose(1,2).contiguous()` 得到 `vT`，但**没有把 dtype 转回 fp16**。GM-fed GEMM 的 A/B 类型是 `half`，于是 fp32 的位型被当成 fp16 解读：

- fp32 每个元素 4 字节，GEMM 按 2 字节步长读取，元素边界全错；读到的“half”值既不是原值也不是有意义的数，输出自然与参考无关。
- 为什么个别 bf16 用例仍通过？它们的数值/形状让垃圾读取的贡献很小，或输出恰好落在容差内（属于偶然，不可依赖）。
- 为什么 fp16 用例正常？fp16 输入的 `vb` 直接来自 layout kernel，本来就是 half；`vT` 也是 half。

诊断过程把范围一步步缩小：

1. 失败稳定 → 排除竞态；加 stream sync 仍失败 → 排除 lazy-exec 生命周期。
2. 用 `fia_gemm_dbg` 在合成形状上跑 NT GM GEMM，M/N/K 多组组合（含 K=64/128/192/256/384/512）与 torch bmm 的 **maxdiff=0** → 排除 GEMM 本身/tiling。
3. 剩下只能是 PV 的输入内容/类型；对照 fp16 与 bf16 两条 host 分支，发现 bf16 分支的 `vb` 是 fp32。

### 解决配方

### before（错误写法）

```cpp
        at::Tensor probsH = probs.to(at::kHalf);
        at::Tensor vT = vb.view({bnt, dm.s2, dm.d}).transpose(1, 2).contiguous();   // [bnt, d, s2]
        LaunchGemmGm(probsH, vT, o3, bnt, mrows, dm.d, dm.s2,
                     dm.s2, mrows * dm.s2, dm.s2, dm.d * dm.s2, dm.d, mrows * dm.d,
                     /*transB=*/true);
```

### after（正确写法）

```cpp
        at::Tensor probsH = probs.to(at::kHalf);
        // vb is fp32 on the bf16 path (host widen) and fp16 on the kernel-layout path;
        // the GEMM operands are fp16, so force the dtype before the transpose.
        at::Tensor vT = v3f.to(at::kHalf).view({bnt, dm.s2, dm.d})
                            .transpose(1, 2).contiguous();   // [bnt, d, s2]
        LaunchGemmGm(probsH, vT, o3, bnt, mrows, dm.d, dm.s2,
                     dm.s2, mrows * dm.s2, dm.s2, dm.d * dm.s2, dm.d, mrows * dm.d,
                     /*transB=*/true);
```

要点：在 **transpose/contiguous 之前** 显式 `.to(at::kHalf)`；`v3f` 是 BNSD 的 value 张量，bf16 分支里是 fp32、fp16 分支里已是 half（`.to(kHalf)` 对 half 是 no-op）。

### 诊断脚本（完整可执行）

```python
# /tmp/p12_gemmtest.py —— 先用合成形状排除 GEMM 本身
import os, sys, torch
ROOT = "/home/<user>/ported_ops/310P/L4/12_FusedInferAttentionScore"
sys.path.insert(0, ROOT)
import torch_npu
try:
    import fia_ext
except ImportError:
    torch.ops.load_library(os.path.join(ROOT, "build", "fia_ext.so"))
torch.manual_seed(0)

def test(M, N, K, G=1):
    a = torch.randn(G*M*K, dtype=torch.float16, device="npu")
    b = torch.randn(G*N*K, dtype=torch.float16, device="npu")
    c = torch.ops.npu.fia_gemm_dbg(a, b, G, M, N, K, K, M*K, K, N*K, N, M*N, 1)
    av = a.view(G, M, K).float()
    bv = b.view(G, N, K).float()
    ref = torch.bmm(av, bv.transpose(1, 2))
    cc = c.view(G, M, N)
    print(f"NT M={M} N={N} K={K} G={G} maxdiff={(cc-ref).abs().max().item():.4f}")

for K in (64, 128, 192, 256, 384, 512):
    test(128, 384, K)
test(512, 512, 512, 4)
test(256, 192, 256, 4)
test(768, 512, 384, 1)
```

输出全部 `maxdiff=0.0000`，从而把问题收敛到 PV 输入 dtype。

### 设计决策

- **为什么先怀疑 GEMM**：PV 刚从 UB-staged 换成 NT GM-fed，最自然的假设是新 GEMM 路径有形状/布局 bug；合成 `fia_gemm_dbg` 对照把 GEMM 排除后，才转向 host 输入。
- **为什么不是竞态**：加 stream sync 后失败不变；失败集稳定复现；这两点足够排除 lazy-exec 乱序。
- **为什么在 transpose 前转换**：bf16 分支的布局是 `.to(kFloat).transpose(...).contiguous()` 得到的 fp32；先转 half 再做 transpose，避免对 fp32 大张量做无谓的 4 字节搬运（`contiguous` 的输出直接是 half）。
- **路线档位**：`recommended_fastpath`；若保留原 UB-staged PV，则不需要这一步（但失去 NT 的性能收益）。

### 系统信息

- 平台：Ascend310P3（dav-2002），CANN 9.0.0。
- 文件：`310P/L4/12_FusedInferAttentionScore/op_host/fia.cpp`（`ToBnsdFloat`/`ToBnsdHalf` 与 PV 调度）、`op_host/fia.cpp` 的 `fia_gemm_dbg` 调试入口。
- 相关 host 分支：`LayoutKernelOk` 对 bf16 返回 false，bf16 走 `ToBnsdFloat`（fp32 布局），fp16 走 layout kernel（half）。

### 验证信号

本卡来自一次 310P（Ascend310P3，CANN 9.0.0）的 FIA PV 改造会话：NT PV 后 bf16 用例稳定失败，合成 GEMM 与 sync 诊断排除后定位到 vT dtype。

- 失败子集：bf16 用例 matched 0.0334/0.0483/0.0585，max 7.281/8.016/4.957，连跑两次稳定复现（来源平台：310p；证据等级：tool_observed）。
- 加 stream sync 诊断后失败不变（0/3）（来源平台：310p；证据等级：tool_observed）。
- 合成 NT GM GEMM：M/N/K 多组（含 K=64/128/192/256/384/512）与 torch bmm maxdiff=0（来源平台：310p；证据等级：tool_observed）。
- 修复 dtype 后：子集 7/7 PASS，bf16 用例 matched=1.0（来源平台：310p；证据等级：tool_observed）。
- 最终全量精度 50/50（来源平台：310p；证据等级：tool_observed）。

### 失效边界

- 只在 Ascend310P3 + CANN 9.0.0 上验证。
- 只覆盖“GEMM 操作数声明为 fp16、host 输入可能是 bf16/fp32”的场景；其他 dtype 组合未验证。
- 本卡不解释为何少数 bf16 用例在 dtype 错误时仍偶然通过；不要把“个别用例通过”当作 dtype 正确的证据。
- **未决项（优先）**：在库/框架层是否可以在 `LaunchGemmGm` 内部做 dtype 断言（像 TORCH_CHECK 一样在错误 dtype 时 fail-loud），以杜绝此类“按位读垃圾”；下一步评估在 host 封装层加 dtype 检查的成本与影响面。

### 坏实践

- host 分支返回的中间张量 dtype 不统一（fp16 分支 half、bf16 分支 fp32），下游默认“都是 half”。
- 用“个别用例通过”判断 dtype 路径正确；应按输入 dtype 分组跑子集，并确保每组都有失败样本覆盖。
- 把 dtype 错误误判为竞态，先加 sync 而不是先做合成 GEMM 对照。

### 误诊

- 最初怀疑 NT GEMM 的 tiling/形状，甚至尝试加 sync 排除 lazy-exec 乱序；最后用 `fia_gemm_dbg` 证明 GEMM 逐位正确，并用 fp16/bf16 分支对照发现 `vb` 的 dtype 不一致。这个顺序说明：先用合成数据把握手协议（GEMM）单独验证，再排查上下游，比在整条链上加 sync 更快。

## 补充实例二：fp32 pooled 直接当 half MatmulImpl A 操作数（OutlookAttention）

### 现象

`55_OutlookAttention` 的 case 2（fp32）在修完 head 块布局与 softmax 行距后，stage 对拍仍是：

```text
pooled         max=0.000e+00 mean=0.000e+00 refmax=4.101e+00
vProj          max=2.384e-07 mean=1.547e-08 refmax=2.125e+00
attn shape (64, 1, 16) ref (1, 1, 64, 1, 1)
logits         max=nan
```

`pooled` 逐位正确、`vProj` 只差 2.4e-7，但 `logits` 是 NaN。logits 来自：

```cpp
const int64_t nLogit = (heads * k2 * k2 + 15) / 16 * 16;
at::Tensor logits = at::empty({b * L, nLogit}, x.options().dtype(at::kFloat));
launch_linear(pooled, waH, baF, logits, b * L, nLogit, c);
```

而 `pooled` 是 `at::empty(..., kFloat)`，`launch_linear` 的 kernel 把 A 操作数按 `__gm__ half*` 解释。kernel 的 `Init` 里：

```cpp
aGM_.SetGlobalBuffer(reinterpret_cast<__gm__ half *>(a));
```

fp32 的 4 字节浮点位模式被当作 2 个 half 读：符号/指数/尾数位被拆成两个 half 位模式，绝大多数是 NaN/Inf/垃圾，因此 logits 全 NaN。该 bug 在 `k2=1` 时可能被 softmax 的“1 个元素归一化”掩盖；`k2>1` 时必炸。同一类问题在 `100_BlockSparseAttnBwd` 的 `chz` 上也出现过（fp32 的 `chz` 被直接喂给 half 的 GEMM）。

### 解决配方

before（fp32 直接传）：

```cpp
const int64_t nLogit = (heads * k2 * k2 + 15) / 16 * 16;
at::Tensor logits = at::empty({b * L, nLogit}, x.options().dtype(at::kFloat));
launch_linear(pooled, waH, baF, logits, b * L, nLogit, c);
```

after（显式 cast 到 fp16）：

```cpp
const int64_t nLogit = (heads * k2 * k2 + 15) / 16 * 16;
// GEMM A operand MUST be fp16: an fp32 buffer reinterpreted as half reads
// float bit patterns (=> garbage / NaN).  The golden's fp32 Linear rounds its
// input to fp16 internally, so an explicit cast matches it.
at::Tensor pooledH = pooled.to(at::kHalf).contiguous();
at::Tensor logits = at::empty({b * L, nLogit}, x.options().dtype(at::kFloat));
launch_linear(pooledH, waH, baF, logits, b * L, nLogit, c);
```

规则：

1. 任何 `launch_linear`/`launch_gemm` 的 A/B 操作数，在 host 侧按 kernel 的类型显式 cast，不要依赖隐式转换；
2. 如果 A 是中间结果（如 pooled），cast 会多一次 kernel，但这是必要的；可以把 cast 融进上游 kernel（如果上游本来就要输出 fp16）；
3. 在封装的 host 函数里加 `TORCH_CHECK(src.scalar_type() == at::kHalf, "A must be fp16")`，把这个错误挡在 launch 前。

### 设计决策

- 选择 host 侧 `pooled.to(at::kHalf).contiguous()` 而不是改 kernel 模板支持 fp32 A：golden 的 fp32 Linear 内部就是 fp16 操作数，host cast 与它的舍入点一致；改 kernel 模板会引入 fp32 cube 路径（m200 上不一定有/更慢）。
- 选择在 logits GEMM 前 cast，而不是在 `ol_pool` 输出时直接输出 fp16：`pooled` 还要用于其他分支/调试；cast 只发生在进入 half GEMM 的边界。
- 没有用 `reinterpret_cast<half*>` 的“位模式”技巧：那正是 bug 的来源。

### 与既有两例的统一规则

本卡的三个实例（fp32-only softmax 指针、FIA bf16 vT、fp32 pooled 喂 half MatmulImpl）是同一合同：**`data_ptr()` 不携带 dtype，host 必须按 kernel 声明/模板实例的 dtype 显式转换**。FIA 的 vT 是“host 分支返回 fp32、下游按 half 读”，pooled 是“中间张量 fp32、half GEMM 直接读”，softmax 是“fp16 输出按 float* 读”；三者都不报错、只产生乱码/NaN。通用检查：在每次 launch 前对照 `SetGlobalBuffer<T>` / MatmulType 的 dtype 与 `tensor.scalar_type()`，不一致就 cast 或 fail-loud。

### 验证信号

来源：在 310P 上运行 `55_OutlookAttention` 的 stage 对拍与 `check55.py`。

- before：`pooled max=0.000e+00`、`vProj max=2.384e-07`、`logits max=nan`；case 2 `maxabs 1.391e+05`（来源平台：310p；证据等级：tool_observed）。
- after：`logits max=5.960e-08 mean=2.619e-09 refmax=1.621e+00`；cases 0–4 `SUMMARY 5/5 PASS`，case 2 `PASS matched=0.9987 maxabs=2.434e-04 MERE=1.916e-06`（来源平台：310p；证据等级：tool_observed）。
- dtype/shape 矩阵：`B8 H14 W8 C448 heads2 float32: max=4.596e-05`、`B1 H8 W8 C128 heads2 float32: max=1.192e-07`、`B1 H8 W8 C64 heads2 bfloat16: max=0.000e+00`（来源平台：310p；证据等级：tool_observed）。

### 失效边界

- 本卡只覆盖“kernel 固定 half、host 传 fp32”的错配；如果 kernel 支持多 dtype 模板，需要按模板实例检查。只验证了 A 操作数；B/bias 的 dtype 错配同理，但本轨迹未单独复现。
- bf16 在 m200 无硬件，host 用 fp16 承载；如果 bf16 的数值范围超出 fp16（>65504 或 <6e-5），会溢出，需要在 host 做范围检查或 fail-loud。
- 未决项：在 `launch_linear` 封装里加 dtype 断言并扫描所有调用点；检查 100 的 `chz`、50/57 的中间激活是否还有同型错配。

### 坏实践

- 把 fp32 中间结果直接传给 half kernel，靠“编译能过”判断正确；或用 `reinterpret_cast` 在 host 侧把 fp32 指针转成 half 指针。
- 只测 fp16 输入，不测 fp32/bf16，漏掉 dtype 错配。

### 误诊

- 误诊为“pooled 的池化算错”：pooled maxdiff=0，逐位正确。
- 误诊为“GEMM 的 tiling/bias 错”：logits 全 NaN，不是数值偏差；bias 已补零。
- 误诊为“softmax 的 NaN 来自上游”：softmax 读到 NaN 是因为 logits GEMM 已经 NaN，根因在 A 操作数 dtype。
