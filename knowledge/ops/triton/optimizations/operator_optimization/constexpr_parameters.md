---
type: Optimization
title: 入参静态化 优化模式
description: 追踪 Host 派生参数和 helper 中的编译期依赖，判断 tl.constexpr 与 do_not_specialize 的适用条件。用打包请求的 task_num 说明如何核对 JIT 复用、首调开销和稳态时延。
tags: [task.optimization, topic.compilation, topic.tiling, topic.compute.reduction]
status: stable
sources:
- resource: https://gitcode.com/Ascend/triton-ascend/blob/c22984baa55e1506eadd7c72955d9bf669b1c959/docs/zh/triton_api/triton/jit.md
  role: primary
- resource: https://gitcode.com/Ascend/triton-ascend/blob/c22984baa55e1506eadd7c72955d9bf669b1c959/docs/zh/triton_api/triton/autotune.md
  role: supporting
- resource: https://gitcode.com/Ascend/triton-ascend/blob/c22984baa55e1506eadd7c72955d9bf669b1c959/python/triton/runtime/jit.py
  role: implementation
- resource: https://gitcode.com/Ascend/triton-ascend/blob/c22984baa55e1506eadd7c72955d9bf669b1c959/python/triton/language/semantic.py
  role: implementation
- resource: https://gitcode.com/cann/cannbot-knowledge/issues/192
  role: evidence
- resource: https://gitcode.com/Ascend/triton-ascend/blob/c22984baa55e1506eadd7c72955d9bf669b1c959/python/triton/compiler/code_generator.py
  role: implementation
- resource: https://github.com/vllm-project/vllm-ascend/blob/054a2205bd6094312b066c28d29610190643e3fc/vllm_ascend/ops/triton/fla/chunk_scaled_dot_kkt.py
  role: implementation
- resource: https://github.com/vllm-project/vllm-ascend/blob/054a2205bd6094312b066c28d29610190643e3fc/vllm_ascend/device/device_op.py
  role: implementation
- resource: https://github.com/vllm-project/vllm-ascend/blob/054a2205bd6094312b066c28d29610190643e3fc/vllm_ascend/ops/triton/fla/utils.py
  role: implementation
- resource: https://github.com/vllm-project/vllm-ascend/blob/d40b187cbd2c6b12f7dea8a46098886deac73746/vllm_ascend/ops/triton/fla/chunk_scaled_dot_kkt.py
  role: implementation
created_at: '2026-08-13T00:00:00Z'
updated_at: '2026-12-28T10:02:45Z'
platforms: [a2, a3, "950"]
---

# 入参静态化 优化模式

## 概述

`tl.constexpr` 让编译器利用参数值做常量折叠、常量传播和分支消除。普通标量在单次 kernel 启动内通常也不变。选择是否静态化时，先看 kernel 在哪里使用这个值，再看同一份代码会收到哪些不同的值。

## 触发条件

| 参数用途 | 判断方法 |
|---|---|
| 决定 tile 形状或静态展开 | 如 `tl.arange(0, BLOCK_N)` 的上界，保留必要的编译期常量。区分分块宽度和仅用于尾块掩码的实际长度。 |
| 选择计算路径 | 若固定的模式、操作轴或模型配置能消除分支、访存或循环开销，可尝试静态化。沿调用入口确认 `num_experts`、`topk_numel`、`seq_len` 等的取值，不能只凭名称判断。 |
| 仅用于寻址或普通数值计算 | 检查 stride、行数、`eps` 等已有的特化。对单个参数或一组联动参数，固定其余特化条件，比较实际调用能取到的不同组合。若取值约束不明确，先向调用方确认，避免改变接口支持的布局。 |

## 优化方法

### 跨调用点判断

沿每个 Host 入口把 launch 的位置和关键字实参对应到形参，跟进别名和 helper。例如，同一行宽传给分块拷贝和整行归约两个 kernel。

- 拷贝用 `range(0, K, BLOCK)` 遍历，以 `col < K` 屏蔽尾部。向量来自 `tl.arange(0, BLOCK)`。若其余特化条件相同且该路径能收到多个宽度，可单独对照运行时 `K`。
- 归约把行宽传给返回 `tl.arange(0, width)` 的 helper，必须保留编译期依赖。拷贝侧的缓存或时延结论不能套到归约侧。

