---
type: Runbook
title: "910B2 上 DataCopyPad 的 blockCount 超过 4095 时静默少搬"
description: "Ascend910B2 的 GM→UB 多行搬运在 blockCount=4096 时零行到达，4097 时只到达一行。用带行号的输入和带哨兵的 UB 验证边界，并按合同拆批。"
tags: [task.debugging, topic.data_movement.data_copy, topic.precision]
status: stable
sources:
- resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/data_move/DataCopyPad_GMToUB.md
  role: constraint
created_at: "2026-11-26T08:59:37Z"
updated_at: "2026-11-30T02:33:56Z"
platforms: [a2]
---

# 910B2 上 DataCopyPad 的 blockCount 超过 4095 时静默少搬

在 Ascend910B2、CANN 9.1.0 上，`DataCopyExtParams::blockCount` 的 C++ 类型为 `uint16_t`。[GM→UB 接口文档表 4](../../apis/simd_api/basic_api/memory_vector_compute/data_move/data_copy_pad_gm_to_ub.md#table_gm2ub_pad_4) 给出的 Atlas A2 取值范围是 0～4095。下表记录该型号单个 AIV 的探针结果，每行 32 B，所有测试点都同步成功。超范围时的回绕只在这组测量条件下观察到。

2026-08-25 板测记录节选。GM 源第 k 行填入字节值 `1 + k % 251`，UB 初值为 0x5A。表中到达数按记录中的连续前缀判读；源值恰好等于哨兵的行单独计为歧义，不能单凭该行判定已写入。

| 请求行数 | 0 | 1 | 4094 | 4095 | 4096 | 4097 | 5000 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 到达行数 | 0 | 1 | 4094 | 4095 | 0 | 1 | 904 |
| 首个未到达行（从 0 起） | 0 | 1 | 4094 | 4095 | 0 | 1 | 904 |
| 流同步返回码 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

**最小复核方法（伪代码）**。在同一 AIV 上，每个请求单独启动一次。GM 源、UB 和 GM 回读区均按 32 B 对齐并容纳 5000 行（160000 B）。为消除上述歧义，复核时可用 0 填充整个 UB，保留非零的逐行 GM 源值。按以下顺序执行，并同步各次初始化、搬运和写回：

```text
DataCopyPad(ub, gm_src, DataCopyExtParams{n, 32, 0, 0, 0}, no_padding)
等待 GM→UB 完成
用普通连续搬运将 ub[0:160000 B] 全部写到 gm_out
记录流同步返回码；成功时逐行比较 gm_out 与 gm_src，同时检查其余行仍为 0
```

0 行和 1 行分别校验未写入及单行写入路径。业务代码应在转为 uint16_t 前按每批最多 4095 行拆分，按实际行距推进地址，再比较完整输出。
