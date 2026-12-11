---
type: "Runbook"
title: "310P conv eager 参考的 fp16 语义四档"
description: "310P conv 族 eager 参考把操作数量化到 fp16 RNE；Conv2D/depthwise 输出 fp32，Conv3D/ConvTranspose2d 额外做 fp16(fp16(Σ)+fp16(bias))。两个非平凡乘数的乘积探针 5 分钟识别；单操作数探针只作预筛。"
tags: [task.debugging, topic.precision, topic.compute.neighborhood.convolution]
status: stable
sources: []
created_at: '2026-11-05T07:33:56Z'
updated_at: '2026-12-07T10:00:00Z'
platforms: ["310p"]
---

# 310P conv eager 参考的 fp16 语义四档

## 现象

310P 上四个 conv 算子在切换到混合容差精度门后同时失败：候选与 eager 对比 `matched_ratio 0.80–0.99`、`max_abs 1e-3–4e-3`，全部 fp32 输出。但把候选与 CPU fp64 golden 一比就分域：**候选 vs fp64 ≈ 1e-7（实现是精确的），eager vs fp64 ≈ 1e-3（参考是 fp16 化的）**。失败方向是“实现太准”，不是“实现不准”。

补充失败面（同平台另一条 310P 轨迹，GCModule，CANN 9.0.0）：首版 kernel 把整个 transform 段（`t_w1 conv → LayerNorm → ReLU → t_w2 conv`）都写成自研实现，其余与 golden 相同。fp32 case 0 `[1,64,5,7]`：`matched=0.976786 maxabs=4.268e-04 pass=False`（fp32 的 atol=1.52587890625e-05，要求 matched≥0.99）；输出幅值 `|ref|max≈5.96`，4.268e-4 约对应 7e-5 的相对误差，远大于 fp32 的 1e-7 量级。同批 fp16 case 1 `[1,32,7,11]`：`matched=1.000000 maxabs=0.000e+00 pass=True`，逐位通过。差异只出现在 fp32 的 conv 段。

## 适用场景

- **工程形态**：310P 上的 AscendC conv/depthwise/conv-transpose 算子，参考实现是 `torch_npu` eager（`nn.Conv2d`/`nn.ConvDepthwise2d`/`nn.Conv3d`/`nn.ConvTranspose2d`）。
- **API 路径**：torch_npu eager conv（参考侧）；AscendC `Cast`/`Adds`/`Axpy`/`Mmad`（候选侧）。
- **验证过的平台与 CANN 版本**：Ascend310P3（DAV_2002 / dav-m200）+ CANN 9.0.0 + torch_npu 2.9。
- **适用粒度**：`operator_family` —— 310P conv 族；不限于某一个算子。
- **路线优先级**：`recommended_fastpath` —— 先做单值探针识别参考的量化档位，再按档位对齐；不要在纯 fp32 实现上继续调 tiling。
- **明确不适用 / 未验证场景**：CPU fp32/fp64 golden（真值不是 fp16-internal）；非 conv 族算子；其它代际的 eager 语义未验证。
- **补充场景（fp32 1×1 conv 替换 vendor）**：Ascend310P3 + CANN 9.0.0 + torch_npu 2.9.0；host 用 `at::conv2d` 与自研 kernel 混合拼接；紧容差 fp32 atol（~1.5e-5）下不要用自研点积替换 vendor conv。

- **补充场景（相邻 op：fp32 adaptive_avg_pool2d）**：Ascend310P3 + CANN 9.0.0 + torch_npu 2.9.0；kernel 直调，复现 torch_npu 的 fp32 池化/均值（`adaptive_avg_pool2d`、`avg_pool2d`、`mean`）；适用粒度 `operator_family`；路线 `recommended_fastpath`。不适用：golden 用 CPU fp64 真值（池化应按 fp32 精确算）；`adaptive_avg_pool1d` 已实测为精确 fp32（见下文边界），不要套用本配方；其他 pooling 变体未验证。

## 根因

310P 的 torch_npu eager conv 在 device 上把操作数按 **fp16 RNE** 量化，再按算子族走不同的累加/输出舍入：

| 参考算子 | 操作数 | 累加 | 输出 |
|---|---|---|---|
| `Conv2D`（dense cube，含 depthwise 1×1） | fp16 RNE | fp32 | **fp32（不额外舍入）** |
| `depthwise conv2d` | fp16 RNE | fp32 | **fp32（不舍入）** |
| `Conv3D` | fp16 RNE | fp32 | **fp16(fp16(Σ)+fp16(bias)) 再写 fp32** |
| `ConvTranspose2d` | fp16 RNE | fp32 | **fp16(fp16(Σ)+fp16(bias)) 再写 fp32** |

判别“输出是否 fp16 舍入”的一行探针：`torch.equal(e.half().float(), e) → True` 即参考内部输出是 fp16 张量（Conv3D/ConvTranspose2d 已逐例验证为 True；Conv2D/depthwise 不加输出 H2 即可过门，未逐例打印该探针）。

