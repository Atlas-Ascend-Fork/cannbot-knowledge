---
type: "Runbook"
title: "benchmark 权重 key 含 device — 须原 key 重建"
description: 冻结 benchmark 用 hash(key) 播种权重且 key 含 device/dtype；CPU 裁决参考必须在同进程用 NPU key 重建同一组权重，否则 fp16/bf16 拿错滤波器。补充实例：权重 key 取 cast 后 dtype — fp16/bf16 拿错滤波器；CPU 参考须复刻 golden 的 device 键权重流
tags: [task.debugging, task.migration, topic.precision, topic.implementation.debugging]
status: stable
sources: []
created_at: '2026-12-07T03:05:31Z'
updated_at: '2026-12-07T03:05:31Z'
platforms: [310p]
---

# benchmark 权重 key 含 device — 须原 key 重建

## 现象

HaloAttention 的 bf16 精度改用 CPU dtype-faithful literal 后，输出仍然完全对不上：与 CPU 参考的 `maxdiff=0.390625`、`MERE=14.658`（CPU 参考幅值约 0.1–0.3，差异是 O(1) 级）。同一轮里 fp16/fp32 的设备 golden 对比却是逐位一致，所以问题只出在"bf16 参考是怎么建的"。

排查过程：
1. 先怀疑 CPU literal 的权重与候选不一致。打印候选 cache 里的 `to_out.weight` 与 CPU 参考用的权重：`weight eq False`。
2. 进一步发现：给 CPU 参考的 `_cache` 注入"候选权重"后，参考结果**完全不变**（`ref vs ref2（注入权重后的两次参考输出）= 0.0`）——说明注入根本没生效，参考用的是它自己按 CPU key 现建的权重。
3. 根因在 benchmark 的权重缓存键：`key = (dim, block_size, halo_size, dim_head, heads, x.device, x.dtype)`，权重用 `torch.manual_seed(hash(key) & 0xFFFFFFFF)` 播种。**device 与 dtype 都在 key 里**（`50_HaloAttention.py` 第 23–33 行，verbatim）：

```python
        key = (dim, block_size, halo_size, dim_head, heads, x.device, x.dtype)
        if key not in self._cache:
            rng_state = torch.get_rng_state()
            torch.manual_seed(hash(key) & 0xFFFFFFFF)
            inner_dim = dim_head * heads
            self._cache[key] = (
                nn.Linear(dim, inner_dim, bias=False).to(device=x.device, dtype=x.dtype),
                nn.Linear(dim, inner_dim * 2, bias=False).to(device=x.device, dtype=x.dtype),
                nn.Linear(inner_dim, dim).to(device=x.device, dtype=x.dtype)
            )
            torch.set_rng_state(rng_state)
```

所以：设备 golden（bf16，`x.device=npu`）用的权重种子是 `hash((..., npu, bf16))`；而 CPU literal 若用 `(..., cpu, bf16)` 或从 fp16-key 的 cache 克隆，拿到的是**另一组随机滤波器**。fp32 例因为两边 key 的 dtype/device 恰好同类、或差异不敏感而看起来正常，极具迷惑性。

附带实测：含 `torch.device`/`torch.dtype` 的元组，其 `hash()` 在**不同进程间不稳定**（同一元组两次进程分别为 `3313445544703132367` 与 `-4689818455801597498`），因此权重值不可跨进程搬运，必须在**同一进程内**用同一 key 重建。

## 适用场景

- 工程形态：B 类小算子拼接迁移的 bf16/CPU 参考裁决。
- API 路径：冻结 `Model.forward` 的权重 cache（`torch.manual_seed(hash(key) & 0xFFFFFFFF)` + `nn.Linear(...).to(device,dtype)`）。
- 验证过的平台与版本：**310p**（Ascend310P3，dav-m200）+ CANN 9.0.0 / torch 2.9.0+cpu / torch_npu 2.9.0.post2。
- 适用粒度：`operator_family`（所有"权重由 hash(含 device/dtype 的 key) 播种"的 benchmark/golden 适用）。
- 路线优先级：`recommended_fastpath`——CPU literal 在**同进程**用 NPU key 重建权重。
- 明确不适用/未验证场景：seed key 不含 device/dtype 的 golden 不需要此处理（本次迁移会话的 PSA 的 `seed_key=(channel,reduction,S)` 就不含 device/dtype，CPU/设备权重天然一致）；跨进程预计算权重再复用不可行（hash 不稳定）。

