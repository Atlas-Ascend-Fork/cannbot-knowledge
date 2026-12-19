---
type: Concept
title: "Copy、flag、mutex 与流水同步"
description: "数据搬运、同核 flag、跨核 flag、mutex、barrier 和流水循环的使用边界。"
tags: [task.implementation, topic.data_movement.data_copy, topic.implementation.synchronization]
status: stable
sources:
- resource: https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/docs/en/api/language/data_movement.md
- resource: https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/docs/en/api/language/sync.md
- resource: https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/docs/en/api/language/scopes.md
- resource: https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/examples/python/tla_dsl/tla/kernel/vec/basic_vadd/basic_vadd.py
- resource: https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/catlass/core_api.py
- resource: https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/catlass/params.py
created_at: '2026-08-10T00:00:00Z'
updated_at: '2026-08-29T00:00:00Z'
platforms: ['950']
verified:
- {by: "process:catlass-dsl-source-audit", at: '2026-08-10T00:00:00Z'}
- {by: "process:catlass-dsl-source-audit", at: '2026-08-29T00:00:00Z'}
---
# Copy、flag、mutex 与流水同步


## 接口与概念

`copy(dst, src, params=None)` 表达存储层级间搬运。[^api] 同步接口包括
`flag`/`set_flag`/`wait_flag`、`cross_flag`/`cross_core_set_flag`/
`cross_core_wait_flag`、`pipe_barrier`、`mutex`、显式 lock/unlock 和
`mutex_guard`。[^sync-api] 当前源码中的 `tla.range` 只支持 Python range 的一至三个位置
参数；生成 API 文档里的 `prefetch_stages` 与 `pipelining` 已与实现漂移，不能
作为当前接口使用。[^range-api][^core]

## 用法

### 同核 flag

```python
ready = tla.flag("ready", tla.pipes.MTE2, tla.pipes.VECTOR)
done = tla.flag("done", tla.pipes.VECTOR, tla.pipes.MTE3)
with tla.vector():
    tla.copy(ub, gm)       # MTE2
    tla.set_flag(ready)
    tla.wait_flag(ready)   # VECTOR consumes UB
    with tla.vec.func(mode="simd"):
        ub.store(tla.exp(ub.load()))
    tla.set_flag(done)
    tla.wait_flag(done)    # MTE3 consumes UB
    tla.copy(gm_out, ub)
```

### Cross flag

```python
fix_done = tla.cross_flag("fix_done", mode=2)
with tla.cube():
    tla.copy(ub_from_l0c, l0_c)
    tla.cross_core_set_flag(fix_done, tla.pipes.FIX)
with tla.vector():
    tla.cross_core_wait_flag(fix_done, tla.pipes.VECTOR)
    with tla.vec.func(mode="simd"):
        out.store(ub_from_l0c.load())
```

### Mutex

```python
buffer_mutex = tla.mutex(resource="shared_ub", id=0)
with tla.vector():
    with tla.mutex_guard(buffer_mutex):
        tla.copy(ub, gm)
    with tla.mutex_guard(buffer_mutex):
        with tla.vec.func(mode="simd"):
            ub.store(tla.neg(ub.load()))
```

## 代码模式

### Copy 参数

```python
# UB -> GM 累加而非覆盖
tla.copy(
    gm_out,
    ub,
    tla.params.CopyUbToGmParams(
        atomic_mode=tla.params.AtomicMode.ADD,
    ),
)

# L0C -> UB，按 M 方向 split
tla.copy(
    ub,
    l0_c,
    tla.params.CopyL0C2DstParams(
        unit_flag=0b11,
        l0c2ub_mode=tla.params.L0C2UBMode.SPLIT_M,
    ),
)
```

### Local memory barrier

`local_mem_bar` 只允许在 `tla.vec.func` 中使用，参数是明确的访问类型：

```python
with tla.vec.func(mode="simd"):
    ub.store(values)
    tla.local_mem_bar(
        tla.params.MemType.VEC_STORE,
        tla.params.MemType.VEC_LOAD,
    )
    reloaded = ub.load()
```

`CopyUbToGmParams`、`CopyL0C2DstParams`、`AtomicMode`、`L0C2UBMode` 与
`MemType` 的有效枚举和值由 params 模块约束。[^params]

`AtomicMode` 支持 `ADD`、`MAX`、`MIN` 三种落盘模式：累加用 `ADD`，求最大值/最小值
归约落盘用 `MAX`/`MIN`。三路以上 atomic 落盘时注意每路的写序与同步，避免跨核
读到部分更新。

`copy` 还接受 kwonly 的 `cache_policy`（`tla.params.CachePolicy`）控制 L2 cache
策略（`DISABLE`/`NORMAL`），**要求 src 或 dst 至少一端为 GM**，两端都不是 GM 时抛
`TlaLoweringError`；参数只接受该枚举实例。

VADD 源码同时给出 flag、mutex 和 `mutex_guard` 三种同步写法。[^vadd]

## 约束

- flag 的 producer/consumer pipe 必须与实际操作一致。
- cross flag 用于 Cube/Fix/Vector 等跨核域协作；pipe 在 set/wait 调用处指定。mode 4
  还要求各端显式传 `aiv_id=0` 或 `aiv_id=1`，不可替代普通同核依赖。
- `mutex_guard` 的 body 必须包含可推断 pipe 的 `copy` 或 `mmad`。
- 同一个 guard 内不能混入无法唯一推断 pipe 的不兼容访问。
- atomic add 要求输出初值和 reference 都采用累加语义。
- barrier 是强同步；不能把它当作性能默认值。

## 失败表现

- `mutex_guard body must emit ...`：guard 内没有可推断 pipe 的 copy/MMAD/vector。
- `unsupported src and dst`：`local_mem_bar` 使用了未编码的 `MemType` 组合。
- 缺同步可产生旧数据、覆盖或竞态；错误 producer/consumer pipe 可能等待不匹配。
- 过度 barrier/mutex 通常正确但会压缩重叠空间。

## 验证方法

用 TLAIR 检查 set/wait 配对及 pipe，运行同步相关 pytest/lit，再以多 tile
边界 case 检查数据依赖。性能选择必须通过 benchmark/profile 另行确认。

[^api]: <https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/docs/en/api/language/data_movement.md> 固定提交 API 文档中的 `tla.copy` 与 Tensor load/store 接口。
[^sync-api]: <https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/docs/en/api/language/sync.md> 固定提交 API 文档中的 flag、cross flag、pipe barrier、mutex 与 local mem barrier 接口。
[^range-api]: <https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/docs/en/api/language/scopes.md> 固定提交 API 文档中的 `tla.range` 与 `tla.range_constexpr` 接口。
[^vadd]: <https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/examples/python/tla_dsl/tla/kernel/vec/basic_vadd/basic_vadd.py> 固定提交 VADD 示例中的 flag、mutex、guard 与 barrier 数据流。
[^core]: <https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/catlass/core_api.py> 固定提交 Core API 中当前同步与 range 实现。
[^params]: <https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/catlass/params.py> 固定提交 params 模块中的 copy 参数与 `MemType`。
