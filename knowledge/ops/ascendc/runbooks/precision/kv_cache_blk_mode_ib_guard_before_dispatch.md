---
type: Runbook
title: BLK 模式误用 ib 守卫致 cache 未写
description: ScatterRow 把 Norm/PA 的 ib>=index_len 守卫放在 mode 分派之前，PA_BLK_* 以 idx_pos
  寻址时前 index_len 行之外全部被跳过，仅两模式精度失败。
tags:
- task.debugging
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-14T07:03:50Z'
platforms:
- 310b
---

# BLK 模式误用 ib 守卫致 cache 未写

## 现象

KvRmsNormRopeCache 的 AscendC kernel 在 310B 上首次全 mode 预校验时，Norm / PA / PA_BNSD / PA_NZ 四种模式
（fp16、bf16、blockDim=1/4）全部 ok，唯独 `PA_BLK_BNSD` 与 `PA_BLK_NZ` 失败：

```
FAIL pre_PA_BLK_BNSD_torch.float16_bd1/k_cache: ratio=0.625000 max_abs=5.68841 allowed=0.101953
     first_bad=[[0, 2, 0, 0], [0, 2, 0, 1], ...]
FAIL pre_PA_BLK_BNSD_torch.float16_bd1/ckv_cache: ratio=0.625854 max_abs=10.9501 ...
```

`ratio≈0.625` 是**元素级匹配率**（测试侧 `matched.float().mean()`），不是行比例。按 `(b,s)` 逻辑行看，`rows = B*S = 8` 中只有前 2 行（`ib=0,1`）被写、后 6 行被守卫跳过；但该预校验用例的 `k_cache` 张量为 `(bn=4, block=4, N=1, 64)`（1024 元素），golden 只写 `cb=0/1`，未触碰的 `cb=2/3`（512 元素）仍与输入逐位一致，故元素匹配率 = (cb0 的 s=0,1 共 128 + cb2/3 共 512)/1024 = 640/1024 = 0.625。`first_bad=[[0,2,0,0],...]` 即 `cb=0` 的 block 内 seq `t=2`——正是第一个被跳过的 `(b,s)` 行（`(b=0,s=2)`）；两种 dtype、bd=1/4 一致（bf16 因个别元素巧合落进容差，读数为 0.6309）。

## 适用场景

- 工程形态：raw-launch AscendC kernel、单 kernel 内按行做 mode-specific cache scatter。
- 平台：Ascend310B1 / dav-m300 / DAV_3002 + CANN 8.5.1，实机验证。
- 粒度：`ScatterRow` 内 index 寻址守卫的位置。
- 路线：`recommended_fastpath`（行式 scatter 实现）。
- 不适用：所有 mode 都用同一个 index 偏移（如只实现 Norm）时该守卫本身无害。

## 根因

`ScatterRow` 在 mode 分派之前统一计算 `ib = b*S_ + s` 并执行 `if (ib >= index_len_) return;`，但 PA_BLK_* 两种模式的
index 不是按 `ib` 取，而是按 `idx_pos = b*ceil_div_s_ + sid` 取（`index_len = B*ceil_div_s`，而 `rows = B*S`，
`ceil_div_s < S`），于是 `ib >= index_len` 的行被整体跳过、永不 scatter——被跳过的 `(b,s)` 逻辑行数正好等于 `rows-index_len`（本例 8-2=6），且 `first_bad` 从 block 内 `t=2` 开始（第一个被跳过行恰为 `(b=0,s=2)`）。注意元素级 `ratio=0.625` 不等于 `1 - 6/8 = 0.25`：未被 golden 触碰的 cache 块（cb=2/3）仍逐位一致，会抬高匹配率，按元素计为 640/1024，见现象段分解。

## 解决配方

改写前（守卫在 mode 分派之前，对 BLK 误伤）：