## 根因

**冻结 benchmark 的权重缓存键包含 `x.device` 与 `x.dtype`，权重由 `hash(key)` 播种。** 设备 golden 与 CPU literal 若使用不同的 key（CPU 注入的 key、或从别的 dtype 的 cache 克隆），就会得到不同的随机滤波器；而权重差异会直接改变输出（O(1) 级），与精度问题混淆。

因此，任何"用 CPU/另一 dtype 复算 golden"的裁决，都必须：

1. 在**同一进程内**构造与设备 golden **完全相同的 key**（含 device 与 dtype）；
2. 在 `torch.manual_seed(hash(npu_key) & 0xFFFFFFFF)` 之后，按 golden 的**相同创建顺序**创建 `to_q, to_kv, to_out`；
3. 保存/恢复全局 RNG state（`torch.get_rng_state()` / `torch.set_rng_state()`），避免扰动后续 case；
4. 把重建好的三元组放进 CPU 模型的 cache 中、以 CPU key 索引（让冻结 `Model.forward` 在 CPU 上命中它们）。

## 解决配方

### before：从候选/设备 cache 克隆权重（key 不匹配）

```python
    cpu_model = GoldenModel()
    keys = list(golden._cache.keys())
    assert keys, "golden cache is empty"
    # find the entry for the current geometric key (device/dtype independent search)
    entry = None
    for k, v in golden._cache.items():
        if k[0] == dim and k[1] == block and k[2] == halo and k[3] == dim_head and k[4] == heads:
            entry = v
            break
    assert entry is not None, f"no golden cache entry for {(dim, block, halo, dim_head, heads)}"
    to_q, to_kv, to_out = entry

    def _mk(src):
        shp = src.weight.shape
        lin = nn.Linear(shp[1], shp[0], bias=src.bias is not None).to(dtype)
        lin.weight.data.copy_(src.weight.detach().to("cpu", torch.float32).to(dtype))
        if src.bias is not None:
            lin.bias.data.copy_(src.bias.detach().to("cpu", torch.float32).to(dtype))
        return lin

    cpu_key = (dim, block, halo, dim_head, heads, torch.device("cpu"), dtype)
    cpu_model._cache[cpu_key] = (_mk(to_q), _mk(to_kv), _mk(to_out))
    return cpu_model
```

### after：用 NPU key 在同进程内按 golden 的种子/顺序重建

```python
def _cpu_literal_model(dim, block, halo, dim_head, heads, dtype):
    """Build a CPU twin of the golden Model with the NPU golden's weights."""
    inner = dim_head * heads
    cpu_model = GoldenModel()
    # The benchmark seeds the layer cache with hash(key) where key CONTAINS the
    # input device, so the device golden (if it could run) would use these exact
    # NPU-key weights. Re-create them on CPU with the same seed/order, then run
    # the frozen Model on CPU with them (dtype-faithful bf16 literal).
    npu_key = (dim, block, halo, dim_head, heads, torch.device("npu", 0), dtype)
    rng_state = torch.get_rng_state()
    torch.manual_seed(hash(npu_key) & 0xFFFFFFFF)
    inner = dim_head * heads
    to_q = nn.Linear(dim, inner, bias=False).to(dtype)
    to_kv = nn.Linear(dim, inner * 2, bias=False).to(dtype)
    to_out = nn.Linear(inner, dim).to(dtype)
    torch.set_rng_state(rng_state)

    cpu_key = (dim, block, halo, dim_head, heads, torch.device("cpu"), dtype)
    cpu_model._cache[cpu_key] = (to_q, to_kv, to_out)
    return cpu_model
```

要点：`to_out = nn.Linear(inner, dim)` **不写 bias=False**，必须与 golden 一致（通用 `nn.Linear` 默认 bias=True 的拼接笔误不属 NPU 特有知识，本批未单独成卡）；创建顺序必须是 `to_q → to_kv → to_out`，否则同一 seed 下的随机数消耗顺序不同、权重不同。

## 设计决策

