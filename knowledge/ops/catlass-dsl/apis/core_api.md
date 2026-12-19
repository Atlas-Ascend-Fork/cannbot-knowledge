---
type: API
title: "CATLASS Python Core API"
description: "Shape、coord、stride、layout、tensor、tile、copy、MMAD 与 vector API 的开发索引。"
tags: [task.lookup, topic.implementation.api_layer, topic.programming_model]
status: stable
sources:
- resource: https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/docs/en/api/language/index.md
- resource: https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/docs/en/api/language/system.md
- resource: https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/catlass/core_api.py
- resource: https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/catlass/runtime.py
- resource: https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/catlass/params.py
created_at: '2026-08-10T00:00:00Z'
updated_at: '2026-08-29T00:00:00Z'
platforms: ['950']
verified:
- {by: "process:catlass-dsl-source-audit", at: '2026-08-10T00:00:00Z'}
- {by: "process:catlass-dsl-source-audit", at: '2026-08-29T00:00:00Z'}
---
# CATLASS Python Core API


## 接口与概念

`catlass.core_api.__all__` 与 runtime 的 `_CORE_API_EXPORTS` 共同定义当前 Core
API 面。生成版 Kernel API 文档解释公共接口；下面的清单以源码导出表、实际签名和
参数检查为准。[^api][^core][^runtime]

包名为 `ascend-catlass`；版本探测用 `importlib.metadata.version("ascend-catlass")`。
`__all__` 为 91 项。

### 完整 API 清单

#### 结构、Tensor 与指针

| API | 签名或对象 | 用途 |
| --- | --- | --- |
| `make_shape` | `make_shape(*components)` | 构造可嵌套 `TlaShape` |
| `make_coord` | `make_coord(*components)` | 构造与 shape 同结构的坐标 |
| `make_stride` | `make_stride(*components)` | 构造物理 stride |
| `make_layout` | `make_layout(shape, stride, *, origin_shape=None, layoutTag=None)` | 组合 shape/stride/layout tag |
| `make_layout_with_tag` | `make_layout_with_tag(shape, dtype, layoutTag=None)` | 按 layout tag 与 dtype 生成 layout |
| `tile_view` | `tile_view(source, shape, coord)` | 按 tile 坐标裁剪 tensor view |
| `get_tile` | `get_tile(tensor, coord, shape)` | 按 coord/shape 取出子 tile |
| `make_tensor` | `make_tensor(ptr, layout, coord=None)` | 从显式 pointer 与 layout 建 tensor |
| `make_tensor_like` | `make_tensor_like(ptr, like, layoutTag=None, dst_dtype=None)` | 复用另一个 view 的结构化元数据 |
| `make_ptr` | `make_ptr(dtype, value, mem_space=AddressSpace.gm, *, assumed_align=None)` | 整数地址转 typed TLA pointer |
| `allocate` | `allocate(shape, dtype, mem_scope, byte_alignment)` | 分配片上本地内存 |
| `recast_ptr` | `recast_ptr(ptr, *, dtype)` | 只改变 pointer 的逻辑 pointee dtype |
| `IndexTree` | 类型别名 | shape/coord/stride 的递归 index 结构 |
| `_Pointer` | pointer wrapper | 支持按元素 offset 的 pointer 运算 |

`make_tensor_like(..., dst_dtype=...)` 在源码中已标记 deprecated；新代码应让
`ptr` 自身携带正确 dtype。[^core]

#### 搬运、打印与同步