H2 模型（Conv3D/ConvTranspose2d 的精确复现）：

```
s   = Σ_taps Q16(x)·Q16(w)        # fp32 累加（cube L0C）
out = Q16( Q16(s) + Q16(bias) )   # 再转回 fp32 存储
```

注意中间那次 `Q16(s)` 不可省：只做 `Q16(s+bias)`（H1 模型）在 Conv3D 上只有 0.989–0.995 matched；H2 是 1.000。bias 也必须先 Q16 再相加。

### 补充边界：fp32 1×1 conv 的累加序不可复现

H2 模型描述的是 eager conv 的**输出档位**（Conv3D/ConvTranspose2d 的 fp16 输出舍入）；它不等于「vendor conv 的累加序可逐位复现」。另一条 310P 轨迹对 GCModule 的 1×1 conv 做三方对拍：自研 kernel 离 CPU fp64 只有 1e-7~2e-7，而 torch 设备侧 fp32 conv 离 fp64 有 5.071e-4~1.016e-3；`allow_hf32` True/False 输出逐位相同（`False vs True: 0.0`，两者 vs exact 均 7.455e-4）；把操作数按 fp16 RNE 量化、fp32 累加仿真后仍有 4.575e-4 残差（`rne10 products re-rounded` 4.520e-4，`trunc10` 1.994e-3，`fp16 accumulate` 1.953e-3，`bf16` 6.652e-3）。即 vendor 1×1 conv 使用一个固定的、非 fp32、也非简单 fp16 仿真的内部精度/累加序；任何自研 conv 都会在近零输出元素上放大这 ~7e-4 的差异，紧容差 fp32 atol 无法通过。该结论与 H2 不冲突：H2 用于对齐 eager 参考的 fp16 输出域；本边界说明 fp32 输出 conv 的累加序不可复现，应保留 vendor。

## 补充实例：fp32 adaptive_avg_pool2d 内部先舍入到 fp16（相邻 op）

### 现象

`55_OutlookAttention` 在修完 head 块布局、softmax 行距、pooled dtype 后，k=1 的 case 已经过，但所有 k>1（overlap fold）的 case 仍有约 1e-3~1e-2 的相对误差，fp32 门卡在 cap 上：

```text
case 28 FAIL matched=0.5265 maxabs=3.479e-03 MERE=1.215e-03 viol=24307
case 42 FAIL matched=0.9404 maxabs=1.887e+01 MERE=3.852e-03 viol=253478
case 44 FAIL matched=0.6317 maxabs=2.033e-03 MERE=8.683e-04 viol=2286
```

逐段对拍（case 28，fp32）显示误差链：`pooled max 1.9e-3 mean 2.1e-4`（主误差源）→ `logits` 跟随 → `attn` 1.7e-4 正常 → `final max 3.2e-3`。把 golden 的 pooled 值拿出来看，发现它们**恰好是 fp16 可表示的**（例如 `0.93212890625`、`-2.193359375`）。用 Python 验证：

```python
adaptive_avg_pool2d(x.half().float(), 1)  # 先把输入舍入到 fp16，再按 fp32 池化
```

与 vendor 的 pooled **逐位相同（max 0.0）**。

### 根因

310P 的 torch_npu 在 fp32 池化时，内部仍走 **fp16 操作数 + fp32 累加** 的路径：先把每个输入元素舍入到 fp16，再按 fp32 累加/求平均，最后输出 fp32。这不是“池化公式错”，而是 vendor 的默认数值语义。k=1 时不涉及重叠 patch 的多次累加，误差不易触发 cap；k>1 时池化误差经 softmax/fold 放大，最终超过 fp32 门。

### 解决配方

在 `ol_pool` 的每个输入行加载后，做一次 `Cast(float→half→float)` 往返，再参与累加（verbatim）：

```cpp
if (cnt == 0) {
    DataCopy(acc_, xGM_[off], dp);
    Mte2ToV();
    // vendor's fp32 pooling is fp16-internal: round the input
    // to fp16 first (verified bit-exact vs the reference)
    Cast(hU_, acc_, RoundMode::CAST_NONE, static_cast<int32_t>(c_));
    Cast(acc_, hU_, RoundMode::CAST_NONE, static_cast<int32_t>(c_));
    PipeBarrier<PIPE_ALL>;
} else {
    DataCopy(tmp_, xGM_[off], dp);
    Mte2ToV();
    Cast(hU_, tmp_, RoundMode::CAST_NONE, static_cast<int32_t>(c_));
    Cast(tmp_, hU_, RoundMode::CAST_NONE, static_cast<int32_t>(c_));
    PipeBarrier<PIPE_ALL>;
    Add(acc_, acc_, tmp_, static_cast<int32_t>(c_));
    PipeBarrier<PIPE_ALL>;
}
```

要点：

- 两个分支（第一行/累加行）都要 Cast，不能只改一个；
- `hU_` 是 half 临时缓冲，大小 ≥ `c_`；
- 累加仍在 fp32（`acc_` 是 float），与 vendor 的“fp16 输入 + fp32 累加”一致；
- 对 fp16 输入，这个 Cast 是恒等；对 bf16 输入，golden 在 fp32 计算，池化仍按 fp16 舍入，所以同样适用。