- **为什么注入权重不生效**：冻结 `Model.forward` 用 `key not in self._cache` 判断；注入的 CPU key 与 golden 实际使用的 key 结构必须完全一致（含 device/dtype）。本次迁移会话 中先误以为注入生效、实际参考用了自建 CPU key，浪费了一轮排查。
- **为什么不把设备权重取到 CPU 直接用**：设备端 bf16 前向不可执行（见 [validations/bf16_cpu_dtype_faithful_golden_on_310p](bf16_cpu_dtype_faithful_golden_on_310p.md)），根本拿不到设备 golden 的 cache；而 fp16/bf16 的 key 不同，克隆别的 dtype 的 cache 也是错的。
- **为什么强调同进程**：`hash` 对含 `torch.device`/`torch.dtype` 的元组跨进程不稳定（实测同元组两进程哈希不同），权重值不可跨进程复用。

## 系统信息

- 平台：Ascend310P3（dav-m200），CANN 9.0.0，torch 2.9.0+cpu，torch_npu 2.9.0.post2，device 3。
- 相关文件：
  - `50_HaloAttention.py`（冻结 benchmark，权重 cache 见上）
  - `50_HaloAttention/precision/run_precision.py`（`_cpu_literal_model`）
  - `50_HaloAttention/model_new_ascendc.py`（候选也按同一 key/seed 建权重）

## 验证信号

来源说明：以下信号来自 310P L4 迁移会话（2026-11-10/11，device 3）的 HaloAttention bf16 精度调试。

- key 错误时的失败签名：bf16 参考 vs 候选 `maxdiff=0.390625`、`MERE=14.658`；候选与注入权重后的参考 `weight eq False`，且注入前后参考输出 `ref vs ref2 = 0.0`（注入未生效）（来源平台：310p；证据等级：tool_observed）。
- 同进程 NPU-key 重建后：`maxdiff=0.00098`、`MERE=0.0174`（剩余差异由 bf16 舍入落点造成，见 [precision/ol_102_fp16_bf16_per_op_rounding_chain](../precision/ol_102_fp16_bf16_per_op_rounding_chain.md)）；最终 bf16 `matched=0.9997`、15/15 PASS（来源平台：310p；证据等级：tool_observed）。
- hash 跨进程不稳定：同一元组两次进程 `hash = 3313445544703132367` vs `-4689818455801597498`（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 仅适用于"权重由 `hash(含 device/dtype 的 key)` 播种"的 golden。PSA 的 seed key 不含 device/dtype，其 CPU 参考与设备权重天然一致，不需要本配方。
- `torch.device`/`torch.dtype` 的 hash 稳定性只在 Python 3.11 + torch 2.9 上实测；其他版本**未验证，推断可迁移**（但必须重新验证）。
- 若 golden 的权重创建使用 `torch.randn` 等与设备 RNG 流相关的方式（而非 CPU 上 `nn.Linear` 的初始化），跨设备重建可能需要额外对齐 RNG 流；本次迁移会话的 Halo 在 CPU 上重建成功。
- 未决项（优先）：**把"权重 key 依赖 device/dtype"检查固化成 harness 的启动断言**（打印/核对 golden cache key 与参考 cache key），避免同类问题再次以"精度差 O(1)"的形式出现。

## 坏实践

- 用"几何 key 匹配"（只看 dim/block/halo/heads）去找 cache 条目，忽略 device/dtype——拿到的可能是另一个 dtype 的权重。
- 在另一个进程/另一次运行里预计算参考权重再复用——含 device/dtype 的 `hash` 不稳定，权重会变。
- 看到 fp16/bf16 差 O(1) 先怀疑实现公式，而不先核对两边的**随机权重是否同一组**（fp32 过、bf16 崩是典型指纹）。

## 误诊

- 误诊假设："CPU literal 注入权重不生效是因为 `_cache` 是类级共享/冻结代码有别的缓存层"。实际是注入用的 CPU key 与冻结 `Model.forward` 实际构造的 key 结构不一致（含 device/dtype），参考按自己的 key 现建了权重（证据等级：tool_observed）。

## 补充实例：权重 key 取 cast 后 dtype — fp16/bf16 拿错滤波器

### 现象

GlobalFilter 的精度测试在 310P（device 3）上出现极端的 dtype 分化：**fp32 例正常、fp16/bf16 例完全错**。

```
case  0 float32  OK   matched=0.9987 maxabs=1.043e-07 MERE=2.364e-06 viol=0
case  1 float16  FAIL matched=0.0004 maxabs=2.303e-01 MERE=1.204e+01 viol=695
```

调试显示本实现的数学链路完全正确：设备端前向变换与 `torch.fft.rfft2` 的差只有 `3.8147e-06`；但最终输出与 CPU 参考差 `0.208–0.23`（参考幅值约 0.15），属于 O(1) 级错误。

