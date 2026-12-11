---
type: "Runbook"
title: "attention scale 折进 q 破坏 310P fp32 精度门"
description: "310P 多头 attention 把 1/sqrt(d) 折进 q 会改变 fp16 内部取整的下游放大，严格 fp32 门 matched 从 1.0 掉到 0.67；scale 在 matmul 之后乘可恢复逐位一致。"
tags: [task.debugging, topic.precision, topic.attention]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# attention scale 折进 q 破坏 310P fp32 精度门

## 现象

在迁移 MobileViTAttention（3 层 PreNorm attention 复合块）时，实现把 golden 的注意力缩放 `HEAD_DIM ** -0.5 = 0.125`（2 的幂）提前折进 q，再算 score matmul：

```cpp
at::Tensor q = to_bhnd(parts[0]) * scale;   // scale = 0.125
at::Tensor kq = to_bhnd(parts[1]).transpose(-1, -2);
at::Tensor vq = to_bhnd(parts[2]);
at::Tensor attn = at::softmax(at::matmul(q, kq), -1);
```

fp32 用例 case 9（输入 `(2,32,160,104)`、patch=8、dim=384）与 case 10（`(2,16,165,121)`、patch=11、dim=256）在隔离复测中稳定 FAIL：

```
case  9 FAIL matched=0.6729 maxabs=1.752e-04 MERE=6.225e-04 viol=0  accuracy checks failed
case 10 FAIL matched=0.7378 maxabs=1.642e-04 MERE=4.309e-04 viol=0  accuracy checks failed
SUMMARY 0/2 PASS
```

同一实现的 Python replica 与 C++ op **逐位一致**（maxabs=0.0），但 replica 与 golden 差 1.75e-4——说明问题在"公式/数值路径"，不是 C++ 实现 bug。定位探针显示：

```
fold vs golden attn maxabs 2.7939677238464355e-09
materialised-fold attn vs golden maxabs 2.7939677238464355e-09
o diff 1.239776611328125e-05
```

把 scale 改成在 score matmul **之后**乘（完全照 golden 的表达式）后：

```
case  9 PASS matched=1.0000 maxabs=0.000e+00 MERE=0.000e+00 viol=0
case 10 PASS matched=1.0000 maxabs=0.000e+00 MERE=0.000e+00 viol=0
SUMMARY 2/2 PASS
```

最终该算子全量 49/49 PASS（全部 maxabs=0.0）。

## 适用场景

- 工程形态：host 组合迁移 / attention 复合块 kernel 直调。
- API 路径：`at::softmax(at::matmul(q, k^T) * scale, -1)`，q/k 为 `[b,p,h,n,d]` fp32（310P 内部转 fp16）。
- 验证过的平台与 CANN 版本：310P（Ascend310P3，dav-m200）+ CANN 9.0.0，torch_npu 2.9.0.post2。
- 适用粒度：operator_family（attention 类算子）。
- 路线优先级：recommended_fastpath（fp32 严格门下的唯一安全写法）。
- 不适用 / 未验证场景：scale 不是 2 的幂时折进 q 在实数域都不等价，不能折；fp16/bf16 输出门更宽，单层 attention 可能容忍折 q（#54 的实测见失效边界）。

## 根因

golden 的表达式是：

```python
attn = torch.softmax(torch.matmul(q, kk.transpose(-1, -2)) * (HEAD_DIM ** -0.5), dim=-1)
```

即先做 score matmul（310P 上操作数被舍入到 fp16、fp32 累加），再在 fp32 中乘 0.125。折进 q 的写法变成先算 `q * 0.125`（fp32）再进入同一个 fp16 内部 matmul。数学上 0.125 是 2 的幂，`fp16(q * 0.125) = fp16(q) * 0.125` 对正规数成立；但实测折 q 后 softmax 输出仍与 golden 差 2.79e-9。

机制链（实测 + 推断标注）：

1. 折 q 使 score/attn 相对 golden 产生 **2.79e-9** 的扰动（实测）；
2. 该扰动进入 PV 的 `matmul(attn, v)`。310P 的 fp32 matmul 会把 attn 舍入到 fp16（精度 2^-11）；当某个元素恰好落在 fp16 取整边界（tie）上时，1e-9 的输入变化即可把舍入结果翻到相邻值，单元素相对变化可达 ~1e-3（推断的机制，未直接插桩取整边界）；
3. 实测 PV 输出 o 因此差 **1.24e-5**；
4. o 再经 out projection + FFN 残差，单层输出差 ~1.5e-4；3 层叠加后 case 9 有 32.7% 的元素相对误差 > 1.22e-4（case 10 为 26.2%），超过"matched≥0.9"的 fp32 门（26-33% > 10%），matched 掉到 0.67/0.74。