```cpp
__aicore__ inline void ScatterRow(uint32_t g, const LocalTensor<T>& vsrc,
                                  const LocalTensor<T>& ksrc) {
    uint32_t b = g / (N_ * S_);
    uint32_t rem = g % (N_ * S_);
    uint32_t n = rem / S_;
    uint32_t s = rem % S_;
    uint32_t ib = b * S_ + s;
    if (ib >= index_len_) return;          // <-- BLK 模式不用 ib 寻址，却被它挡掉

    if (mode_ == MODE_NORM) { int64_t idx = index_global_.GetValue(ib); ... }
    ...
    uint32_t sid = s / kc_block_;
    uint32_t idx_pos = b * ceil_div_s_ + sid;
    ...
}
```

改写后（把守卫下沉到使用 `ib` 的三个分支；BLK 只用 `idx_pos` 守卫）：

```cpp
    uint32_t ib = b * S_ + s;

    if (mode_ == MODE_NORM) {
        if (ib >= index_len_) return;
        int64_t idx = index_global_.GetValue(ib);
        ...
    }
    if (mode_ == MODE_PA || mode_ == MODE_PA_BNSD) {
        if (ib >= index_len_) return;
        int64_t idx = index_global_.GetValue(ib);
        ...
    }
    if (mode_ == MODE_PA_NZ) {
        if (ib >= index_len_) return;
        int64_t idx = index_global_.GetValue(ib);
        ...
    }
    // block modes: idx_pos = batch*ceil_div_s + seq_id
    uint32_t sid = s / kc_block_;
    uint32_t idx_pos = b * ceil_div_s_ + sid;
    if (idx_pos >= index_len_) return;
    int64_t idx = index_global_.GetValue(idx_pos);
```

## 设计决策

- 不用“把 `index_len` 改成 `rows`”绕过：BLK 的 index 语义就是 `B*ceil_div_s`，改长度会越界读 index。
- 守卫下沉后每个 mode 各用自己的寻址长度，保持 Norm/PA/PA_NZ 的原有边界语义不变。
- 同步修 `_fast` 变体（同一段代码、但无空行，字符串替换需分别匹配），避免主/备 kernel 行为分叉。

## 系统信息

- 平台：Ascend310B1 / dav-m300 / DAV_3002；CANN 8.5.1；torch_npu 2.9.0。
- 工程：`ascendc_library` + raw launch，单 kernel 两 phase 行式调度。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 修复后同一预校验：`PREVALIDATE PASS`，6 种 mode × fp16/bf16 × blockDim=1/4 全部 ok。来源平台：310b；证据等级：tool_observed。
- 最终全量：7 个 pytest 全过，精度汇总 **176/176 PASS**（含 PA_BLK_BNSD / PA_BLK_NZ 全过）。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 未决项：无（根因已追到 `ScatterRow` 守卫位置并经实机复验）。
- 该 bug 只在 `index_len < rows`（即 BLK 模式、`ceil_div_s < S`）时暴露；若测试只覆盖 Norm/PA 不会发现。
- 依赖 `ceil_div_s` 在 host 侧对 mode 4/5 正确计算为 `(S+block-1)/block`；若 host 传错，守卫仍会误判。

## 坏实践

- 不要用“减小 S/换形状”让 BLK 模式的 `index_len == rows` 来回避问题：那改变了算子契约，且掩盖了寻址分支的耦合。
- 不要在失败时先怀疑 DataCopy 偏移或 NZ 子块布局；失败比例 0.625 这种“整行缺失”特征应先检查行级守卫。

## 误诊

- 最初从 `first_bad` 的 `d=32`（NZ 子块第二块）推断是 `ScatterNzK/V` 的分块偏移错或源行错位；实际 NZ 布局下 `cache[cb,t]` 在内存里不是连续一行，`first_bad` 的维度读数会误导。真正线索是“恰好缺 6/8 个 `(b,s)` 逻辑行（元素匹配率因未触碰块而为 0.625）+ 两种 BLK 模式同时失败”，指向共享的 `ib` 守卫。

