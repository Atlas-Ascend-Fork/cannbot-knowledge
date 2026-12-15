---
type: "Runbook"
title: 运行时 K tile 128 探针 9/10 失败已退役
description: 把 K 分块从编译期 64 改成运行时可传 128，同一二进制在 K=64 上 10/10、K=128 上 1/10（误差 0.44~0.59）；逐块搬运/装载参数与 K 不匹配，路线判负。
tags: [task.debugging, topic.compilation, topic.programming_model.execution_unit.cube]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_load/DataCopy_GMToL1_ND2NZ.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_load/LoadData_2D.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/mmad_compute/Mmad.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-07T15:49:00Z'
platforms: ["310p"]
---

# 运行时 K tile 128 探针 9/10 失败已退役

## 现象

310P 上的 raw Cube 线性层（`TM=64`、`TN=128`、`TK=64`、FP16 操作数 + FP32 L0C）想把 K 分块提到 128，以减少深 K 形状的 K 循环次数。做法是把 K 分块从编译期常量改成运行时参数：kernel 多一个 `int32_t tk`，`kbN = Kp / tk`、`ndA.dValue = tk`、`mmad.k = tk` 等全部跟着换，默认值仍是 64，用环境变量 `OP80_LINEAR_TK` 做单变量 A/B。

静态检查先做了：全 50 个形状里 `Kp`（第一投影与两个门投影的收缩维，都按 64 向上取整）都是 128 的倍数，K=128 不需要尾块或掩码。

然后跑代表集 10 例，K=128：

```
case 1  err=5.8844e-01  FAIL      case 7  err=5.4550e-01  FAIL
case 4  err=5.7950e-01  FAIL      case 8  err=5.8187e-01  FAIL
case 6  err=4.4433e-01  FAIL      case 9  err=5.8772e-01  FAIL
case 11 err=5.7426e-01  FAIL      case 19 err=4.8573e-01  FAIL
case 49 err=5.8081e-01  FAIL      case 0  err=7.4923e-04  PASS
```

即 **1/10**，误差全部 0.44~0.59（接近"只算了一半 K"的量级）。

## 适用场景

- 工程形态：kernel 直调；raw Cube（`Nd2Nz` + `LoadData` + `Mmad`）。
- API 路径：`Nd2NzParams.dValue`、`LoadData2DParams`、`MmadParams.k`，以及 L1/L0 缓冲尺寸 `MAX_TM*MAX_TK`。
- 验证过的平台与 CANN 版本：Ascend310P3（DAV_2002/dav-m200）+ CANN 9.1.0。
- 适用粒度：same_operator（同一 kernel 的分块参数）。
- 路线优先级：**banned**——本算子的这条 linear kernel 不要用 K=128；K 固定 64。
- 明确不适用 / 未验证：换用 `Matmul` 高阶 API（而不是裸 `Mmad` + 手写 `Nd2Nz`/`LoadData`）时 K 分块上限不同，本卡的结论不迁移。

## 尝试（attempt）

把 K 从常量改成运行时参数（节选，均为逐步改动）：

```cpp
constexpr int32_t MAX_TK = 128;
```

```cpp
    int32_t jobs, int32_t outF16, int32_t tm, int32_t tn, int32_t tk) {
```

```cpp
    const int32_t kbN = Kp / tk;
```

```cpp
    pipe.InitBuffer(l1aBuf, MAX_TM * MAX_TK * sizeof(half));
    pipe.InitBuffer(l1bBuf, MAX_TN * MAX_TK * sizeof(half));
```

```cpp
    ndA.dValue = tk;
```

```cpp
    mmad.k = tk;
```

host 侧加 `OP80_LINEAR_TK` 环境变量并透传到 kernel，默认 64。

## 观测（observation）

- K=128 代表集：1/10 通过，九例误差 `4.4433e-01`~`5.8844e-01`（`case 0` 恰好通过）（来源平台：310p；证据等级：tool_observed）。
- 同一二进制 K=64 对照：10/10 通过（来源平台：310p；证据等级：tool_observed）。
- 静态前提检查：全 50 形状的 `Kp` 均为 128 的倍数，排除尾块/掩码因素（来源平台：310p；证据等级：tool_observed）。
- UB/L0 预算检查：`TM=64, TK=128, TN=128` 时 L0A 16KiB、L0B 32KiB、L0C 32KiB、UB 工作区约 80.5KiB，未越界（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 判负：本算子的裸 `Mmad` 路径 K 只能取 64。误差量级（约 0.5，接近"少算一半 K"）说明 `K=128` 时 K 循环的搬运/装载与 MMA 的 K 语义没有对齐，而不是精度问题；由于该实验收益不足以支撑继续排查，直接退役。
- 处置方式：不只是"默认 64、仍允许 128"，而是**把 K 参数化整段删除**（从检查点恢复 kernel 文件并恢复 `constexpr int32_t TK = 64;`），避免把已知错误的开关留在交付源码里。
- 未决项（优先）：机制层未定——是 `Nd2Nz.dValue=128` 与 `LoadData2D` 的 `dValue` 上限冲突、还是 `MmadParams.k` 与 L0 布局的 K 对齐约束，需要单独写"只跑一次 Mmad"的最小探针分别改三个 k 相关参数来区分。

## 预防

- 改分块参数前，先把"K 相关的三处参数"列清楚（GM→L1 的 `dValue`、L1→L0 的 `LoadData` 参数、`MmadParams.k`），只改其中一处就做一次单例探针，不要三处一起改再跑 10 例。
- 探针选例要包含"K 最小的案例"（本例 `case 0` 是唯一通过的，说明小 K 时错误被掩盖），否则容易得到"部分通过"的错觉。

## 验证信号

来源：310P 上深 K 变体的 K 分块 A/B 实验（独立 `build_k` 目录 + 独立符号链接候选目录，避免污染正在采集的二进制）。

- K=128：1/10 通过，误差 `4.4433e-01`~`5.8844e-01`（来源平台：310p；证据等级：tool_observed）。
- K=64（同二进制）：10/10 通过（来源平台：310p；证据等级：tool_observed）。
- 移除 K 参数化后的版本：全量主精度 50/50、确定性 7/7、深 K 案例保持门内（来源平台：310p；证据等级：tool_observed）。

## 坏实践

- 用"静态检查通过（Kp 是 128 倍数）+ 预算不越界"作为放行理由直接跑全量：这两个条件都不足以证明 `K=128` 的搬运/装载语义正确。
- 把错误开关保留为"默认可关"：该工程明确选择整段删除，因为下游很容易误开。
