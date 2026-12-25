# Welford Online 算法（在线单遍）

> 基础接口按 C API 与类型来源（`skill:asc-harness-query-find-kernel-apis`） 选择。DAV_2201 的 UB Vector C API 与 DAV_3510 的 VF Reg C API 不可混用；已删除无等价 C 接口的高阶/队列调用片段，保留分块算法。下文的索引、预算、调度辅助函数不是新增 C API。

**适用场景**: 分载模式下需要流式计算两个相关统计量（如 mean + variance），单遍扫描完成。

**优势**: 单遍扫描（vs TwoPass 两遍）、数值稳定性好、支持分组并行合并。

---

## 核心更新公式

```
初始: mean = 0, M2 = 0, count = 0

对每个新元素 x:
    count += 1
    delta1 = x - mean           ← 旧偏差
    mean = mean + delta1/count  ← 增量更新均值
    delta3 = x - mean           ← 新偏差
    M2 = M2 + delta1 * delta3   ← 增量更新方差

最终: var = M2 / (count - correction)
```

## 两组合并公式

当多个核或多个分组各自计算了局部 (mean, M2, count) 后，合并为全局结果：

```
合并 (mean_a, M2_a, count_a) 和 (mean_b, M2_b, count_b):

count_total = count_a + count_b
delta = mean_b - mean_a
mean_total = mean_a + delta * count_b / count_total
M2_total = M2_a + M2_b + delta² * count_a * count_b / count_total
```

## Group Welford（分组合并）

当分载的 chunk 数很大时，每 8 个 chunk 做一次中间合并，防止浮点误差累积。

## 向量化 Welford 更新（C API 实现示例）

DAV_2201 float UB 示例；A_aligned 个通道的 mean/M2 已初始化，输入按行连续，所有缓冲 32B 对齐且范围有效，临时区互不重叠。依赖显式同步；count 是此前累积的样本数，不是 VF mask 计数。

```cpp
for (uint32_t row = 0; row < curLen; ++row) {
    ++count;
    float scale = 1.0f / static_cast<float>(count);
    asc_sub(delta1Buf, x + row * A_aligned, mean, A_aligned);
    asc_sync_pipe(PIPE_V);
    asc_mul_scalar(tmpBuf, delta1Buf, scale, A_aligned);
    asc_sync_pipe(PIPE_V);
    asc_add(mean, mean, tmpBuf, A_aligned);
    asc_sync_pipe(PIPE_V);
    asc_sub(delta3Buf, x + row * A_aligned, mean, A_aligned);
    asc_sync_pipe(PIPE_V);
    asc_mul(tmpBuf, delta1Buf, delta3Buf, A_aligned);
    asc_sync_pipe(PIPE_V);
    asc_add(M2, M2, tmpBuf, A_aligned);
    asc_sync_pipe(PIPE_V);
}
```

supported_dtypes（本示例）: `float`。3510 需在 VF 中以寄存器与 mask 重写同一公式，不能直接复用 UB Vector 原型。来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/vector_compute/vector_arith/`、`asc-devkit: docs/zh/api/SIMD-API/c_api/sync/intra_core_sync/`。

## 与 TwoPass 的选择

| 条件 | 推荐 |
|------|------|
| FullLoad + 两次顺序归约 | TwoPass（第一遍求 A，第二遍用 A 求 B，实现简单） |
| 分载 + 两次相关归约 | Welford（单遍流式，省一轮 IO） |
