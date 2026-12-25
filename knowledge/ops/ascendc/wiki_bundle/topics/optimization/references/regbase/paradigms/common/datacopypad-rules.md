# 按方向选择补齐搬运 C API 规则

非 32 字节长度搬运使用按方向区分的 C API；参数单位及 padding 行为以目标平台页面为准。

## 1 函数原型与参数结构体

```cpp
asc_copy_gm2ub_align(ubDst, gmSrc, validElements * sizeof(float));
asc_copy_ub2gm_align(gmDst, ubSrc, validElements * sizeof(float));
```

float 连续搬运示例；指针、容量和同步均由调用方保证。来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_copy_gm2ub_align/asc_copy_gm2ub_align_arch_3510.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_copy_ub2gm_align/asc_copy_ub2gm_align_arch_3510.md`。

### 高维搬运参数

C API 的高维切分原型显式传入 burst 数量、字节长度及 stride；没有旧参数结构体的直接别名。逐参数核对，不复制旧字段单位。

### Padding 参数

GM→UB 高维原型的 padding 参数和 `asc_set_copy_pad_val` 配套；常量填充、dummy 补齐以及左右 padding 的行为分别核对。

### 循环配置

多次循环搬运须使用 C API 支持的 loop 配置接口，或由外层拆分为独立搬运；不能把旧 loop 结构体直接传入。

## 2 stride 语义与对齐规则

连续搬运 size 为字节；高维原型 stride 的单位与起点间距/块间间隔含义以 3510 页面为准。来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_copy_gm2ub_align/asc_copy_gm2ub_align_arch_3510.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_copy_ub2gm_align/asc_copy_ub2gm_align_arch_3510.md`。

### stride 单位速查

| 参数 | 规则 |
|---|---|
| 连续 size | 字节 |
| 高维 burst_len | 字节 |
| 高维源/目的 stride | 必须逐原型核对，不沿用旧结构体定义 |

### ⚠️ 硬件对齐规则（易错点）

`_align` 支持非 32 字节长度，不表示忽略指针地址空间、dtype 对齐或 UB 容量要求。整寄存器访问仍需完整预留区间。

### ⚠️ Loop 迭代重叠约束

每轮的目的区域和所有在途访问要满足接口的重叠约束；跨流水 UB 复用前显式等待。

### ⚠️ GM 地址范围硬约束

有效读写必须完全位于已分配 GM 范围，不依赖对端“通常有额外空间”。

## 3 Padding 行为（关键陷阱）

padding 值必须与后续数学语义一致；不能因为选择补齐搬运就假定新通道全部为 0。

### Padding 行为分支

先区分连续/高维原型、常量/最近值或 dummy 补齐，以及 Normal/Compact 布局。来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_copy_gm2ub_align/asc_copy_gm2ub_align_arch_3510.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_copy_ub2gm_align/asc_copy_ub2gm_align_arch_3510.md`。

### 满足 32B 对齐

有效长度已对齐时，不额外写入假设中的 tail；有效元素和预留容量仍分开记录。

### 不满足 32B 对齐

连续 GM→UB 的尾部 dummy 值有硬件定义；需要固定值时按高维原型配置常量填充，或由 VF 按有效 mask 计算。

### UB → GM 方向

只写回有效字节，不把 UB 端补齐容量作为 GM 写回长度，避免覆盖相邻输出。

## 4 常见陷阱

- 把元素数直接传给字节长度参数。
- 假定 `_align` 自动修正任意地址。
- 误把 dummy padding 当作零值。
- 未完成 MTE3 读取便覆盖 UB。
- 从旧参数结构体推导 C 原型及 dtype。