继续追查权重：

```
ref vs ref2（注入权重的两次参考输出） = 0.0
weight entry absmax 0.08819075673818588   gm2 weight absmax 0.07575379312038422
weight eq False
```

候选使用的随机滤波器与 CPU 参考的**不是同一个**。根因在冻结 benchmark 的执行顺序（`49_GlobalFilter.py` 第 34–43 行，verbatim）：

```python
        dtype = x.dtype
        x = x.view(B, h, w, C).float()
        x_fft = torch.fft.rfft2(x, dim=(1,2), norm='ortho')
        # rfft2 output has shape (B, h, w//2+1, C); build filter accordingly
        r_w = x_fft.shape[2]
        key = (dim, h, r_w, x.device, x.dtype)      # x 已被重新绑定为 float 张量
        if key not in self._cache:
            rng_state = torch.get_rng_state()
            torch.manual_seed(hash(key) & 0xFFFFFFFF)
            self._cache[key] = nn.Parameter(torch.randn(h, r_w, C, 2, device=x.device, dtype=torch.float32) * 0.02)
            torch.set_rng_state(rng_state)
```

第 35 行 `x = x.view(...).float()` 把 `x` 重新绑定成 fp32 张量，第 39 行再取 `x.dtype` —— **key 的 dtype 恒为 fp32**。实现/精度 harness 如果按"原始输入 dtype"建 key（fp16/bf16），`hash(key)` 不同 → 随机滤波器不同 → 输出结构性错误；fp32 例两种写法恰好一致，于是表现为"fp32 过、fp16/bf16 崩"。

### 适用场景

- 工程形态：B 类小算子拼接迁移（复刻 golden 的随机权重 cache）。
- API 路径：冻结 `Model.forward` 的 cache key 构造（`x.float()` 之后取 `x.dtype`）+ `torch.manual_seed(hash(key))`；device 端 310P。
- 验证过的平台与版本：**310p**（Ascend310P3，dav-m200）+ CANN 9.0.0 / torch 2.9.0+cpu / torch_npu 2.9.0.post2。
- 适用粒度：`operator_family`（所有"权重由 hash(含 dtype 的 key) 播种、且 key 取自 cast 后的张量"的 golden）。
- 路线优先级：`recommended_fastpath`——实现与精度 harness 的 key 都必须按 golden 的**建 key 时点**取 dtype（本例为 cast 后的 fp32）。
- 明确不适用/未验证场景：key 不含 dtype 的 golden 不需要（本次迁移会话的 PSA 用 `seed_key=(channel,reduction,S)`，不同 dtype 权重数值一致）；key 在 cast 前取的 golden 则应按原始 dtype（需逐个核对源码顺序，不能套模板）。

### 根因

**benchmark 的权重缓存 key 在 `x = x.float()` 之后构造，`x.dtype` 恒为 fp32。** 复刻实现若用原始输入 dtype 建 key，会得到不同的 `hash(key)` 种子与不同随机滤波器：

- fp32 输入：`x.dtype == fp32`，两种写法 key 相同 → 正常；
- fp16/bf16 输入：实现 key 为 fp16/bf16，golden 为 fp32 → 滤波器不同 → 输出 O(1) 错误。

指纹：**同算子 fp32 例正常、fp16/bf16 例结构性错误**（不是舍入，是换了一组随机权重）。这与 [validations/benchmark_weight_cache_key_dtype_device](benchmark_weight_cache_key_dtype_device.md)（key 含 device/dtype，CPU literal 需原 key 重建）是同一类问题的不同触发面：那条是"裁决参考的 key 不匹配"，本条是"实现自身的 key 不匹配"。

### 解决配方

#### before：按原始输入 dtype 建 key（错误）

```python
        dtype = x.dtype
        x32 = x.view(B, h, w, C).float()
        r_w = w // 2 + 1

        key = (dim, h, r_w, x.device, x.dtype)
        if key not in self._cache:
            rng_state = torch.get_rng_state()
            torch.manual_seed(hash(key) & 0xFFFFFFFF)
            self._cache[key] = nn.Parameter(
                torch.randn(h, r_w, C, 2, device=x.device, dtype=torch.float32) * 0.02)
            torch.set_rng_state(rng_state)
        weight = self._cache[key]
```

#### after：按 golden 建 key 时点的 dtype（cast 后 fp32）