把 scale 放回 matmul 之后，候选与 golden 的 op 顺序完全一致，上述 1e-9 扰动消失，端到端恢复 maxabs=0.0。

## 设计决策

- 严格 fp32 门（rel 1.22e-4、matched≥0.9）下，**逐字复刻 golden 的 op 顺序**优先于"省一次乘法 pass"的优化；scale 必须在 matmul 之后乘。
- 只有当 scale 是 2 的幂且输出门较宽（fp16/bf16）时，才考虑折 q；折 q 的收益是省掉一次 `[b,p,h,n,n]` 的 fp32 乘法。
- 没有采用"放宽容差"或"改 golden"来让折 q 通过——这是测试侧放松；正确的做法是恢复 golden 的操作顺序。

## 系统信息

- toolchain：CANN 9.0.0，torch 2.9.0+cpu，torch_npu 2.9.0.post2.dev20260410。
- SOC：Ascend310P3（dav-m200），device 5。
- 相关文件（trace 内实际读写）：
  - `/home/<user>/ported_ops/310P/L4/53_MobileViTAttention/op_host/mobilevit_attention.cpp`
  - `/home/<user>/ported_ops/310P/L4/53_MobileViTAttention/model_new_ascendc.py`
  - `/tmp/s3probe/dbg53_scale.py`、`/tmp/s3probe/dbg53_qmat.py`、`/tmp/s3probe/dbg53_attn.py`、`/tmp/s3probe/dbg53_attn2.py`（定位探针）
- 常量：`HEADS=8`、`HEAD_DIM=64`、`INNER_DIM=512`（来自该 benchmark 的算子定义；跨算子复用时按实际 dim 取 scale）。

## 完整代码

修复前（会挂 fp32 门的写法）：

```cpp
// op_host/mobilevit_attention.cpp（before）
at::Tensor qkv = mm32(a.view({b * p * n, dim}).to(at::kHalf), qkv_w[l]);  // [M, 3*inner]
qkv = qkv.view({b, p, n, 3, HEADS, HEAD_DIM});
at::Tensor q = qkv.select(3, 0).permute({0, 1, 3, 2, 4}) * scale;   // [b,p,h,n,d]
at::Tensor kq = qkv.select(3, 1).permute({0, 1, 3, 4, 2});          // [b,p,h,d,n]
at::Tensor vq = qkv.select(3, 2).permute({0, 1, 3, 2, 4});          // [b,p,h,n,d]
at::Tensor attn = at::softmax(at::matmul(q, kq), -1);
```

修复后（matmul 之后乘 scale；同时用 golden 的 chunk+reshape 物化布局）：

```cpp
// op_host/mobilevit_attention.cpp（after）
at::Tensor qkv = mm32(a.view({b * p * n, dim}).to(at::kHalf), qkv_w[l]);  // [M, 3*inner]
// Golden layout contract: chunk(3,-1) then reshape (which materialises
// a contiguous [b,p,n,heads,hd]) before permute.
at::Tensor qkv3 = qkv.view({b, p, n, 3 * INNER_DIM});
std::vector<at::Tensor> parts = at::chunk(qkv3, 3, -1);
auto to_bhnd = [&](const at::Tensor &t) {
    return t.reshape({b, p, n, HEADS, HEAD_DIM}).permute({0, 1, 3, 2, 4});
};
// Scale is applied AFTER the score matmul exactly as the golden does:
// folding it into q is mathematically exact but flips fp16 casts for
// sub-normal products, which the fp32 gate amplifies.
at::Tensor q = to_bhnd(parts[0]);                         // [b,p,h,n,d]
at::Tensor kq = to_bhnd(parts[1]).transpose(-1, -2);      // [b,p,h,d,n]
at::Tensor vq = to_bhnd(parts[2]);                        // [b,p,h,n,d]
at::Tensor attn = at::softmax(at::matmul(q, kq) * scale, -1);
```

定位探针（verbatim，用于证明"折 q 让 attn 差 2.8e-9、PV 后 o 差 1.24e-5"）：

```python
# /tmp/s3probe/dbg53_qmat.py（节选）
qkv=F.linear(a,qkv_w[0]).chunk(3,-1)
q0,k0,v0=[t.reshape(b,p,n,HEADS,HD).permute(0,1,3,2,4) for t in qkv]
attn_gold=torch.softmax(torch.matmul(q0,k0.transpose(-1,-2))*scale,dim=-1)
qm=(q0*scale)                      # materialised contiguous
attn_mat=torch.softmax(torch.matmul(qm,k0.transpose(-1,-2)),dim=-1)
print("materialised-fold attn vs golden maxabs", (attn_gold-attn_mat).abs().max().item())
o_gold=torch.matmul(attn_gold,v0).permute(0,1,3,2,4).reshape(b,p,n,INNER)
o_mat=torch.matmul(attn_mat,v0).permute(0,1,3,2,4).reshape(b,p,n,INNER)
print("o diff", (o_gold-o_mat).abs().max().item())
```

