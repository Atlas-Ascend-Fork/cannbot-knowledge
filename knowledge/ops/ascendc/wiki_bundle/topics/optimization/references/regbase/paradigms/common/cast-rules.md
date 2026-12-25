# 按源/目的选择转换 C API 规则

根据 asc-devkit 的具名 C 转换原型核对类型、舍入、饱和和位置参数；不沿用 C++ trait 配置。

## 1 转换 C API 与参数

C API 用具体源/目的类型命名的函数和显式位置参数，不定义 C++ trait 结构。示例只展示类型明确的半精度转换：

```cpp
vector_float wide = asc_half2float(narrow, mask, ASC_POSITION_EVEN);
vector_half rounded = asc_float2half_rn(wide, mask, ASC_POSITION_EVEN);
```

`narrow` 为 `vector_half`，`mask` 为 `vector_bool`。源/目的位置、舍入及饱和必须按原型选择。声明：`asc-devkit: include/c_api/reg_compute/reg_convert.h`；文档：`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/`。

## 2 支持的类型转换矩阵

只列出源文档中具名且公开头文件中实际声明的 C 函数，不由类型宽度推导额外转换，也不包含 complex 转换。`bfloat16` 在函数名中对应数据类型 `bfloat16_t`。

### 2.1 浮点转整数