```python
        dtype = x.dtype
        x32 = x.view(B, h, w, C).float()
        r_w = w // 2 + 1

        # NOTE: the frozen golden casts x to float() BEFORE building its cache
        # key, so the key dtype is ALWAYS float32 (the original dtype only
        # comes back in the final cast). Replicate exactly, otherwise the
        # random filter differs from the benchmark's for fp16/bf16 inputs.
        key = (dim, h, r_w, x.device, x32.dtype)
        if key not in self._cache:
            rng_state = torch.get_rng_state()
            torch.manual_seed(hash(key) & 0xFFFFFFFF)
            self._cache[key] = nn.Parameter(
                torch.randn(h, r_w, C, 2, device=x.device, dtype=torch.float32) * 0.02)
            torch.set_rng_state(rng_state)
        weight = self._cache[key]
```

精度 harness 的 CPU 参考键同步改为 cast 后 dtype：

```python
        cpu_key = (dim, h, w // 2 + 1, torch.device("cpu"), torch.float32)  # golden keys on post-.float() dtype
```

性能基线 `model.py`（忠实拼接参考）也做同样修正，保持"可执行参考"的语义一致。

#### 验证

修正后同一批 case：

```
case0 float32: maxdiff 1.1176e-07
case1 float16: maxdiff 6.1035e-05
case2 bfloat16: maxdiff 1.9531e-03
case3 float32: maxdiff 1.4901e-07
case4 float16: maxdiff 1.2207e-04
case5 bfloat16: maxdiff 9.7656e-04
```

（fp16/bf16 的剩余误差由逆变换操作数未拆 hi/lo 导致，见 [precision/fp16_operand_fp32_accum_hi_lo_split](../precision/fp16_operand_fp32_accum_hi_lo_split.md)；补上后降到 1.5e-5–2.4e-4。）

### 设计决策

- **为什么必须逐行核对 golden 的建 key 时点**：同一句 `x.dtype` 在 `x = x.float()` 前后语义完全不同；不能按"输入 dtype"这个直觉套模板。
- **为什么性能基线也要跟着改**：基线是"忠实的可执行参考"，若它的滤波器与 benchmark 的语义不一致，性能数字虽不受影响，但会误导后续对精度/行为的判断。
- **为什么 fp32 例正常不能证明实现正确**：fp32 下原始 dtype 与 cast 后 dtype 相同，掩盖了 key 差异；必须用 fp16/bf16 例暴露。

### 系统信息

- 平台：Ascend310P3（dav-m200），CANN 9.0.0，torch 2.9.0+cpu，torch_npu 2.9.0.post2，device 3。
- 相关文件：
  - `49_GlobalFilter.py`（冻结 benchmark，见上）
  - `49_GlobalFilter/model_new_ascendc.py`（key 修正）
  - `49_GlobalFilter/model.py`（可执行忠实拼接基线，key 同步修正）
  - `49_GlobalFilter/precision/run_precision.py`（CPU 参考 key）
  - `49_GlobalFilter/precision/debug_gf.py`（X/权重对拍）

### 验证信号

来源说明：以下信号来自 310P L4 迁移会话（2026-11-11，device 3）的 GlobalFilter 精度调试与全量精度运行。

- 失败签名：case 0 fp32 `matched=0.9987/maxabs=1.04e-07`，case 1 fp16 `matched=0.0004/maxabs=0.2303/MERE=12.04`（来源平台：310p；证据等级：tool_observed）。
- 数学链路正确：设备端前向 vs `torch.fft.rfft2` `maxdiff=3.8147e-06`（来源平台：310p；证据等级：tool_observed）。
- 权重不是同一组：`weight eq False`，候选权重 absmax 0.0882 vs CPU 参考 0.0758；注入权重后参考输出不变（`ref vs ref2=0.0`）（来源平台：310p；证据等级：tool_observed）。
- 修正 key 后：fp16 `6.1035e-05`、bf16 `1.9531e-03`、fp32 `1.0e-07`（来源平台：310p；证据等级：tool_observed）。
- 全量：50/50 PASS（来源平台：310p；证据等级：tool_observed）。

### 失效边界