### 设计决策

- 选择在 kernel 内做 Cast 往返，而不是在 host 侧把 x 转 half 再传：host 转 half 会改变整个算子的输入语义，且多一次 GM 往返；只在 pool 的累加前量化，影响面最小。
- 选择“每行加载后立即 Cast”而不是“先 fp32 累加最后再 Cast”：vendor 是每行输入先舍入，再 fp32 累加；最后再 Cast 是“fp32 和再舍入”，两者不同（本轨迹验证过最后 Cast 更差）。
- 保留 fp32 累加：vendor 的累加是 fp32；把累加也降 fp16 会更差。
- 没有把同一配方套到 fold：给 `ol_fold` 加 fp16 舍入会让 case 28/42/43 明显变差，已回退。

### 与 pool1d 的边界（batch3 c17 probe）

同一批 310P 探针（`probe_tol.py`）显示 `adaptive_avg_pool1d 31->17 dev vs cpu: ok=True matched=1.0000 maxabs=2.38e-07 MERE=2.17e-08 viol=0`——**adaptive_avg_pool1d 在该形状上是精确 fp32**，不能把 pool2d 的 fp16 内部语义套到 pool1d。谱系按维度/算子分开验证：本次只对 `adaptive_avg_pool2d`（含 avg_pool2d 的 s>1 路径由同一 kernel 处理）验证了“输入先舍入 fp16、再 fp32 累加”；max pool、全局 mean、pool1d、pool3d 均未验证，不得无差别外推。

## 判别方法

**乘积探针（首选，5 分钟出结论）**：构造 `nn.Conv2d/Conv3d/ConvTranspose2d(1,1,k,bias=False)`（若用默认构造，先显式 `bias.zero_()`；默认 bias 会叠加到输出），权重只留一个 tap = `w_val`、输入单点脉冲 = `v_val`，**两个值都取非平凡值**（不要用 1/0；例如 `w_val=0.123456789`、`v_val=0.30000001`），输出就是两个操作数量化后的乘积。与以下模型对表：

- `Q16(v)·Q16(w)`：两个操作数都 fp16 RNE；
- `Q16(v·w)`：只量化输出（操作数不量化）；
- `v·Q16(w)` 或 `Q16(v)·w`：只量化一个操作数；
- 同形的 RTZ/bf16/m10/m13 版本。

只有两个乘数都非平凡时，上述模型才给出可区分的预测；单操作数（另一个乘数为 1）探针无法区分“操作数量化”与“只量化输出”，只能作快速预筛（排除 RTZ/bf16/13bit），不能单独证明两个操作数都被量化。

**单操作数预探针（辅助）**：权重只留一个 tap = `w_val`、输入全 1（或反之：输入单点脉冲 = `v_val`、权重 = 1），输出是**一个操作数**的量化结果，直接对表。2026-10-31 实测 310P：权重与输入分别落在 fp16 RNE（0.123456789→0.12347412、0.30000001→0.30004883；RTZ/bf16/13bit 对不上）。这些是单操作数预探针结果，**不是两操作数判据**；本卡的两操作数量化确认由 H2 模型 9/9 matched≈1.00000 承担（8 例 1.00000、case 0 为 0.99997；只有两个操作数都 Q16 才能逐位命中）。

**输出档位探针**：`torch.equal(e.half().float(), e)`；再与 H1/H2 两个模型逐 case 对照，取 matched=1.0 的那个。

### 补充判别（fp32 1×1 conv）：三方对拍 + 内部精度仿真 + allow_hf32 A/B

先做三方对拍：**自研 kernel vs torch 设备侧 fp32 vs CPU fp64**。判别规则：

- 若 kernel 贴近 fp64（~1e-7），而 torch 设备 fp32 远离 fp64（~1e-3），则差异来自厂商 conv，不是 kernel 的算术 bug；
- 再测试常见的内部精度模型（fp16 操作数 RNE、截断、fp16 累加、bf16 操作数）是否能把 torch 拉回 fp64；
- 最后切换 `torch.npu.conv.allow_hf32` True/False，确认该开关是否影响输出。

完整的 probe 脚本（可执行）：