若另一入口固定传值，只能排除该入口内的变化。缺少调用方时不能推断可达组合，缺少 helper 时不能排除间接静态依赖。多个参数一起改动时，按独立参数或联动组拆开对照，避免把整组变化归给单项。

### Host 派生参数重新引入特化

`do_not_specialize` 只作用于列出的形参。即使原始长度和批量已受保护，Host 用向上取整、索引表长度或乘积算出的任务数若作为新的 `tl.constexpr` 传入，其值仍进入特化条件。沿各设备的 launch 反查到 Python 表达式，再看派生值是否参与静态形状或展开。

以 [vLLM-Ascend 的交织调度](https://github.com/vllm-project/vllm-ascend/blob/054a2205bd6094312b066c28d29610190643e3fc/vllm_ascend/ops/triton/fla/chunk_scaled_dot_kkt.py#L122-L133) 为例，`T` 和 `B` 已列入装饰器。定长时 `NT = cdiv(T, BT)`，变长时取实际的 `len(chunk_indices)`。对无填充、逐序列分块的索引，先分别向上取整再求和。预构造索引要核对传入的有效行数。

- 固定 `B=1, H=32, BT=64`、其余特化条件和设备。长度 `[64,64]` 与 `[63,65]` 的总长度均为 128，块数却是 2 和 3。`task_num = NT * B * H` 分别为 64 和 96，仅作 `tl.range` 上界，可先单独试普通参数。
- `bh_step = B * H` 用于商余拆分，在这组输入中恒为 32。若定长路径固定 `NT` 而批量变化，两个乘积联动，需按组检查。两个设备入口的 `num_core` 均等于实际网格第 0 轴，仅作步长，同卡固定时不另计。保留决定块形状的 `BT`、`BK` 和消除无关路径的模式分支。

[vLLM-Ascend #11577 合入后的签名](https://github.com/vllm-project/vllm-ascend/blob/d40b187cbd2c6b12f7dea8a46098886deac73746/vllm_ascend/ops/triton/fla/chunk_scaled_dot_kkt.py#L26-L46)将这三项改为普通参数并加入 `do_not_specialize`。该改动不能证明每一项都需要抑制。先检查目标版本的默认特化，再按需单项对照。若缓存表现与预期不符，核对实际加载的签名、TTIR 形参和循环边界来源，不能仅凭 `tl.range` 写法认定上界已固化。

### 从启动网格读取 program 数

若调用端以 `grid=(programs,)` 启动，同时传入 `STEP=programs`，先检查 `STEP` 的用途。仅用于运行时划分任务时，可在 kernel 内用 `tl.num_programs(0)` 读取第 0 维的 program 数，省去 `STEP: tl.constexpr`。若参数表示物理核数上限、独立的分片数，或用于确定静态分块形状，就不能直接替换。

**检查中间结果的位宽**。该版本的 [`tl.num_programs` 实现](https://gitcode.com/Ascend/triton-ascend/blob/c22984baa55e1506eadd7c72955d9bf669b1c959/python/triton/language/semantic.py#L35) 返回 `int32`。原本在编译期计算的分组数、向上取整和地址偏移改为运行时计算后，要逐步检查中间值的范围。例如 `N=2147483640`、`programs=40` 时，`(N + programs - 1) // programs` 的商为 53687091，但第一步加法就超过了 `int32` 上限。若可能越界，在加法或乘法前将相关操作数转为 `tl.int64`，或使用不会溢出的等价写法。用临界值两侧的长度核对分组边界和末尾偏移。

### 判断 stride 是否增加特化组合

以下矩阵乘示例中，行宽 `K` 已特化。若调用端保证实际传入的 `(stride_am, stride_an)` 始终为 `(K, 1)`，则这两个步长由 `K` 唯一确定，增加两个注解不会增加独立组合。若 `K` 是运行时参数，或同一行宽允许不同的行距，则需检查实际取值。

不要只看 `is_contiguous()`。例如在 PyTorch 2.7.1 中，`torch.empty((1, 144))[:, :128]` 是连续张量，调用 `.contiguous()` 后步长仍为 `(144, 1)`。长度为 1 的维度可以保留不同的步长。

### 原始代码

```python
@triton.jit
def kernel(
    A, B, C,
    M, N,
    K: tl.constexpr,
    stride_am, stride_an,
    BLOCK_SIZE_M: tl.constexpr,
    BLOCK_SIZE_K: tl.constexpr,
):
    ...
```

### 尝试静态化

```python
@triton.jit
def kernel(
    A, B, C,
    M, N,
    K: tl.constexpr,
    stride_am: tl.constexpr,  # 声明为 constexpr
    stride_an: tl.constexpr,  # 声明为 constexpr
    BLOCK_SIZE_M: tl.constexpr,
    BLOCK_SIZE_K: tl.constexpr,
):
    ...
```

## 反向场景：do_not_specialize

对于变长序列的 `T` 或随布局变化的 `stride_hz`，先确认它们可以作为运行时参数。移除 `tl.constexpr` 后，检查目标 Triton 版本的 JIT 缓存键或编译日志。仅在仍有不需要的特化时，再尝试 `do_not_specialize`。

下面的签名示例使用支持参数名的写法。原版已将 `T` 加入列表，候选只增加 `stride_hz`，保留决定分块形状的 `BLOCK`。

```python
# 原版
@triton.jit(do_not_specialize=["T"])
def kernel(x, T, stride_hz, BLOCK: tl.constexpr):
    ...

# 候选
@triton.jit(do_not_specialize=["T", "stride_hz"])
def kernel(x, T, stride_hz, BLOCK: tl.constexpr):
    ...
```

## 验证特化收益

1. **检查真实调用**。固定 dtype、布局以外的分派条件和其他特化参数，选两组可达值，按 A → B → A 调用。只改变待查参数或一组联动参数。例如输入和输出行距始终相等时，比较两组可达的行距对，无需构造两者不相等的布局。若它可由已有特化值唯一推导，不要把各参数的取值数直接相乘。
2. **核对复用**。分别记录 JIT 缓存键、编译对象哈希和真实编译事件。键或哈希去重数不能代替编译次数。仅有源码时只能推断组合。磁盘二进制数量、进程内缓存条目与 [Autotune](autotune.md) 调优记录分别统计。
3. **比较精度和时延**。验证两版输出，在同卡、同输入和相同缓存条件下比较预热后的设备时延。涉及首调成本时，另记初次调用和新取值首次调用的主机同步耗时。若额外特化没有可重复的收益，优先考虑能复用的运行时版本。若减少变体拖慢稳态，结合新取值频率和重复调用次数取舍。

### 实测案例

| 场景 | 观测与适用边界 |
|---|---|
| Indexed Gate 改变行数 | A2 和 Ascend 950 固定行宽 5376，行数从 4096 逐一增加到 4103。将行数或对应的总块数动态化，两平台 JIT 条目均从 8 降到 1。排除进程首次调用后，A2 新行数首调中位数从 1697 ms 降到 0.466 ms。这是主机同步耗时。 |
| RMSNorm Indexed Scale/Shift 改变布局 | A2 同一形状的三组行距与索引步长组合，四个寻址步长改为运行时参数并抑制特化后，JIT 条目从 3 降到 1。另测 9 个性能形状，端到端配对时延中位差在 −0.25% 到 +0.60% 之间。四项联动，不能分摊到单个步长。 |
| 请求索引转换使用连续表 | Ascend 950 的 22 例中，六个步长由已特化的页表宽度和分块参数确定。按单次启动的 `avg_us` 计算，原版与静态版逐例时延比的几何平均为 1.029×，其中 3 例变慢。这里只核对了可达组合，未测 JIT 条目。 |
| KPool Seed Tail Cache 改变输入长度 | A2 上固定环长为 16，对 9 个长度按 `kernel.warmup` 返回对象的哈希去重。原版有 9 个不同哈希，将 `N` 改为运行时参数、从网格读取 program 数并调整分组和索引计算后有 2 个，再仅追加 `do_not_specialize=["N"]` 后有 1 个。未统计进程内 JIT 键、实际编译次数或设备时延。 |
| KPool Seed Tail Cache 保留精确长度调优 | Ascend 950 上将长度 N 动态化，同时调整循环边界和步长。12 个长度的二进制产物从 72 份降到 6 份，调优记录仍为 12 条。另测 38 例，候选的稳态时延比原版高 4.49%（逐例比值的几何平均）。不要仅按产物数选版。 |

上述案例按各自平台和输入独立测量，逐例数据与采样条件见 [入参特化对照记录](https://gitcode.com/cann/cannbot-knowledge/issues/192)。