- 只适用于"key 在 cast 之后取 dtype"的 golden；key 在 cast 之前取的 golden 应按原始 dtype（必须逐源码核对）。
- `platforms` 仅 `[310p]`；其他平台**未验证，推断可迁移**（这是 benchmark 源码语义，与硬件无关）。
- 与 [validations/benchmark_weight_cache_key_dtype_device](benchmark_weight_cache_key_dtype_device.md) 联合生效：CPU literal 还需用 NPU key（含 device）重建权重；若只修了 dtype 不修 device，bf16 仍会错。
- 未决项（优先）：**在精度 harness 启动时打印并断言"实现 key 与 golden key 的完整分量"**（dim/h/r_w/device/dtype），把这类"权重不同组"错误在第一时间暴露。

### 坏实践

- 用"输入 dtype"直觉建 key，而不看 golden 在建 key 前是否 rebind 了 x。
- 只跑 fp32 例做冒烟——fp32 恰好是唯一掩盖 key-dtype 差异的 dtype。
- 看到 fp16/bf16 差 O(1) 先怀疑公式/数值，而不先对比两边的随机权重（打印 `hash(key)`/权重 absmax 即可）。

### 误诊

- 误诊假设："fp16 的 FFT 组合路径有算法错误"——设备端前向变换与 `rfft2` 只差 3.8e-6，算法正确；错误来自权重不同组（证据等级：tool_observed）。
- 误诊假设："CPU 参考注入权重失败是因为冻结 Model 有别的缓存层"——注入用的 key dtype 与 golden 实际 key（fp32）不一致，参考按自己的 key 现建了权重（证据等级：tool_observed）。

## 补充实例：CPU 参考须复刻 golden 的 device 键权重流

### 现象

为裁决 ParallelPolarizedSelfAttention 的 bf16 case，会话加了一个在 CPU 上执行 golden 公式的参考实现。第一版参考直接用 CPU tensor 调 golden 的模块，候选输出与它的比较结果是：

```
cpu-ref compare: False {'matched_ratio': 0.0, 'max_abs_diff': 8.625, 'MERE': 27306018.0, 'max_error_cap_violation_count': 990463}
```

完全不可比；而同一候选 vs device golden 在 fp16/fp32 case 上是逐位一致的（maxabs=0.0），说明候选实现没有结构错误。

定位后发现 golden 的权重 cache key 是：

```python
key = (channel, c2, x.device, x.dtype)
torch.manual_seed(hash(key) & 0xFFFFFFFF)
```

即 **device 也参与 key**。在 CPU 上跑 golden 时 key 里的 device 变成 `cpu`，随机权重流与 device 侧完全不同。更隐蔽的是：`torch.device('npu')`（index 为 None）与 `torch.device('npu:0')` 不相等，hash 也不同；检查脚本里如果传 `torch.device("npu")`，CPU 参考构造出的权重仍然与候选（tensor 在 `npu:0`）不一致。

修复方式：让检查脚本把**精确的运行 device 对象**传给 CPU 参考：

```python
device = torch.device("npu", torch.npu.current_device())
```

CPU 参考用同一个 device 对象作为 key 构造 golden 模块，再在 CPU 上求值。修复后：

```
case  0 PASS matched=1.0000 maxabs=0.000e+00 MERE=0.000e+00 viol=0
case  1 PASS matched=1.0000 maxabs=0.000e+00 MERE=0.000e+00 viol=0
case  2 PASS matched=1.0000 maxabs=0.000e+00 MERE=0.000e+00 viol=0
case  3 PASS matched=1.0000 maxabs=0.000e+00 MERE=0.000e+00 viol=0
PASS=4 FAIL=0
```

bf16 case 随后也稳定通过（matched 0.9905/0.9957），最终全量 50/50 PASS。

### 适用场景

- 工程形态：精度验证 / CPU dtype-faithful 参考裁决（尤其 device 参考不可执行的 dtype，如 dav-m200 上的 bf16）。
- API 路径：`hash(key) & 0xFFFFFFFF` + `torch.manual_seed` 派生权重的 golden；`torch.device("npu", current_device())`。
- 验证过的平台与 CANN 版本：310P（Ascend310P3，dav-m200）+ CANN 9.0.0，torch_npu 2.9.0.post2。
- 适用粒度：operator_family（带设备相关 RNG key 的 golden）。
- 路线优先级：recommended_fastpath（CPU 参考必须遵守的纪律）。
- 不适用 / 未验证场景：权重作为显式输入传入的 benchmark（如 MobileViTAttention 的 17 个权重参数）不存在该陷阱；权重种子不含 device 的 golden 也不受影响。

### 根因