```python
# gc_probe2.py：kernel vs torch vs fp64 三方对拍
import sys, torch, torch_npu
import torch.nn.functional as F
sys.path.insert(0, "/home/<user>/ported_ops/310P/L4/48_GCModule")
import gc_kernel
op = torch.ops.npu.gc_transform_probe
torch.manual_seed(0)
dev="npu:0"
c=16; cr=16; b=2
ctx=torch.randn(b,c,device=dev)
I=torch.eye(c,device=dev)
W1=torch.randn(cr,c,device=dev)*0.2
b1=torch.zeros(cr,device=dev)
lnw=torch.ones(cr,device=dev); lnb=torch.zeros(cr,device=dev)
W2=torch.randn(c,cr,device=dev)*0.2
b2=torch.zeros(c,device=dev)

def torch_ref(ctx,W1,b1,W2,b2,fp64=False):
    if fp64:
        ctx=ctx.double().cpu(); W1=W1.double().cpu(); b1=b1.double().cpu(); W2=W2.double().cpu(); b2=b2.double().cpu()
        y1=ctx@W1.T+b1
        mu=y1.mean(-1,keepdim=True); var=y1.var(-1,unbiased=False,keepdim=True)
        y=F.relu((y1-mu)/torch.sqrt(var+1e-5))
        return (y@W2.T+b2).float()
    y1=F.conv2d(ctx.unsqueeze(-1).unsqueeze(-1), W1.view(cr,c,1,1), b1)
    y=F.layer_norm(y1,y1.shape[1:],lnw.view(cr,1,1),lnb.view(cr,1,1))
    y=F.relu(y)
    return F.conv2d(y,W2.view(c,cr,1,1),b2).view(b,c)

def case(name,W1_,W2_):
    k=op(ctx,W1_,b1,lnw,lnb,W2_,b2,0)
    t=torch_ref(ctx,W1_,b1,W2_,b2)
    f=torch_ref(ctx,W1_,b1,W2_,b2,fp64=True)
    print(f"{name}: kernel-vs-torch {float((k-t).abs().max()):.3e}  torch-vs-fp64 {float((t-f).abs().max()):.3e}  kernel-vs-fp64 {float((k-f).abs().max()):.3e}")
case("W1=I W2=I", I, I)
case("W1=rand W2=I", W1, I)
case("W1=rand W2=rand", W1, W2)
case("W1=I W2=rand", I, W2)
```

```python
# gc_sem2.py：内部精度模型仿真
import torch, torch_npu, torch.nn.functional as F
torch.manual_seed(0); dev="npu:0"
cr,c,b=16,16,2
ctx=torch.randn(b,c,device=dev)
W1=torch.randn(cr,c,device=dev)*0.2; b1=torch.zeros(cr,device=dev)
y1t=F.conv2d(ctx.unsqueeze(-1).unsqueeze(-1), W1.view(cr,c,1,1), b1).view(b,cr).double().cpu()
ctxc=ctx.cpu(); W1c=W1.cpu()
def rne10(x): return x.half().float().double()
def trunc10(x):
    xi=x.float().view(torch.int32) & (~((1<<13)-1) & 0xFFFFFFFF)
    return xi.view(torch.float32).double()
def err(name,y): print(f"{name:38s}: maxabs={float((y1t-y).abs().max()):.3e}")
def mm(a,w): return torch.einsum('bc,rc->br',a,w)
err("rne10 both + fp32 acc", mm(rne10(ctxc),rne10(W1c)))
err("trunc10 both + fp32 acc", mm(trunc10(ctxc),trunc10(W1c)))
p=(rne10(ctxc)[:,None,:]*rne10(W1c)[None,:,:])
err("rne10 products (fp32 acc)", p.sum(-1))
err("rne10 products re-rounded", rne10(p.float()).sum(-1))
acc=torch.zeros(b,cr,dtype=torch.float64)
for k in range(c):
    acc=(acc+p[:,:,k]).float().half().float().double()
err("fp16 accumulate, rne10 inputs", acc)
err("bf16 both", mm(ctxc.bfloat16().float().double(), W1c.bfloat16().float().double()))
print("|y1| max", float(y1t.abs().max()))
```

```python
# gc_sem3.py：allow_hf32 开关
import torch, torch_npu, torch.nn.functional as F
torch.manual_seed(0); dev="npu:0"
cr,c,b=16,16,2
ctx=torch.randn(b,c,device=dev); W1=torch.randn(cr,c,device=dev)*0.2; b1=torch.zeros(cr,device=dev)
def conv():
    return F.conv2d(ctx.unsqueeze(-1).unsqueeze(-1), W1.view(cr,c,1,1), b1).view(b,cr)
torch.npu.conv.allow_hf32 = False
y_false = conv().double().cpu()
torch.npu.conv.allow_hf32 = True
y_true = conv().double().cpu()
x=ctx.double().cpu(); w=W1.double().cpu()
ref_exact = x@w.T
ref_rne = ctx.half().float().double().cpu()@W1.half().float().double().cpu().T
print("hf32=False vs exact :", float((y_false-ref_exact).abs().max()))
print("hf32=True  vs exact :", float((y_true-ref_exact).abs().max()))
print("False vs True       :", float((y_false-y_true).abs().max()))
print("False vs rne10      :", float((y_false-ref_rne).abs().max()))
print("True  vs rne10      :", float((y_true-ref_rne).abs().max()))
```

原始观测（310P，device 1）：

```
W1=I W2=I: kernel-vs-torch 6.014e-04  torch-vs-fp64 6.014e-04  kernel-vs-fp64 1.192e-07
W1=rand W2=I: kernel-vs-torch 1.016e-03  torch-vs-fp64 1.016e-03  kernel-vs-fp64 2.384e-07
W1=rand W2=rand: kernel-vs-torch 5.071e-04  torch-vs-fp64 5.071e-04  kernel-vs-fp64 2.207e-07
W1=I W2=rand: kernel-vs-torch 5.265e-04  torch-vs-fp64 5.264e-04  kernel-vs-fp64 5.960e-08
```