| 源 → 目的 | C API（以各原型支持的舍入/饱和后缀区分） | 来源 |
|---|---|---|
| `bfloat16_t → int32_t` | `asc_bfloat162int32_rn` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_bfloat162int32.md` |
| `float → int16_t` | `asc_float2int16_rn` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_float2int16.md` |
| `float → int32_t` | `asc_float2int32_rn` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_float2int32.md` |
| `float → int64_t` | `asc_float2int64_rn` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_float2int64.md` |
| `half → int16_t` | `asc_half2int16_rn` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_half2int16.md` |
| `half → int32_t` | `asc_half2int32_rd` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_half2int32.md` |
| `half → int4b_t（packed int4x2）` | `asc_half2int4x2_rna` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_half2int4x2.md` |
| `half → int8_t` | `asc_half2int8_rn` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_half2int8.md` |
| `half → uint8_t` | `asc_half2uint8_rd` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_half2uint8.md` |

### 2.2 浮点转浮点

| 源 → 目的 | C API（以各原型支持的舍入/饱和后缀区分） | 来源 |
|---|---|---|
| `bfloat16_t → fp4x2_e1m2_t` | `asc_bfloat162e1m2x2_rn` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_bfloat162e1m2x2.md` |
| `bfloat16_t → fp4x2_e2m1_t` | `asc_bfloat162e2m1x2_rn` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_bfloat162e2m1x2.md` |
| `bfloat16_t → float` | `asc_bfloat162float` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_bfloat162float.md` |
| `bfloat16_t → half` | `asc_bfloat162half_rn` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_bfloat162half.md` |
| `fp4x2_e1m2_t → bfloat16_t` | `asc_e1m2x22bfloat16` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_e1m2x22bfloat16.md` |
| `fp4x2_e2m1_t → bfloat16_t` | `asc_e2m1x22bfloat16` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_e2m1x22bfloat16.md` |
| `fp8_e4m3fn_t → float` | `asc_e4m32float` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_e4m32float.md` |
| `fp8_e5m2_t → float` | `asc_e5m22float` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_e5m22float.md` |
| `float → bfloat16_t` | `asc_float2bfloat16_rd`, `asc_float2bfloat16_rd_sat`, `asc_float2bfloat16_rn`, `asc_float2bfloat16_rn_sat`, `asc_float2bfloat16_rna`, `asc_float2bfloat16_rna_sat`, `asc_float2bfloat16_ru`, `asc_float2bfloat16_ru_sat`, `asc_float2bfloat16_rz`, `asc_float2bfloat16_rz_sat` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_float2bfloat16.md` |
| `float → fp8_e4m3fn_t` | `asc_float2e4m3_rn` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_float2e4m3.md` |
| `float → fp8_e5m2_t` | `asc_float2e5m2_rn` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_float2e5m2.md` |
| `float → half` | `asc_float2half_rn` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_float2half.md` |
| `float → hifloat8_t` | `asc_float2hif8_rna` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_float2hif8.md` |
| `half → bfloat16_t` | `asc_half2bfloat16_rd`, `asc_half2bfloat16_rna` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_half2bfloat16.md` |
| `half → float` | `asc_half2float` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_half2float.md` |
| `half → hifloat8_t` | `asc_half2hif8_rna` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_half2hif8.md` |
| `hifloat8_t → float` | `asc_hif82float` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_hif82float.md` |
| `hifloat8_t → half` | `asc_hif82half` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_hif82half.md` |

### 2.3 整数转浮点

| 源 → 目的 | C API（以各原型支持的舍入/饱和后缀区分） | 来源 |
|---|---|---|
| `int16_t → float` | `asc_int162float` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_int162float.md` |
| `int16_t → half` | `asc_int162half_rn` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_int162half.md` |
| `int32_t → float` | `asc_int322float_rn` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_int322float.md` |
| `int4b_t（packed int4x2） → bfloat16_t` | `asc_int4x22bfloat16` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_int4x22bfloat16.md` |
| `int4b_t（packed int4x2） → half` | `asc_int4x22half` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_int4x22half.md` |
| `int64_t → float` | `asc_int642float_rn` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_int642float.md` |
| `int8_t → half` | `asc_int82half` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_int82half.md` |
| `uint8_t → half` | `asc_uint82half` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_uint82half.md` |

### 2.4 整数转整数

| 源 → 目的 | C API（以各原型支持的舍入/饱和后缀区分） | 来源 |
|---|---|---|
| `int16_t → int32_t` | `asc_int162int32` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_int162int32.md` |
| `int16_t → uint32_t` | `asc_int162uint32` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_int162uint32.md` |
| `int16_t → uint8_t` | `asc_int162uint8`, `asc_int162uint8_sat` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_int162uint8.md` |
| `int32_t → int16_t` | `asc_int322int16`, `asc_int322int16_sat` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_int322int16.md` |
| `int32_t → int64_t` | `asc_int322int64` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_int322int64.md` |
| `int32_t → uint16_t` | `asc_int322uint16`, `asc_int322uint16_sat` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_int322uint16.md` |
| `int32_t → uint8_t` | `asc_int322uint8` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_int322uint8.md` |
| `int4b_t（packed int4x2） → int16_t` | `asc_int4x22int16` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_int4x22int16.md` |
| `int64_t → int32_t` | `asc_int642int32` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_int642int32.md` |
| `int8_t → int16_t` | `asc_int82int16` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_int82int16.md` |
| `int8_t → int32_t` | `asc_int82int32` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_int82int32.md` |
| `uint16_t → uint32_t` | `asc_uint162uint32` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_uint162uint32.md` |
| `uint16_t → uint8_t` | `asc_uint162uint8`, `asc_uint162uint8_sat` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_uint162uint8.md` |
| `uint32_t → int16_t` | `asc_uint322int16`, `asc_uint322int16_sat` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_uint322int16.md` |
| `uint32_t → uint16_t` | `asc_uint322uint16`, `asc_uint322uint16_sat` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_uint322uint16.md` |
| `uint32_t → uint8_t` | `asc_uint322uint8` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_uint322uint8.md` |
| `uint8_t → uint16_t` | `asc_uint82uint16` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_uint82uint16.md` |
| `uint8_t → uint32_t` | `asc_uint82uint32` | `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_convert/asc_uint82uint32.md` |

## 3 舍入模式 舍入规则详解

舍入方式由具体函数名后缀体现；不是每种转换都支持全部后缀。不能在固定舍入接口上附加未声明的参数。