| API | 签名 | 用途 |
| --- | --- | --- |
| `copy` | `copy(dst, src, params=None, *, scale=None, cache_policy=None)` | GM/L1/L0/UB 间搬运；`cache_policy` 须至少一端为 GM（详见 params 段）；`scale` 为 L1 OCP `f8e8m0` 共享指数 tile（i8/u8），用于 L1→L0A/L0B 的 MX 加载，目标 tag 为 `tla.arch.zZMxScale`（L0A）或 `tla.arch.nNMxScale`（L0B） |
| `print` | `print(value)`、`print(format, *values)` 或 `print(tensor, length=None)` | region 内打印标量、格式化字符串或 tensor 前缀 |
| `flag` | `flag(name, src_pipe=None, dst_pipe=None)` | 创建同核 pipe flag |
| `set_flag` / `wait_flag` | `(...flag_value)` | 生产/消费 flag |
| `cross_flag` | `cross_flag(name, *, mode=2)` | 创建跨核 flag；mode 支持 0/1/2/4 |
| `cross_core_set_flag` / `cross_core_wait_flag` | `(flag, pipe, aiv_id=None)` | 在操作侧指定 pipe；mode 4 用 `aiv_id` 定位 AIV0/AIV1 |
| `pipe_barrier` | `pipe_barrier(pipe)` | 指定 pipe 的 barrier |
| `local_mem_bar` | `local_mem_bar(src, dst)`，参数为 `tla.params.MemType` | Vector region 内的本地内存依赖 barrier |
| `mutex` | `mutex(resource, id=-1)` | 创建语义资源 mutex |
| `mutex_guard` | `mutex_guard(*mutexes)` | 自动推断 body pipe 的上下文管理器 |
| `mutex_lock` / `mutex_unlock` | `(...mutex_value, *, pipe)` | `catlass.core_api` 的显式加解锁入口 |
| `scatter` | `scatter(dst, src, indices, *, mask=None)`；`indices` 为无符号元素偏移 | 按 lane 把 `src` 散写到 `dst[indices]`，基址须 32B 对齐且 enabled 索引互不重复 |
| `sync_all` | `sync_all()` | MIX kernel（声明 `core_ratio`）的 Cube/Vector 全核同步；AIV-only kernel 用 `sync_all_aiv` |
| `sync_all_aiv` | `sync_all_aiv()` | 纯 Vector kernel 的全 AIV 同步 |
| `data_sync_barrier` | `data_sync_barrier(domain)` | 数据同步屏障；`domain` 必填，取 `tla.params.DsbTarget` |
| `prof_start` / `prof_end` | `prof_start()`、`prof_end()` | kernel 内毫秒级计时区间的一对边界；只支持一对，重复 start 或未配对 end 报错 |
| `prof_scope` | `prof_scope()` | 计时区间的上下文管理器，退出时自动 `prof_end` |

通常通过 `mutex_value.lock(pipe=...)` 和 `mutex_value.unlock(pipe=...)` 使用显式
mutex；`mutex_lock`/`mutex_unlock` 在 `core_api.__all__` 中，但不在顶层 runtime
转发清单中。[^core]

#### 控制流、region 与 Cube

| API | 签名 | 用途 |
| --- | --- | --- |
| `range` | `range(start, end=None, step=None)` | 动态 DSL 循环 |
| `range_constexpr` | `range_constexpr(start, end=None, step=None)` | 前端静态 Python 循环 |
| `cube` | `cube()` | `with tla.cube():` Cube region |
| `vector` | `vector()` | `with tla.vector():` Vector region |
| `vec.func` | `vec.func(*, mode="simd", thread_block_dim=None)` | SIMD vector register 或 SIMT thread region |
| `mmad` | `mmad(acc, lhs, rhs, init_c=None, unit_flag=None, compute_order=M_FIRST, hf32_mode=HF32_DISABLE)` | L0A x L0B 累加到 L0C |
| `mmad_mx` | `mmad_mx(acc, lhs, rhs, init_c=None, unit_flag=None, compute_order=M_FIRST, bias=None)` | MX scale 形态的矩阵乘累加 |

`unit_flag` 仅接受 `0b00`、`0b10`、`0b11`。支持同型 f16/bf16/f32 输入到 f32、任意
f8e4m3fn/f8e5m2 配对到 f32，以及 i8×i8 到 i32；L0C dtype 由这条路由决定。
`compute_order` 接受 `ComputeOrder`，`hf32_mode` 只为 f32 输入选择 HF32 舍入模式。[^core]