```
fp64 exact            : torch-vs-fp64 maxabs=7.455e-04
fp64 ctx16*W16        : torch-vs-fp64 maxabs=4.574e-04
fp64 ctx16 only       : torch-vs-fp64 maxabs=5.405e-04
fp64 W16 only         : torch-vs-fp64 maxabs=5.830e-04
rne10 both + fp32 acc : maxabs=4.575e-04
trunc10 both + fp32 acc: maxabs=1.994e-03
rne10 products (fp32 acc): maxabs=4.575e-04
rne10 products re-rounded: maxabs=4.520e-04
fp16 accumulate, rne10 inputs: maxabs=1.953e-03
bf16 both             : maxabs=6.652e-03
|y1| max 1.708984375
```

```
hf32=False vs exact : 0.0007455348968505859
hf32=True  vs exact : 0.0007455348968505859
False vs True       : 0.0
False vs rne10      : 0.00045740604400634766
True  vs rne10      : 0.00045740604400634766
```

判别：kernel 离 fp64 只有 1e-7~2e-7，说明自研算术本身正确；torch 设备 fp32 conv 离 fp64 有 7.5e-4，且 `allow_hf32` True/False 输出逐位相同、对 fp16 操作数仿真仍有 4.6e-4 残差，说明厂商 conv 使用了一个固定的、非 fp32、也非简单 fp16 仿真的内部精度。任何自研 conv 都会在近零输出元素上放大这 ~7e-4 的差异，fp32 的 atol 1.53e-5 无法通过。

## 解决配方

### 候选侧：fp32 lane 的 fp16 往返

**Before**：窗口和权重按 fp32 直接参与 Axpy（taps 直接读 `winW_`）：

```cpp
                TC taps[MAX_TAPS];
                for (int64_t t = 0; t < KK_; ++t) {
                    taps[t] = static_cast<TC>(
                        winW_[cl * WKA_ + hW].GetValue(static_cast<uint32_t>(t)));
                }
```

**After**：在 A 相屏障后对输入窗/权重窗做 fp32→fp16(RNE)→fp32 往返，taps 改从 half 缓冲读取：

```cpp
    static constexpr bool QUANT_F16 = std::is_same_v<T, float> && std::is_same_v<TC, float>;

            if constexpr (QUANT_F16) {
                // eager-parity：输入窗 fp32→fp16(RNE)→fp32（V 管道内序）；权重窗整带
                // 一次量化；V→S 交叉由末尾 PIPE_ALL 保证（taps 标量读）。
                AscendC::Cast(qh_, winTab_, AscendC::RoundMode::CAST_NONE,
                              static_cast<uint32_t>(CB_ * ROWS_ * WINLEN_));
                AscendC::Cast(winTab_, qh_, AscendC::RoundMode::CAST_NONE,
                              static_cast<uint32_t>(CB_ * ROWS_ * WINLEN_));
                AscendC::Cast(qhW_, winW_, AscendC::RoundMode::CAST_NONE,
                              static_cast<uint32_t>(cCnt * WKA_));
                AscendC::PipeBarrier<PIPE_ALL>();  // V -> S（taps 标量读）
            }
```

`CAST_NONE` 即 RNE，等价 torch `.half()`；fp32→fp16→fp32 往返把输入窗/权重窗量化到参考的操作数域。权重标量从 half 缓冲 `GetValue` 后 `static_cast<float>` 精确扩展；V→S 之间必须 `PipeBarrier<PIPE_ALL>`。

### Conv3D/ConvTranspose2d：H2 epilogue

```cpp
                        // bias 仍逐行 fp16 Adds（系数不同）。逐元素语义与逐行版完全一致。
                        Cast(tileH, tile, RoundMode::CAST_NONE, nM);
                        // ...
                                Adds(tileH[coIn * M], tileH[coIn * M], bvH,
                                     static_cast<int32_t>(M));
                        // ...
                        Cast(tile, tileH, RoundMode::CAST_NONE, nM);
```

ConvTranspose2d 的同一形态：

```cpp
                    Cast(rowHalf_, planeT, RoundMode::CAST_NONE, nAll);
                    // ...
                        const half bcoH = biasHalf_.GetValue(coG);
                        Adds(rowHalf_[co * chunkMax], rowHalf_[co * chunkMax], bcoH,
                             static_cast<int32_t>(chunkMax));
                    // ...
                    Cast(planeT, rowHalf_, RoundMode::CAST_NONE, nAll);
```

bias 窗先整块 `Cast` 到 half（`biasHalf_` / `biasH`），再在半精度做 `Adds`，最后 `Cast` 回 fp32。flush 路径不需要额外改（bias 在 gemm 内已加）。

### host UB 预算