### 3.1 CAST_RINT（就近舍入，距离相等时向偶数进位）

选择当前转换文档明确支持的 `_rn` 形态，不能把所有带 `rn` 子串的函数都视为同一舍入模式。

### 3.2 CAST_ROUND（就近舍入，距离相等时向远离 0 方向进位）

使用该源/目的转换页面明确列出的 `_rna` 形态；不把 `_rn` 冒充 ties-away。

### 3.3 CAST_FLOOR（向负无穷方向舍入）

选择对应转换中明确支持的 `_rd` 形态。

### 3.4 CAST_CEIL（向正无穷方向舍入）

选择对应转换中明确支持的 `_ru` 形态。

### 3.5 CAST_TRUNC（向 0 方向舍入）

选择对应转换中明确支持的 `_rz` 形态。

## 4 fp16/bf16 <-> fp32 转换模式

扩位与缩位的寄存器元素数不同，布局不是简单类型替换。保留 float 中间值直到数学阶段完成，再做最终转换。

### 4.1 扩位与缩位接口

分别核对 `asc_half2float` / `asc_bfloat162float` 与 `asc_float2half_rn` / `asc_float2bfloat16_rn`。`ASC_POSITION_EVEN` / `ASC_POSITION_ODD` 指定参与的位置；一次调用不能代表完整双倍通道的转换。

### 4.2 b16 加载/写出配对

先按实际 UB 排布选择普通、unpack 或 pack load/store。不要混淆内存连续元素顺序与转换的偶/奇位置；逐通道核对最终写回布局。

### 4.3 完整循环范式

完整循环必须覆盖两个位置、完整寄存器访问容量和尾 mask；若没有核实这些条件，不提供把通用模板改名得到的伪实现。具体单接口示例见上表源文档。

## 5 int8/uint8 <-> fp32 转换模式（两步转换）

需要组合转换时，先核实每一步的源/目的类型、寄存器排布与数值范围。不能由一个中间类型推导直接 C API 存在。

### 5.1 int8/uint8 → fp32（加载 + 扩位）

以公开原型中存在的窄整数→中间类型→float 路线为准。每步都保留独立的 mask 和布局说明，不复用 float 通道数当作字节通道数。

### 5.2 fp32 → int8/uint8（溢出环绕 + 缩位 + 写出）

必须明确目标溢出语义；存在饱和和非饱和两种原型时分别选择，不能把饱和转换当作环绕。最终写回仅覆盖有效元素。

## 6 饱和模式 vs 非饱和模式

只采用转换文档明确列出的饱和形态；函数名中有 `_sat` 才表明选中了该具名版本，不能追加通用 sat 参数。

### 6.1 浮点数转整数

测试舍入边界、正负溢出、NaN 与 Inf；行为按该转换页面，而不是按另一种 dtype 的经验推导。

### 6.2 浮点数转浮点数

测试有限最大值、次正规数、Inf 与 NaN，并按目标类型的舍入/饱和要求验证。

### 6.3 整数转整数

分别验证符号扩展、截断和饱和，不把同位宽重解释当作数值转换。

## 7 编译错误对照表

| 问题 | 核对方向 |
|---|---|
| 函数名不存在 | 检查上表和公开声明，不拼接未经文档支持的后缀 |
| 参数个数不符 | 检查是否为返回值或引用输出形态，以及位置参数 |
| 寄存器类型不符 | 核对源/目的类型与转换后的通道排布 |
| 平台不支持 | 复查产品支持和对应架构实现 |

## 8 最佳实践总结

写明每条 dtype 路由的转换序列，不列出未被所用 C API 支持的 dtype。

### 8.1 选择转换路径

先冻结数学精度，再选择确实存在的源/目的转换和舍入方式；没有功能一致接口的路径不保留为支持能力。

### 8.2 转换接口选择原则

将函数名、源/目的寄存器类型、位置参数、舍入和饱和语义一并记录在设计中。