#### Vector 构造与算术

| API | 签名摘要 |
| --- | --- |
| `full` | `full(value, dtype)` |
| `arange` | `arange(base=0, *, order="increase", dtype=...)` |
| `add`, `sub`, `mul`, `max`, `min`, `div` | `(lhs, rhs, *, mask=None)`；支持 vector/vector 及受支持的 scalar 形式 |
| `exp`, `log`, `sqrt`, `abs`, `neg` | `(operand, *, mask=None)`；其中前四项支持受约束的 SIMT scalar 分派 |
| `where` | `where(mask, x, y)` |
| `squeeze` | `squeeze(src, mask, *, record_nbytes=None)`；按 mask 压缩为前缀索引 |
| `unsqueeze` | `unsqueeze(mask, dtype)`；`squeeze` 的逆映射，lane i 为 mask 中 `< i` 的活跃位数 |
| `interleave`, `deinterleave` | `(src0, src1) -> (VectorSSA, VectorSSA)` |
| `gather` | `gather(x, y, *, mask=None)`；从 UB tensor 按 vector index 读取 |
| `cmp` | `cmp(lhs, rhs, mode, *, mask=None) -> MaskSSA` |
| `relu`、`prelu`、`leaky_relu` | `(src, *, mask=None)`；激活族 |
| `addc`、`subc` | `(lhs, rhs, carry_in, *, mask=None) -> (result, carry_out)`；带进位/借位的 64-lane i32/u32 算术，第三参 `carry_in: MaskSSA` 为进位/借位输入 |
| `mull` | 长整型乘法 |
| `ceil_div` | `ceil_div(num1, num2)`；整数向上取整除法，除零返回 0 |
| `trap` | 触发设备陷阱 |
| `bitwise_not` | `bitwise_not(operand, *, mask=None)` |
| `bitwise_and`, `bitwise_or`, `bitwise_xor` | `(src0_reg, src1_reg, *, mask=None)` |
| `shift_left`, `shift_right` | `(source, shift, *, mask=None)` |
| `histograms` | `histograms(src, dst, params, mask=None)`；参数对象 `HistogramsType` / `HistogramsBinType` |
| `pack`, `unpack` | `pack(src, *, part)`、`unpack(src, *, part)`；按 `RegPart` 分部位打包/解包 |
| `fast_div_get_divisor` | `fast_div_get_divisor(divisor)`；生成 `FastDivDivisor` 快速除法因子 |

#### Mask、VectorSSA 与支持对象

| API/对象 | 成员 |
| --- | --- |
| `create_mask` | `create_mask(*, pattern, dtype=Float32) -> MaskSSA` |
| `update_mask` | `update_mask(true_shape, dtype=Float32) -> (MaskSSA, remaining)` |
| `mask` | `ALL`, `ALLF`, `VL1`, `VL2`, `VL3`, `VL4`, `VL8`, `VL16`, `VL32`, `VL64`, `VL128`, `M3`, `M4`, `H`, `Q` |
| `VectorSSA` | 算术运算符、`reduce(kind, *, mask, init_value=None, reduction_profile=None)`、`to(dst_type, params, mask=None)` |
| `MaskSSA` | vector predicate SSA wrapper |
| `ReductionOp` | reduction kind 枚举 |
| `vec` | 提供 `vec.func(mode="simd")` 与 `vec.func(mode="simt", thread_block_dim=...)` |
| `pipes` | 流水线 token：`MTE1`、`MTE2`、`MTE3`、`CUBE`、`FIX`、`SCALAR`、`VECTOR`、`ALL` |
| `arch` | layout tag、block 索引、容量查询与底层原语 namespace |
| `LocalmemAllocator` | 片上内存 allocator |
| `TlaCoreAPIError` | 用户 API 前置条件异常 |
| `dsl_user_op` | Core API lowering 装饰器；算子代码通常不直接调用 |