新增 half 缓冲计入 `perBand`/`ubNeed` 同形公式，防两检不一致。

### 补充配方：fp32 1×1 conv 保留 vendor，自研只做 elementwise

- 保持 golden 中所有 conv 走 vendor `at::conv2d`（与 golden 同一条算子/同一精度）；
- 自研 kernel 只承担 golden 中同样是纯 fp32 的 elementwise 段（LayerNorm、ReLU、softmax 等），这些段可以与 torch 逐位一致；
- 不要尝试用 fp16 操作数、截断、fp16 累加或 bf16 仿真来“复现”厂商 conv。

GCModule 的最终划分：pooling conv、bmm、`t_w1` conv、`t_w2` conv、residual add 全部 vendor；自研只保留 `LayerNorm + ReLU` 一个融合 kernel。改完后 GCModule 全量精度 50/50。

## 设计决策

- **为什么在 V 管道内做往返**：`Cast(CAST_NONE)` 是 RNE，与 torch `.half()` 一致；一次 V 往返的代价小于把整个 kernel 改成 half 计算，也避免 half 累加的溢出/舍入链。
- **为什么 bias 也要 Q16**：H2 模型的 `Q16(s)+Q16(bias)` 是逐项舍入；只把 bias 留 fp32 会在 0.1 量级上差 1 ulp，matched 从 1.0 掉到 0.99。
- **为什么 Conv2D/depthwise 不做输出 H2**：它们的参考输出是 fp32，不做额外舍入；给它们加 H2 会引入 ~1e-3 的偏差。
- **当前方案路线档位**：`recommended_fastpath`（先探针、再对齐）。
- **补充（GCModule）**：选择「保留 vendor conv + 只融合 elementwise」而不是继续调自研 conv 的舍入，因为 probe 已证明厂商内部精度模型不可复现；放弃「用 fp16 操作数 + fp32 累加仿真」（仍差 4.57e-4）；放弃「切 `allow_hf32=False` 期望得到真 fp32」（True/False 逐位相同，该开关对 1×1 conv 路径无效）。

## 系统信息

- 目标平台：Ascend310P3（DAV_2002 / dav-m200），CANN 9.0.0，torch_npu 2.9。
- 相关文件：`op_kernel/conv_standard_3d_v6_gemm.cpp`（H2 epilogue）、`op_kernel/conv_transpose2d.cpp`（H2 epilogue）、`op_kernel/conv_depthwise2d.cpp`（R4 的 QUANT_F16 补丁；V5 同形实现见 depthwise 战役记录）。
- 探针：单值 conv + `torch.equal(e.half().float(), e)` + H1/H2 模型对照。
- 补充（GCModule）：Ascend310P3（dav-m200），CANN 9.0.0，torch_npu 2.9.0，device 1；`48_GCModule/op_kernel/gc_transform.cpp`（首版自研 transform；后改为 `GcLnRelu`）、`48_GCModule/op_host/gc_module.cpp`（最终 conv 走 `at::conv2d`，LN+ReLU 走自研）；probe 脚本 `/tmp/gc_probe2.py`、`/tmp/gc_sem2.py`、`/tmp/gc_sem3.py`（本卡内联）。

## 完整代码

上文的 Before/After 是同一修复补丁的两个 hunk（After 含 `QUANT_F16` 常量声明与量化块，逐字摘录）；H2 epilogue 是 causal unit 摘录（省略号处为未改动上下文）。单值探针是自包含的 torch 代码，按“一个 tap = w_val / 输入全 1”构造即可。

## 性能影响

同一算子内部相对代价（310P，标准 `msprof quick` kernel 级 `Task_Duration`）：

- fp16 往返 + H2 epilogue 的额外 Cast/Adds 约 **3–5%**（相对纯 fp32 lane）；换来精度门从“系统性 FAIL”到 50/50 或 60/60。
- 参照路线：纯 fp32 lane（不量化）；来源平台：310P。

## 预防

- 310P conv 族任务开局先跑单值探针 + `torch.equal(e.half().float(), e)`；不要假设参考是精确 fp32。
- Conv2D/depthwise 与 Conv3D/ConvTranspose2d 的输出档位不同，不要一刀切加 H2。
- bias 必须与卷积和分别 Q16 后再相加；H1 不够。
- 候选侧权重/输入都要过 fp16；只量化权重会得到“部分 case 对、部分错”的指纹。
- 迁移含 conv 的 fp32 算子时，先用三方对拍确认差异来自哪一段，再决定是否替换 vendor 算子。
- 不要假设 `torch.npu.conv.allow_hf32=False` 对所有 conv 路径生效；1×1 conv 可能走 matmul 路径，另有开关。
- 判断“自研是否更准”要看 kernel-vs-fp64，而不是只看 kernel-vs-torch；后者包含厂商误差。
- 精度容差很紧（atol ~1e-5）时，任何替换 vendor conv 的方案都要先在近零输出元素上验证 matched_ratio。