golden 的权重初始化不是"固定 seed 的全局 RNG"，而是"按 cache key 的 hash 作为 seed"。key 里含 `x.device` 与 `x.dtype`，所以：

- device 上：key = `(channel, c2, torch.device('npu',0), torch.bfloat16)`；
- CPU 上直接跑：key = `(channel, c2, torch.device('cpu'), torch.bfloat16)`；
- `hash(key)` 不同 → `torch.manual_seed` 的种子不同 → 权重完全不同 → 输出无法比较。

即使都在 CPU 上构造权重，如果传的是 `torch.device('npu')`（无 index）而不是 `torch.device('npu:0')`，两者不相等、hash 不同，权重仍然不同。因此"用 device 键构造权重"必须精确到 index。

### 设计决策

- CPU 参考的接口显式接收 `device` 参数，并用它构造与 device 侧完全相同的 key；不依赖调用方默认值。
- 检查脚本在启动时解析一次 `torch.device("npu", torch.npu.current_device())`，传给参考和候选两侧，保证 key 一致。
- 参考模块的 cache 与 golden 一样按 key 缓存，避免每个 case 重建权重。
- 没有采用"每次固定 seed=42"的简化：那会改变权重流，仍然不可比。

### 系统信息

- toolchain：CANN 9.0.0，torch 2.9.0+cpu，torch_npu 2.9.0.post2.dev20260410。
- SOC：Ascend310P3（dav-m200），device 5（进程内 `npu:0`）。
- 相关文件（trace 内实际读写）：
  - `/home/<user>/ported_ops/310P/L4/57_ParallelPolarizedSelfAttention/scripts/cpu_ref_57.py`
  - `/home/<user>/ported_ops/310P/L4/57_ParallelPolarizedSelfAttention/scripts/check_impls.py`
  - `/home/<user>/ported_ops/310P/L4/57_ParallelPolarizedSelfAttention/model_new_ascendc.py`（候选侧同款 key）
- golden 源码：`57_ParallelPolarizedSelfAttention.py`（`key = (channel, c2, x.device, x.dtype)`）。

### 完整代码

检查脚本中传入精确 device（verbatim）：

```python
## scripts/check_impls.py
device = torch.device("npu", torch.npu.current_device())
```

CPU 参考的权重构造与求值（verbatim，最终接口）：

```python
## scripts/cpu_ref_57.py
_CACHE = {}

def _modules(x_cpu, device):
    channel = x_cpu.shape[1]
    c2 = max(1, channel // 2)
    key = (channel, c2, device, x_cpu.dtype)
    if key in _CACHE:
        return _CACHE[key]
    rng_state = torch.get_rng_state()
    torch.manual_seed(hash(key) & 0xFFFFFFFF)
    ch_wv = nn.Conv2d(channel, c2, 1)
    ch_wq = nn.Conv2d(channel, 1, 1)
    ch_wz = nn.Conv2d(c2, channel, 1)
    ln = nn.LayerNorm(channel)
    sp_wv = nn.Conv2d(channel, c2, 1)
    sp_wq = nn.Conv2d(channel, c2, 1)
    torch.set_rng_state(rng_state)
    mods = (ch_wv, ch_wq, ch_wz, ln, sp_wv, sp_wq)
    _CACHE[key] = mods
    return mods

def reference(group, device):
    """Golden formula on CPU in the input's nominal dtype (bf16/fp16/fp32)."""
    x = group[0] if isinstance(group, (list, tuple)) else group
    if x.numel() == 0:
        return x
    b, c, h, w = x.shape
    c2 = max(1, c // 2)
    ch_wv, ch_wq, ch_wz, ln, sp_wv, sp_wq = _modules(x, device)
    dtype = x.dtype
    ch_wv = ch_wv.to(dtype); ch_wq = ch_wq.to(dtype); ch_wz = ch_wz.to(dtype)
    ln = ln.to(dtype); sp_wv = sp_wv.to(dtype); sp_wq = sp_wq.to(dtype)

    ch_wv_out = ch_wv(x).view(b, c2, -1)
    ch_wq_out = ch_wq(x).view(b, -1, 1)
    ch_wq_out = F.softmax(ch_wq_out, dim=1)
    ch_wz_out = torch.matmul(ch_wv_out, ch_wq_out).unsqueeze(-1)
    ch_wz_out = ch_wz(ch_wz_out).view(b, c, 1).permute(0, 2, 1)
    ch_weight = torch.sigmoid(ln(ch_wz_out)).permute(0, 2, 1).view(b, c, 1, 1)
    channel_out = ch_weight * x

    sp_wv_out = sp_wv(x).view(b, c2, -1)
    sp_wq_out = F.adaptive_avg_pool2d(sp_wq(x), (1, 1)).view(b, -1, 1)
    sp_wq_out = F.softmax(sp_wq_out.permute(0, 2, 1), dim=-1)
    sp_wz_out = torch.matmul(sp_wq_out, sp_wv_out).view(b, 1, h, w)
    spatial_out = torch.sigmoid(sp_wz_out) * x
    return spatial_out + channel_out
```