`tla.pipes` 提供流水线 token：`MTE1`、`MTE2`、`MTE3`、`CUBE`、`FIX`、
`SCALAR`、`VECTOR`、`ALL`。`arch` 的公开成员为 layout tag（`RowMajor`、
`ColumnMajor`、`zN`、`nZ`、`zNUnAlign`、`L0Clayout` 等）、`block_idx()`、
`sub_block_idx()`、`block_num()`、`thread_idx()`、`sync_threads()`、
`thread_block_dim()` 和 `get_capacity_in_bytes(mem_scope)`。thread 三项只在 SIMT
`vec.func` 内有效；容量查询接受 `tla.AddressSpace.l1/l0a/l0b/l0c/ub`，在 Host 或
kernel trace 期返回 Python 常量。[^arch-ref][^core]

`arch` 命名空间另有约 50 个底层原语（`__getattr__` 动态解析，`dir()` 不
列出）：warp 协作（`lane_idx()`、`warpsize()`、`activemask()`、
`lanemask_eq/lt/le/gt/ge()`、`vote_all_sync/any_sync/ballot_sync`、
`shuffle_sync/_up/_down/_bfly`、`warp_reduce_sync`）、位计数（`bcnt0/bcnt1`、
`clz`、`sff0/sff1`）、cache 维护（`dcci_cacheline/_s`、`dcache_prefetch`、
`icache_prefetch`、`load_bypass_dcache/store_bypass_dcache`）、控制与系统
（`get_ctrl/set_ctrl`、`get_ar/clear_ar`、`get_system_cycle`、
`get_datablock_size_in_bytes`、`get_vec_len_in_bytes`、
`get_icache_prefetch_status`、`sub_block_num`、`sub_exp`）、SIMT 原子与数学
（`atomic_add/atomic_exch`、`axpy`、`inplace_mul_add`、`muls_cast`、`sub_abs`）。
多数只在 SIMT `vec.func` 内有效；用法与语义详见 `arch` 底层原语条目。
实测（950DT）：`lane_idx`/`warpsize`（=32）/`get_vec_len_in_bytes`（=256B）可用。

#### params 参数对象与控制枚举

`tla.params` 提供搬运/存储参数包与硬件控制枚举。[^params]