- 在 310P 上复现 vendor 的 fp32 pool/mean 前，先测“输入先舍入到 fp16 再 fp32 累加”是否与 vendor 逐位一致；这是 vendor 的常见语义。
- 不要假设“fp32 输入 = fp32 计算”；310P 的很多 fp32 算子内部是 fp16 操作数。
- 对 k>1 的重叠 patch 场景，pool 的误差会被放大；优先对齐 pool。
- pool 的语义按维度/算子分别验证：`adaptive_avg_pool2d` 是 fp16 输入语义，`adaptive_avg_pool1d` 的 probe 是精确 fp32；不要把一维结论外推到二维或反之。

## 验证信号

来源：310P conv 精度修复轮的同一条开发轨迹（单条轨迹、单次上板；证据等级 tool_observed/artifact_verified）。

- 单操作数预探针（辅助；不能单独区分操作数量化与只量化输出）：权重与输入分别落在 fp16 RNE（0.123456789→0.12347412、0.30000001→0.30004883；RTZ/bf16/13bit 对不上）；两操作数量化确认由下条 H2 模型的 9/9 逐位命中承担。（来源平台：310P；证据等级：tool_observed）
- 纯 fp32 候选 vs fp64 ≈ 1e-7，eager vs fp64 ≈ 1.48e-3；fp16 操作数 + fp32 累加 vs eager ≈ 4.8e-7。（来源平台：310P；证据等级：tool_observed）
- H2 模型在 Conv3D 的全部失败 case（9/9）上 matched≈1.00000（8 个探针 case 为 1.00000、case 0 为 0.99997；最终报告按 1.00000 记）；ConvTranspose2d 同样逐位命中；四算子修复后精度：Conv2D 50/50、Conv3D 60/60、depthwise 50/50、ConvTranspose2d 50/50（各自测试集）。（来源平台：310P；证据等级：artifact_verified）

同平台 GCModule fp32 1×1 conv 补充（另一条独立轨迹）：

- fp32 case 0 `[1,64,5,7]`：`matched=0.976786 maxabs=4.268e-04 pass=False`；同批 fp16 case 1 `matched=1.000000 maxabs=0.000e+00`（来源平台：310p；证据等级：tool_observed）。
- probe：`kernel-vs-fp64` 为 `1.192e-07`/`2.207e-07`/`2.384e-07`/`5.960e-08`，而 `torch-vs-fp64` 为 `5.071e-04`~`1.016e-03`（来源平台：310p；证据等级：tool_observed）。
- 内部精度仿真：`rne10 both` 4.575e-04、`trunc10 both` 1.994e-03、`fp16 accumulate` 1.953e-03、`bf16 both` 6.652e-03；`hf32=False vs exact` 与 `hf32=True vs exact` 均为 7.455e-04，`False vs True` 为 0.0（来源平台：310p；证据等级：tool_observed）。
- 改为 vendor conv + 自研 LN+ReLU 后，GCModule 全量精度 50/50（来源平台：310p；证据等级：tool_observed）。

310P/CANN 9.0.0 adaptive_avg_pool2d 补充（另一条独立轨迹）：

- Python 验证：`adaptive_avg_pool2d(fp16(x))` == vendor pooled，`maxdiff 0.0`；直接 fp32 池化与 vendor 差 1.9e-3（来源平台：310p；证据等级：tool_observed）。
- before：`pooled max 1.9e-3 mean 2.1e-4`；`final max 3.2e-3 mean 3.2e-4`；case 28 `matched 0.5265 maxabs 3.479e-03 MERE 1.215e-03 viol 24307`（来源平台：310p；证据等级：tool_observed）。
- after：`pooled max=0.000e+00 mean=0.000e+00`；`final max 9.8e-4 mean 2.4e-6`（mean 降低约 130 倍）；case 28 从 FAIL 变为 PASS（来源平台：310p；证据等级：tool_observed）。
- 全量最终 47/50，剩余 case 28（viol 1）、43（viol 21）、42（间歇 race）为 cap/race 残差（来源平台：310p；证据等级：tool_observed）。
- pool1d 边界：`adaptive_avg_pool1d 31->17 dev vs cpu: ok=True matched=1.0000 maxabs=2.38e-07 MERE=2.17e-08 viol=0`（精确 fp32）（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- **CPU fp32/fp64 golden**：本卡只适用于 device eager 参考；CPU 真值不做 fp16 量化，套用会引入 ~1e-3 偏差。
- **C==1 depthwise 的 FRACTAL_Z**：torch_npu 会把 `(1,1,K,K)` 权重转成 FRACTAL_Z，裸指针 kernel 只读到 `w[0]`；这是另一个独立硬 bug（clone 物化/`npu_format_cast`），不要与本卡的 fp16 语义混为一谈。
- **bf16/fp8 输入**：本卡只验证 fp32/fp16 路径；bf16 的舍入档位不同，未验证。
- **探针构造**：单操作数/含 1 的探针不能区分“操作数量化”与“只量化输出”；默认 bias 未关闭会叠加到输出。两操作数量化的确认以 H2 模型逐位命中为准。
- **其它代际**：只验证 310P；其它代际的 eager conv 语义不同（未验证，推断不可迁移）。
- **未决项**：C==1 FRACTAL_Z 的完整触发条件（仅 C==1？K 任意？）与缓存安全写法未在本卡展开；见后续卡。
- **补充边界（GCModule 轨迹）**：上述数值结论是 310P/dav-m200 上 1×1 conv 的实测；3×3、大 kernel、其他 shape 未验证。厂商 conv 的确切内部精度模型未确定：不是纯 fp32、不是 RNE10、不是 trunc10、不是 fp16 累加、不是 bf16。未决项（优先）：复现并追到厂商 conv 的舍入/累加机制，确认是否存在可配置的精确模式。推断可迁移：其他 dav-m200（310P 系列）平台可能具有相同行为，未验证。若任务允许 bf16 级容差，自研 conv 可能可用；未验证。

