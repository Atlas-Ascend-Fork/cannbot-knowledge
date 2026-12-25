# NDDMA 规则

基于 C NDDMA 原型配置 GM→UB 多维访问，不使用 C++ 多维搬运参数模板。

## 1 总览：NDDMA 能干什么

NDDMA 在 Kernel-side 完成 GM→UB 多维搬运，可表达 padding、切片、转置和 broadcast。来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_ndim_copy_gm2ub.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_set_ndim_loop_stride.md`。

### 1.1 定位与能力清单

最多 5 维；通过各维 loop size 与源/目的 stride 表达实际布局。搬运不是 VF 算术，也不负责 UB 分配。

### 1.2 能力边界（负面清单）

不将 GM→UB 原型当作 UB→GM 接口；不假定复杂数、double 或 64 位整数受支持；不自动生成 shape/tiling。

## 2 接口与参数结构

C 接口分别配置步长、padding 和 loop size，不使用旧 C++ 参数结构体。

### 2.1 函数原型

```cpp
asc_set_ndim_loop0_stride(1, 1);
asc_set_ndim_loop1_stride(0, 0);
asc_set_ndim_loop2_stride(0, 0);
asc_set_ndim_loop3_stride(0, 0);
asc_set_ndim_loop4_stride(0, 0);
asc_ndim_copy_gm2ub(ubDst, gmSrc, count, 1, 1, 1, 1,
    0, 0, false, asc_load_l2_cache_mode::NORMAL_FIRST_VICTIM);
```

这是无 padding 的一维 float 搬入，指针为 `__ubuf__ float*` / `__gm__ float*`，`count` 是正的有效元素数。地址、loop 范围及容量按接口约束核对；跨流水依赖仍由外层事件处理。

### 2.2 各维步长与循环大小

`asc_set_ndim_loop0_stride` 至 `asc_set_ndim_loop4_stride` 的参数顺序为目的 stride、源 stride，单位均为元素。循环大小在搬运调用中传入。来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_ndim_copy_gm2ub.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_set_ndim_loop_stride.md`。

### 2.3 Padding 参数与填充值

第 0 维左右 padding 数量在搬运调用中传入；第 1～4 维 padding 通过 `asc_set_ndim_pad_count` 配置，填充值用 `asc_set_ndim_pad_value`。来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_set_ndim_pad_count.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_set_ndim_pad_value.md`。

### 2.4 填充与缓存模式

`padding_mode=true` 表示常数填充，false 表示最近值填充；L2 cache mode 是具名枚举。不存在可原样迁移的旧配置模板。

### 2.5 dtype 支持

supported_dtypes：`int8_t`, `uint8_t`, `fp4x2_e2m1_t`, `fp4x2_e1m2_t`, `fp8_e8m0_t`, `fp8_e5m2_t`, `fp8_e4m3fn_t`, `int16_t`, `uint16_t`, `half`, `bfloat16_t`, `int32_t`, `uint32_t`, `float`。源/目的 dtype 一致；不列入 bool、complex32、complex64、double、int64_t 或 uint64_t。来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_ndim_copy_gm2ub.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_set_ndim_loop_stride.md`。

## 3 通用使用规则

配置寄存器属于状态；每次搬运前确保实际使用的各维配置正确，且未被其它调用改写。

### 3.1 NDDMA 缓存一致性

当多核读取的 GM 数据可能被其它核更新时，在调用前用 `asc_ndim_copy_dci()` 刷新 NDDMA DataCache；不是无条件为每次搬运添加刷新。来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_ndim_copy_dci.md`。

### 3.2 最多 5 维

未使用维度的 loop size 设为 1；更高 rank 由 Host 合轴或外层循环展开，不伪造高 rank C 原型。

### 3.3 参数必须反映实际形状

每个 tile patch 实际 loop size 和 stride；尾块不能沿用完整块长度。目的访问区域不能交织覆盖，全部地址必须在已分配范围内。

## 4 典型场景用法

先写清有效坐标到源/目的线性地址的映射，再决定是否能用当前接口表达。

### 4.1 随路 broadcast

广播维的源 stride 为 0，目的 stride 按实际输出布局配置；源/目的都必须有足够访问范围。

### 4.2 尾轴跳读（最内层 stride > 1）

使用第 0 维源 stride 表达跳读，不把 byte stride 当作 element stride；目的 stride 与缓冲容量独立核对。

### 4.3 尾轴转置

通过各维 loop size 和 stride 的排列表示坐标变换，先验证所有目的位置无写覆盖。

### 4.4 Padding 补值

按 `padding_mode`、各维左右数量及填充值设置；补齐值必须符合后续 reduce/compare 的中性值要求。

## 5 约束汇总

来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_ndim_copy_gm2ub.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_set_ndim_loop_stride.md`。源 stride、目的 stride、loop count、padding count 及可访问 GM 范围分别受约束；不能把一种结构体旧字段范围原样作为 C API 的范围。

## 6 常见错误（实战案例）

- 将字节数作为元素步长。
- 交换源/目的 stride 参数。
- 误把最近值填充当作零填充。
- 在目的循环地址发生交织或覆盖。
- 从 C++ 模板的 dtype 清单推导 C 接口支持。
