---
type: Concept
title: "arch 底层原语（warp 协作、cache 维护、控制寄存器）"
description: "tla.arch 命名空间暴露约 50 个底层原语：warp 投票/lanemask/shuffle/归约、DCCI cache 维护、DCache bypass、控制寄存器与 SIMT 原子；多数只在 SIMT vec.func region 内有效。"
tags: [task.lookup, topic.programming_model, topic.programming_model.execution_model.simt]
status: stable
sources:
- resource: https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/catlass/core_api.py
- resource: https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/catlass/params.py
- resource: https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/examples/python/tla_dsl/dsl_tutorials/dcache_maintenance/dcache_maintenance.py
- resource: https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/examples/python/tla_dsl/dsl_tutorials/vector_simt_ops/warp_lane_queries/warp_lane_queries.py
created_at: '2026-12-04T00:00:00Z'
updated_at: '2026-12-04T00:00:00Z'
platforms: ['950']
verified:
- {by: "process:catlass-python-kernel-run-audit", at: '2026-12-04T00:00:00Z'}
---
# arch 底层原语（warp 协作、cache 维护、控制寄存器）

## 接口与概念

`tla.arch` 命名空间提供约 50 个底层原语。这些成员通过 `_Namespace`
的 `__getattr__` 动态解析（`dir(tla.arch)` 列不出来），调用形式为
`tla.arch.<name>(...)`。它们按功能分五组：

| 组 | 成员 | 语义 |
| --- | --- | --- |
| warp 协作 | `lane_idx()`、`warpsize()`、`activemask()`、`lanemask_eq/lt/le/gt/ge()`、`vote_all_sync`、`vote_any_sync`、`vote_ballot_sync`、`shuffle_sync`、`shuffle_sync_up`、`shuffle_sync_down`、`shuffle_sync_bfly`、`warp_reduce_sync` | warp 级投票、掩码、shuffle 与归约 |
| 位计数 | `bcnt0`、`bcnt1`、`clz`、`sff0`、`sff1` | 位扫描与前导/尾随零计数 |
| cache 维护 | `dcci_cacheline`、`dcci_cachelines`、`dcache_prefetch`、`icache_prefetch`、`get_icache_prefetch_status`、`load_bypass_dcache`、`store_bypass_dcache` | DCache 行失效/预取与旁路读写 |
| 控制与系统 | `get_ctrl`、`set_ctrl`、`get_ar`、`clear_ar`、`get_system_cycle`、`dci`、`get_datablock_size_in_bytes`、`get_vec_len_in_bytes`、`get_dyn_ub`、`sub_block_num`、`sub_exp` | 控制寄存器、系统 cycle、块编号查询与动态 UB 区取址 |
| SIMT 原子/数学 | `atomic_add`、`atomic_exch`、`axpy`、`inplace_mul_add`、`mul_inplace_add`、`muls_cast`、`sub_abs` | 标量原子与融合数学 |

### lanemask 与 activemask 的区别

两者都返回 `UInt32` lane 掩码，但取值依据不同：

| | `activemask()` | `lanemask_eq/lt/le/gt/ge()` |
| --- | --- | --- |
| 取值依据 | **调用点实际活跃性**：bit j 置位当且仅当 lane j 正在执行该指令 | **lane 编号比较**：按 `j` 与 `lane_idx()` 的大小关系置位 |
| 非活跃/未启动 lane | 贡献 0 | **仍计入**（位置 0–31 全覆盖） |
| 分支发散 | 各分支观察自己的活跃集 | 与分支无关，恒定 |
| 同步 | 不提供 | 不提供 |

`lanemask_lt()` 即"本 lane 之前的所有 lane"掩码，可直接用于前缀型计算；
`activemask()` 反映指令实际执行情况，**不可当作同步保证或持久成员掩码**——
后端可能把相同的分支体重新收敛（reconverge）。

### cache 维护的域选择

`dcci_cachelines` 的目标域由 `tla.params.DcciTarget` 指定：

- `ALL`（0）/ `GM_L2`（2）/ `ST_ATOMIC`（3）可用；
- **`UB`（1）会被 API 拒绝**：原生整 UB 形式是 AIV-only，且依赖 CTRL[49] 开启
  UB dcache；
- `GM_L2` 是原生 `OUT` 的公开拼写，失效的是**本核 dcache 中按 GM 寻址的行**，
  名字不承诺同时刷共享 L2。

`get_icache_prefetch_status` 返回 `tla.params.ICachePrefetchStatus` 的具名状态码
（`COMPLETE`=0 / `INCOMPLETE`=1）。

## 用法

SIMT region 内查询 lane/warp（官方样例 `warp_lane_queries.py`）：

```python
with tla.vector():
    with tla.vec.func(mode="simt", thread_block_dim=48):
        tid, _, _ = tla.arch.thread_idx()
        lanes[tid] = tla.arch.lane_idx()
        sizes[tid] = tla.arch.warpsize()
    tla.pipe_barrier(tla.pipes.ALL)
```

cache 维护（官方样例 `dcache_maintenance.py`，支持 vector 与 cube 两侧）：

```python
with tla.vector():
    probe[0] = tla.Int32(DIRTY)
    tla.arch.dcci_cacheline(probe.ptr)        # 按地址失效 cache 行
```

只读系统查询可在 SIMD/SIMT 内取值后写回：`get_vec_len_in_bytes` 实测（950DT）
返回 256。

## 代码模式

- lane 均匀性：`thread_idx()` 返回三元组 `(x, y, z)`；`lane_idx()` 是 warp 内编号。
- `dcci_cacheline` 接受指针（可用 `ptr + offset` 定位具体元素所在行）。

## 约束

- 多数原语只在 `tla.vec.func(mode="simt")` region 内有效；region 外调用按
  lowering-only API 报错。
- `warpsize` 实测为 32；不要把 warp 宽度写成编译期常量假设以外的值。
- warp 协作类（vote/shuffle/reduce）语义按线程自身 lane 求值，不自动跨 block。
- `_sync` 后缀**不提供内存屏障**，也不强制源分支保持发散——等价分支体可能被后端
  重新收敛；需要跨 warp 同步时用 `sync_threads()`。
- `lanemask_*` 覆盖 0–31 全部位置（含未启动 lane），与 `activemask()` 的活跃性语义
  不同，不可互换。
- `DcciTarget.UB` 被 `dcci_cachelines` 拒绝；`GM_L2` 不保证刷共享 L2。
- cache 一致性原语不替代流水同步：DMB/flag/mutex 的职责不变。

## 失败表现

- region 外调用：`only available in lowered Tla IR`。
- 把 `dir(tla.arch)` 当导出清单：动态属性不列出，需查 Core API 文档或源码。
- `dcci_cachelines(target=DcciTarget.UB)`：域不被接受（AIV-only + 依赖 CTRL[49]）。

## 验证方法

官方样例 `dsl_tutorials/vector_simt_ops/warp_lane_queries` 与
`dsl_tutorials/dcache_maintenance` 在目标环境实跑；只读查询
（`lane_idx/warpsize/get_vec_len_in_bytes`）可用最小 kernel 写回校验。

接口行为以固定提交的实现为准。[^api][^params]

[^api]: <https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/catlass/core_api.py> 固定提交（v2.3.0）的 `catlass/core_api.py` 实现。
[^params]: <https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/catlass/params.py> 固定提交（v2.3.0）的 `catlass/params.py` 中 `DcciTarget` 与 `ICachePrefetchStatus` 定义。