候选侧同款 key（verbatim，`model_new_ascendc.py`）：

```python
    def _layers(self, x):
        channel = x.shape[1]
        c2 = max(1, channel // 2)
        key = (channel, c2, x.device, x.dtype)
        if key in self._cache:
            return self._cache[key]
        rng_state = torch.get_rng_state()
        torch.manual_seed(hash(key) & 0xFFFFFFFF)
        ...
```

### 性能影响

无直接性能影响；这是精度裁决的正确性问题。CPU 参考只用于 bf16 / device 参考不可执行的 case，不进入性能测量。

### 预防

- 参考任何"按 key hash 播种"的 golden 前，先读它的 key 组成；若含 device/dtype，参考侧必须逐字复刻。
- 使用带 index 的 device 对象（`torch.device("npu", torch.npu.current_device())`），不要用 `torch.device("npu")` 或字符串。
- 先在 fp16/fp32（device 可跑）case 上验证 CPU 参考与 device golden 的 matched；如果 CPU 参考连 device 可跑的 case 都对不上，先查权重流，不要先怀疑候选。
- 报告里记录哪些 case 用了 CPU 参考及其 key 约定。

### 验证信号

本卡来自 310P L4 会话 3 的 ParallelPolarizedSelfAttention 迁移（device 5，CANN 9.0.0）：

- 错误 device key 下候选 vs CPU 参考：matched=0.0、maxabs=8.625、MERE=2.73e7、viol=990463（来源平台：310p；证据等级：tool_observed）
- 修复为 `torch.device("npu", current_device())` 后 cases 0-3：matched=1.0、maxabs=0.0、viol=0（来源平台：310p；证据等级：tool_observed）
- bf16 cases 7/8 随后 PASS：matched 0.9905/0.9957、maxabs 6.25e-2、viol=0（来源平台：310p；证据等级：tool_observed）
- 最终全量 50/50 PASS（来源平台：310p；证据等级：tool_observed）

### 失效边界

- 只适用于权重种子由含 device/dtype 的 key 派生的 golden；权重显式作为输入传入的 benchmark 不存在此问题。
- Python `hash()` 对 int/tuple 在进程内确定（不受 PYTHONHASHSEED 影响），所以同一进程内复刻 key 可行；跨进程/跨 Python 版本不保证，需要在同一进程内构造参考与候选。
- 如果 golden 的 key 还含其他动态字段（batch 大小、随机状态、时间戳），同样需要复刻；本 trace 只验证了 device/dtype。
- 未验证：其他 golden 的 key 组成（例如含 `torch.get_rng_state()` 或全局 seed 的）。
- 未决项：确认 `torch.device('npu')` 与 `torch.device('npu:0')` 在所有 torch_npu 版本中的 hash 行为是否一致。

### 坏实践

- 直接把 golden 拿到 CPU 上跑就当成 CPU 参考：权重流可能完全不同，输出不可比。
- 用 `torch.device("npu")` 或字符串 `"npu"` 作为 key 的一部分；与 `npu:0` 的 hash 不同。
- 在 CPU 参考与 device 候选之间比较时，先入为主地怀疑候选实现（本例中候选 vs device golden 其实逐位一致）。

### 误诊

- 第一版 CPU 参考得到 matched=0.0/maxabs=8.625 时，agent 先怀疑候选的 bf16 fp16 计算溢出或结构错误（考虑了 fp16 subnormal）；实际是权重流 key 不同。修正 key 后，同一个候选实现与 CPU 参考逐位一致。
- 修正后又出现 `cpu_ref.reference` 收到 list 而非 tensor 的 AttributeError（'list' object has no attribute 'numel'），这是检查脚本接口问题，不是数值问题；把 `reference(group, device)` 改成先取 `group[0]` 后解决。