| 对象 | 用途与关键约束 |
| --- | --- |
| `CachePolicy` | L2 cache hint：`DISABLE`（0）/ `NORMAL`（1）。`copy(cache_policy=)` **要求 src 或 dst 至少一端为 GM**，否则 `TlaLoweringError`；只接受该枚举实例 |
| `DsbTarget` | `data_sync_barrier` 存储域：`GM_UB`（0）/ `GM`（1）/ `UB`（2）/ `SEQ`（3）。`UB` 在 `tla.cube()` 内被拒；`GM_UB` **不覆盖** L1/L0A/L0B/L0C |
| `DcciTarget` | `arch.dcci_cachelines` 域：`ALL`（0）/ `UB`（1）/ `GM_L2`（2）/ `ST_ATOMIC`（3）。`UB` 会被 API 拒绝（AIV-only 且依赖 CTRL[49]）；`GM_L2` 只失效本核 GM 行，**不保证刷共享 L2** |
| `PostMode` | 访存后指针推进：`POST_MODE_NORMAL`（`"norm"`）/ `POST_MODE_UPDATE`（`"update"`）/ `POST_MODE_UPDATE_NBYTES`（`"update_nbytes"`）。UPDATE 下 `post_update_stride=0` 表示按 `tile_extent` 推进；有效 stride 须在 `(0, VL]`（`DIST_DINTLV`/`DIST_INTLV` 系列放宽到 `(0, 2*VL]`），交叠与脏 lane 由调用方负责 |
| `CopyGmToUbParams` | GM→UB 打包读行，`compact=True`（950） |
| `CopyPadParams` | DataCopyPad 扩展：`left_padding`/`right_padding` 可同时非零（各自默认 0），静态时 `count * sizeof(T)` 须 ≤ 32B；`padding_value` 类型必须匹配源 dtype；GM→L1 仅 `hif8`（fp8/fp4 关闭） |
| `UnalignMaskStoreParams` | 非对齐 + mask store 组合 |
| `LogAlgo` | `log` 次正规处理：`FLUSH_TO_ZERO`（默认，950 上 f32 正次正规刷零）/ `SUBNORMAL`（软件序列保留） |
| `ReduceMode` | `VectorSSA.reduce` 范围：`INTER_BLOCK`（默认，跨 32B 块归约到单 lane）/ `INTRA_BLOCK`（每块独立，返回打包结果）/ `PAIR_WISE`（相邻 lane 配对求和） |
| `AtomicMode` | copy 原子模式：`ADD` / `MAX` / `MIN` |
| `AtomicFormat` | CTRL 原子格式：`DISABLED`（0）/ `F32`（1）/ `F16`（2）/ `S16`（3）/ `S32`（4）/ `S8`（5）/ `BF16`（6） |
| `AtomicOperation` | CTRL 原子操作：`ADD`（0）/ `MAX`（1）/ `MIN`（2） |
| `ConversionMode` | 转换模式：`SATURATE`（0）/ `TRUNCATE`（1） |
| `OverrideStrategy` | 饱和策略来源：`USE_API`（0）/ `USE_GLOBAL`（1） |
| `CTRLValue` | `arch.set_ctrl` 的 issuer-local 补丁：`atomic_format`、`atomic_operation`、`fp8_as_hifloat8`、`float_saturation`、`ub_dcache`、`fp8_nan_saturation`、`integer_saturation`、`conversion_mode`、`saturation_strategy`；**省略字段保持当前值** |
| `ICachePrefetchStatus` | icache 预取状态码：`COMPLETE`（0）/ `INCOMPLETE`（1） |
| `RegPart` | 寄存器半区选择：`LOW` / `HIGH`；供 `pack` / `unpack` 的 `part` 参数使用 |
| `HistogramsType` | 直方图统计口径：`FREQUENCY`（按值计数）/ `ACCUMULATE`（前缀/CDF 累加） |
| `HistogramsBinType` | `tla.histograms` 写入 u8 域的哪 128 lane 半区：`BIN0` / `BIN1`；语义随 `HistogramsType` 变化 |

压缩 store（`POST_MODE_UPDATE_NBYTES`）前必须先 `squeeze(..., record_nbytes=True)`
让硬件记录字节数，并在该计数被覆盖前发出 store；`post_update_stride` 保持 `0`
并为全部追加数据预留空间。压缩 store 调用返回传入的 window，并共享写偏移与待写
尾部，编译器用最近使用的基地址写尾部。

`UnalignLoadParams` / `UnalignStoreParams` 分别带 `load_dist` / `store_dist`；
`MaskLoadParams` / `MaskStoreParams` 带 `post_mode` / `post_update_stride`。

## 用法

以下模式同时展示 layout、tensor、copy、tail mask 和 vector API：

```python
@tla.kernel
def add_one(mem_x: tla.Tensor, mem_y: tla.Tensor, count: tla.Int32):
    ready = tla.flag("ub_ready", tla.pipes.MTE2, tla.pipes.VECTOR)
    done = tla.flag("vector_done", tla.pipes.VECTOR, tla.pipes.MTE3)
    ptr_x = tla.allocate(64, tla.Float32, tla.AddressSpace.ub, 256)
    ptr_y = tla.allocate(64, tla.Float32, tla.AddressSpace.ub, 256)
    tile_shape = tla.make_shape(64)
    tile_coord = tla.make_coord(tla.arch.block_idx())
    gm_x = tla.tile_view(mem_x, tile_shape, tile_coord)
    gm_y = tla.tile_view(mem_y, tile_shape, tile_coord)
    ub_x = tla.make_tensor_like(ptr_x, gm_x, tla.arch.RowMajor)
    ub_y = tla.make_tensor_like(ptr_y, gm_y, tla.arch.RowMajor)
    with tla.vector():
        tla.copy(ub_x, gm_x)
        tla.set_flag(ready)
        tla.wait_flag(ready)
        with tla.vec.func(mode="simd"):
            tail, _remaining = tla.update_mask(count, tla.Float32)
            result = tla.add(ub_x.load(), 1.0, mask=tail)
            ub_y.store(result, mask=tail)
        tla.set_flag(done)
        tla.wait_flag(done)
        tla.copy(gm_y, ub_y)
```