## 性能影响

- 折 q 的收益：省掉一次 `[b,p,h,n,n]` 的 fp32 乘法 pass（对 n 大的 case 可观）。
- 修复为 matmul 后乘后，该算子最终 9-case 子集性能 geomean 为 1.03×（相对同一 benchmark 的忠实 compose 标杆，来源平台 310p）；也就是说，正确性修复没有把该算子压到门以下。
- 反例参照：#54 OptimizedFlashAttention 在单层 attention 上保留了折 q，并在其所有实测 case 上保持 maxabs=0.0（见失效边界），说明该修复的必要性取决于输出门与层数，而不是折 q 永远错。

## 预防

- 严格 fp32 门下，attention 的 scale 位置按 golden 原样保留（matmul 之后乘），不要做"显然等价"的代数重排。
- 若想折 q 省乘法，先在**最大 shape + 最坏 dtype（fp32）**上跑全 case 精度，并检查 matched 的余量；仅当 fp16/bf16 输出或单层结构时再考虑。
- 用 Python replica 与 C++ op 对拍，再与 golden 对拍：replica==op 而 replica!=golden 时，优先怀疑公式路径而不是实现 bug。

## 验证信号

本卡来自 310P L4 会话 3 的 MobileViTAttention 迁移（device 5，CANN 9.0.0）：

- 折 q 版本：case 9 FAIL matched=0.6729、maxabs=1.752e-4、viol=0；case 10 FAIL matched=0.7378、maxabs=1.642e-4、viol=0（来源平台：310p；证据等级：tool_observed）
- 隔离复测同样 FAIL（来源平台：310p；证据等级：tool_observed）
- 折 q 的 attn vs golden：maxabs=2.79e-9；PV 后 o diff=1.24e-5（来源平台：310p；证据等级：tool_observed）
- 改回 matmul 之后乘 scale：case 9/10 PASS、maxabs=0.0（来源平台：310p；证据等级：tool_observed）
- 最终全量 49/49 PASS，全部 maxabs=0.0（来源平台：310p；证据等级：tool_observed）
- 该算子 9-case 性能 geomean 1.03×（来源平台：310p；证据等级：tool_observed）

## 失效边界

- 只对严格 fp32 输出门成立；fp16/bf16 的输出容差更宽（例如 fp16 rel_thr≈9.8e-4），同样的 1e-5 级 o 差异未必挂门。
- 单层 attention 可能容忍折 q：#54 OptimizedFlashAttention 保留折 q 并在其实测 case 上逐位一致（maxabs=0.0）；它不是反例，而是边界条件（层数少、误差不复合）。
- scale 不是 2 的幂时，折 q 在实数域就不等价，任何精度门都不应折。
- 未验证：其他平台/其他 attention 变体（GQA、滑动窗口、softcap）上的同类放大是否成立。
- 未决项（优先）：复现并追到机制层——确认 2.79e-9 的 attn 扰动具体来自 softmax 的哪一步，以及 PV matmul 的 fp16 tie 翻转；当前 tie-flip 放大是推断。

## 坏实践

- 以"0.125 是 2 的幂，折进 q 数学等价"为由做代数重排，不做全 dtype 全 case 精度回归。
- 看到 maxabs 只有 1.75e-4 就认为"误差很小、应该能过"——该 benchmark 的 fp32 门是相对误差 matched≥0.9，26-33% 的元素超过 1.22e-4 就是 FAIL，绝对 maxabs 小不代表过门。
- 用放宽容差/改 golden 来让折 q 通过（测试侧放松）。

## 误诊

- agent 最初怀疑是 qkv 的布局差异：`view({b,p,n,3,heads,hd}) + select` 与 golden 的 `chunk(3,-1) + reshape` 不同。把 C++ 改成 `chunk+reshape` 物化后，case 9/10 的指标**逐位不变**（matched 仍是 0.6729/0.7378），证明布局不是主因；决定性修复是 scale 的位置。
- 中间还一度怀疑 310P matmul 非确定（split-K/atomic），但同一输入两次 matmul 的 maxabs=0.0，排除非确定；随后才定位到折 q 的 2.8e-9 → 1.24e-5 放大链。