- **adaptive_avg_pool2d 补充边界**：只覆盖 310P 的 vendor fp32 pool/mean 语义；如果 golden 用 CPU fp64 真值，应该按 fp32 精确算，不应做 fp16 舍入。只验证了 `adaptive_avg_pool2d`（含 avg_pool2d 的 s>1 路径由同一 kernel 处理）；max pool、全局 mean、pool1d、pool3d 未验证。
- **pool1d 反例**：batch3 c17 的 probe 显示 `adaptive_avg_pool1d` 在该形状上是精确 fp32（maxabs 2.38e-07），不要套用 pool2d 的 Cast 往返；先 probe 再决定。
- fold 的“fp16 内部累加”假设被本轨迹否定：给 `ol_fold` 加 fp16 舍入会让 case 28/42/43 明显变差，已回退；不要把这套语义套到 fold。
- 未决项：验证 `avg_pool2d` 的 s>1 路径是否同样“输入先舍入 fp16，再 fp32 累加”；验证 bf16 输入在 golden 走 fp32 计算时 pool 是否仍按 fp16 舍入（case 23 bf16 修复后通过，支持这一点，但未单独做 Python 验证）。
- conv 与 matmul 共享同一平台事实：310P 的 fp32 conv/matmul 都按 fp16 操作数 + fp32 累加执行；机制与逐位复现路线见 [310P fp32 matmul 卡](310p_fp32_matmul_fp16_internal_bare_mmad_bit_exact.md)。

## 坏实践

- 把 eager 当精确 fp32，继续用 CPU fp64 做绑定参考；结果是“实现越准越失败”。
- 只给 Conv3D/ConvTranspose2d 加 H2，忘了 Conv2D/depthwise 的输出是 fp32；或者反过来。
- 只量化权重、不量化输入；指纹是部分 case 对、部分错。
- 用 H1（`Q16(s+bias)`）代替 H2；matched 停在 0.989–0.995。
- 用“另一个乘数为 1”的单操作数探针就宣布两个操作数都被量化；它无法区分操作数量化与只量化输出，且默认 bias 会干扰。必须用两个非平凡乘数 + `bias=False`/零 bias。
- 把“自研 kernel 与 fp64 一致”当成“自研更好、应该替换 vendor”；在 golden 本身不是真 fp32 时，越准反而越容易在紧容差下挂 matched_ratio。
- 只信 `allow_hf32=False` 的注释，不做 True/False 的 A/B 实测。
- 在没有 probe 的情况下直接改 kernel 的舍入策略，把厂商误差误判成自己的 bug。

- 用 fp32 精确池化去对 device golden，然后认为“我的实现更准所以应该过”。
- 只在 pool 的最后输出做 Cast，而不是每个输入行先 Cast；或把 fold 也按 fp16 内部累加处理（本轨迹验证会变差）。
- 把 pool2d 的 fp16 输入语义无差别外推到 pool1d/pool3d/max pool/全局 mean。

## 误诊

- 第一轮把 1e-3 的差归因为“cube 累加顺序”或“tiling 不对”，试了多种 K 分块；单值探针显示参考本身就是 fp16 化的。
- 第二轮只做了输入/权重的 fp16，输出仍是 fp32；Conv2D/depthwise 过了，Conv3D/ConvTranspose2d 仍差；`torch.equal(e.half().float(), e)` 才把输出档位分离出来。
- GCModule 轨迹最初怀疑 LayerNorm 的 mean/var 算法（Welford vs 两遍）差异；probe 显示 kernel 与 fp64 一致，差异在 conv。
- 曾认为“fp16 操作数 + fp32 累加”能复现厂商 conv；实测仍差 4.57e-4，且 `allow_hf32` 切换无影响。

- 误诊为“fold 的累加顺序/精度”：给 fold 加 fp16 舍入后 case 28/42/43 反而更差，已回退。
- 误诊为“softmax 的误差传播”：attn 的 maxdiff 只有 1.7e-4，pooled 是 1.9e-3，主误差在 pool。
- 误诊为“pool 的 bin 公式错”：Python 用 torch 自己的 adaptive_avg_pool2d 加 fp16 输入就与 vendor 逐位一致，bin 公式是对的。