## 代码模式

Cube 计算的最小调用遵循 `L0A x L0B -> L0C`：

```python
with tla.cube():
    tla.copy(l0_a, l1_a)
    tla.copy(l0_b, l1_b)
    tla.mmad(
        l0_c, l0_a, l0_b,
        init_c=(k_tile == 0),
        unit_flag=0b11 if is_last_k else 0b00,
        compute_order=tla.params.ComputeOrder.M_FIRST,
        hf32_mode=tla.params.HF32Mode.HF32_DISABLE,
    )
```

Tail 循环应把 `update_mask` 返回的 remaining 作为 loop-carried 状态：

```python
    remaining = element_count
    for _ in tla.range(tiles):
        with tla.vec.func(mode="simd"):
            active, remaining = tla.update_mask(remaining, tla.Float32)
            values = inp.load()
            out.store(tla.exp(values, mask=active), mask=active)
```

## 约束

- `shape`、`coord`、`stride` 是结构化 index tree，嵌套深度必须匹配。
- vector 操作必须位于 `tla.vec.func`；mask 的 dtype 决定 lane 数并必须匹配 vector。
- `VectorSSA.to` 只支持有符号 i8/i16/i32/i64 与 f16/bf16/f32 目标类型，并要求
  `CastParams`。
- `gather` 的 source 必须是 UB tensor，index vector 必须是 i32。
- `mmad` 的 A/B/C tensor 地址空间、维度与 dtype 必须满足契约。
- `print`、`allocate`、同步和 region API 都是 lowering-only，不能当普通 Python
  eager 函数使用。
- `tla.Bool` 转为整数遵循 `False -> 0`、`True -> 1`；不要依赖早期错误实现产生的
  `True -> -1`。

## 失败表现

- `tla.<op> is only available in lowered Tla IR`：在 kernel/region 外调用。
- `expected ... TlaShape/TlaCoord/TlaStride`：结构对象类别用错。
- `mask ... expected ... lanes`：mask dtype 与 vector 元素宽度不一致。
- `unsupported cast target dtype`：cast 使用 unsigned、bool 或 f64。
- MMAD operand/layout/unit flag 错误：前端拒绝生成不合法 TLAIR。[^core]

## 验证方法

用 `catlass.core_api.__all__` 和 `catlass.runtime._CORE_API_EXPORTS` 审计导出面；
再调用 kernel 的 `dump_mlir(type_args=...)` 检查 TLAIR，并运行
`tests/test_core_api_preconditions.py`、vector pytest 和 lit lowering 用例。
本文只完成固定提交源码核对，未运行 CATLASS Python、CANN 或 NPU。

[^api]: <https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/docs/en/api/language/index.md> 固定提交生成的 Kernel API 语言参考总索引，按 layout/tensor、data movement、matrix、sync、system 等分页组织。
[^arch-ref]: <https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/docs/en/api/language/system.md> 固定提交生成的 System Variable Access 参考，含 layout tag、pipe、片上地址空间与 `tla.arch` 架构助手条目。
[^core]: <https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/catlass/core_api.py> 固定提交中的 `catlass/core_api.py` 参数检查与 lowering 实现。
[^runtime]: <https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/catlass/runtime.py> 固定提交中的 `catlass/runtime.py` 顶层 Core API 转发清单。
[^params]: <https://gitcode.com/cann/catlass/blob/599d727990147bcfe8ebacc7ef01c849acc389d5/python/tla_dsl/catlass/params.py> 固定提交中的 `catlass/params.py` 参数包与控制枚举定义。
