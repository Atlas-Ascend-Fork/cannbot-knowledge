---
type: Guide
title: Ascend 950 DSL 实现边界与已验证组合
description: 保留固定 CATLASS 版本下的组合验证记录、失效条件和循环规模约束，不外推为完整支持范围。
tags:
- task.implementation
- topic.implementation.pipeline
status: stable
sources:
- resource: https://gitcode.com/chen-linxin4/cannbot-skills/blob/573e216b8137c2f68e1c0cbb2c71107fbec595e1/ops/catlass-op-develop/references/languages/catlass_dsl/ascend950-board-validated-routes.md
  role: primary
- resource: https://gitcode.com/chen-linxin4/cannbot-skills/blob/573e216b8137c2f68e1c0cbb2c71107fbec595e1/ops/catlass-op-develop/references/languages/catlass_dsl/implementation.md
  role: supporting
created_at: '2026-11-16T16:22:06Z'
updated_at: '2026-11-16T16:56:47Z'
platforms:
- '950'
---

# Ascend 950 DSL 实现边界与已验证组合

本页迁入固定来源中已记录的组合验证结果，不表示此次迁移重新执行了上板实验，也不是支持白名单。
固定环境为 `target_architecture=ascend950`、CATLASS
`60524ac206c3027124f5b3ce8b1e5c6879eca1ba` 和纯 CATLASS DSL。版本、执行域、地址空间、
layout、dtype、shape、物理容量或同步消费者任一不一致时均视为证据未命中，但不表示当前版本不支持。
精确匹配的已有结果可作为组合证据，仍须执行当前算子的定向精度验证；是否补充探针由调用方流程判断。

## 已验证组合

| 组合 | 已验证条件 | 结论 |
| --- | --- | --- |
| RINT + PACK | BF16/FP16 halfway 值各 64 个，`CAST_RINT` 后使用 `DIST_PACK_B32` | 位级比对无差异 |
| 稳定 TopK | `n=32`、`k=8`，覆盖唯一值、阈值平局和全相等输入 | 输出精确匹配 |
| squeeze + 位操作 | 64 元素，`squeeze + arange + CAST_ROUND + bitwise_or` | 编译、启动和精度通过 |
| Cube/Vector 缓冲复用 | 1 block、2 group、2 tile，MMAD、L0C split、CrossCore 与 MTE3/VECTOR 组合 | 输出无差异 |
| 多 block group 映射 | 2 block、2 group、2 tile，每组使用可区分输入 | 输出行映射无差异 |
| RINT/PACK → TopK | 32 元素、`k=8`，两阶段真实设备启动 | 输出无差异 |
| 逻辑 shape/物理容量 | 逻辑 `M=1`、物理 `M=16`，`RowMajor → zN → zN → L0Clayout` | 只消费有效行时通过 |
| consumer pipe wait | 单槽 `FIX → GM → MTE2 → UB → MTE3`，覆盖直接 MTE2 wait 和 VECTOR→MTE2 桥接 | 两种同步方式均通过 |
| 同 kernel GM 可见性 | `VECTOR → MTE3 → MTE2 → VECTOR` 完成链，32 元素、TopK 8 | 编译、启动和精度通过 |
| Constexpr 资源作用域 | `use_topk=True/False` 的 buffer、flag、循环和消费者均在各自分支 | 两个特化均通过 |
| 分块大 TopK | SIMT 每轮合并 512 个新候选与最多 512 个保留候选，1024 元素 bitonic merge；`k=511/512`，每行最多 64 个动态 chunk | 纯 DSL 单 kernel 编译、启动；唯一值、阈值平局和全相等 key 的选择语义通过 |
| RINT/PACK → 分块大 TopK | SIMD 中 FP32 有效 mask 控制数值窄化，BF16/FP16 `CAST_RINT` 后改用目标 dtype 全 mask 执行 `DIST_PACK_B32`，结果交给 SIMT 1024 元素 merge | BF16/FP16 集成路径编译、启动和位模式选择语义通过 |
| 固定 Cube 物理 tile + 逻辑尾块 | MMAD 和 L0C scratch 固定为 16×16 物理容量，逻辑行/列尾块只消费有效区；逐 tile 复用 scratch | 最小尾块、非 16 对齐逻辑块和完整 16×16 tile 精度通过 |
| 双 AIV CrossCore 握手 | AIC 逐 tile 向 AIV0/AIV1 发布 ready；AIV0 消费并累加，AIV1 配对同步；两个消费者均返回 free 后复用 slot，退出前 drain | 多 tile、多 group、尾 tile 和空任务配对均无死锁，精度通过 |

## 组合级证据边界

- 证据匹配只按表中的 API 组合及其版本、执行域、地址空间、layout、dtype、shape、物理容量和同步消费者
  判断是否命中；某个算子的 case 数量、dtype 分布和 workload 构成不属于路由条件，也不形成通用结论。
- 该证据只确认固定版本和精确组合下的编译、启动、同步闭合和精度语义，不形成性能通过结论。
- 可复用对象仅为表中的 API 组合与边界；原算子的公式、接口、workload 和实现源码不是公共知识，
  不得据此读取或复用历史算子实现。
- 候选规模、chunk 大小、保留数、物理 tile、消费者数量或完成链任一变化时视为证据未命中；继续依据
  同版本官方 API 文档和 examples 实现并执行当前算子的 focused test。

## 明确拒绝与边界

- `GM RowMajor BF16 → L1 zNUnAlign` 直接搬运在固定环境中编译拒绝，不能从 layout 名称推断可用。
- SIMT `Int32` 标量不能直接传给 SIMD `bitwise_and`；VectorSSA/MaskSSA 与标量 SSA 不可混用。
- 除“分块大 TopK”精确组合外，超过 512 个元素的直方图、squeeze 和其它较大 UB 状态未形成支持证据；
  mixed AIC/AIV 也只覆盖表中固定 16×16 scratch 与双 AIV ready/free 完成链。
- `tla.range` 动态循环中的 Tensor/SSA 绑定不得跨动态作用域隐式复用；跨循环数据通过显式存储交接，
  或在消费者作用域重新构造 view。连续动态阶段使用独立 Python 绑定名。
- SIMT `sync_threads` 必须由 thread block 中所有线程一致到达，不能放在按 `thread_idx` 分流的分支内部。
- `tile_view` 的源 Tensor rank 必须与目标 shape/layout rank 一致；逻辑尾块使用固定物理容量和有效 mask，
  不能用降 rank view 代替物理 tile。
- host 上两次 launch 之间的同步不能证明同一 kernel 内 GM 回读可见性。
- 本页只用于复用已测组合，不替代当前算子的 focused test，也不能把相似组合外推为已支持。

## 循环规模与实现约束

工作量、序列长度、候选数等完整范围使用 `tla.range` 或动态外层配合小固定 tile；
`tla.range_constexpr` 留给小固定 tile、lane 或短固定维度，避免按大 shape 静态展开。
这一实现约束来自配套实现参考，不将它与上表的固定组合实测结果混为一项验证；
具体语法和编译行为仍需核对所用版本。范围、布局或同步条件变化后不能沿用旧组合结论。
