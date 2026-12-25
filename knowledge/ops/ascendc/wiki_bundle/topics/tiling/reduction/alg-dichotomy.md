# 二分累加（Dichotomy Addition / Half-Interval）

> 基础接口按 C API 与类型来源（`skill:asc-harness-query-find-kernel-apis`） 选择。DAV_2201 的 UB Vector C API 与 DAV_3510 的 VF Reg C API 不可混用；已删除无等价 C 接口的高阶/队列调用片段，保留分块算法。下文的索引、预算、调度辅助函数不是新增 C API。

**适用场景**: Sum 归约专用，解决顺序累加中大数吃小数的精度问题

**问题**: 顺序累加 `sum = a1 + a2 + a3 + ...` 时，当 sum 已经很大而后续元素很小，小数会因浮点精度被"吃掉"。

**原理**: 用二叉树结构折叠求和，使相近量级的数先相加。

## 核心算法


## 与顺序归约的对比

| 方面 | 顺序累加 局部求和与 partial 合并 | 二分累加 |
|------|-------------------|---------|
| 精度 | 大数吃小数 | 相近量级先加，精度更好 |
| 适用操作 | 仅 Sum | 仅 Sum（Max/Min 不受影响） |
| UB 开销 | 无额外 | 原地操作，无额外 buffer |
| 典型场景 | R ≤ VL，量级均匀 | R >> VL，量级差异大 |

## 多行版本（MergeN 模式）

利用 repeat stride 同时对多行做归约（来自 rms_norm / layer_norm 的 `reduce_common.h`）：
