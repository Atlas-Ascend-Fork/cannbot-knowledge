# VF 编程规则

SIMD VF 中直接调用 Reg C API；不使用 C++ namespace、trait 或寄存器 tensor 模板作为接口契约。

## 1 命名空间与核心类型

公开入口 `c_api/asc_simd.h`；float 用 `vector_float`，half 用 `vector_half`，bfloat16 用 `vector_bfloat16_t`，掩码用 `vector_bool`。不同运算支持类型分别核对，不假设拥有同一个模板类型集。

## 2 Load / Store

VF 中以 `asc_loadalign` / `asc_storealign` 在 UB 与寄存器间搬运，标量广播用 `asc_loadalign_brc_elem`。来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/load/`、`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/store/`。完整 load 不受写回 mask 的越界保护。

## 3 按位宽更新掩码

float 使用 `asc_update_mask_b32(uint32_t&)`；传入计数会被更新，不能再对同一个计数扣减。来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_mask/asc_update_mask.md`。

## 4 未激活通道策略

`asc_add`、`asc_mul` 等接口的零化行为按源文档执行；如需保留旧目的通道，可计算临时值后以 `asc_select` 明确选择。不要为 3510 套用其它架构的 merge 扩展。

## 5 计算操作速查

见 SDK 声明与限制（`skill:asc-harness-query-find-kernel-apis`） 中按源文档整理的 supported_dtypes。没有功能一致 C API 的操作不列入可用接口。

## 6 asc_mem_bar 使用规则

VF 内本地 UB 顺序风险按实际访问选择 `asc_mem_bar(VST_VLD)` 等枚举；寄存器依赖链不默认插入屏障。依据 `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_sync/asc_mem_bar.md`。

## 7 VF 循环范式

```cpp
#include "c_api/asc_simd.h"

__simd_vf__ void ScaleVf(__ubuf__ float* dst, __ubuf__ float* src,
    uint32_t count, float scale)
{
    uint32_t remaining = count;
    for (uint32_t offset = 0; offset < count; offset += 64) {
        vector_bool mask = asc_update_mask_b32(remaining);
        vector_float values;
        asc_loadalign(values, src + offset);
        asc_mul_scalar(values, values, scale, mask);
        asc_storealign(dst + offset, values, mask);
    }
}
```

示例只处理 float；UB 起点至少 32B 对齐，容量按完整 256B load 向上预留。count 为有效元素数，指针偏移与 mask 计数分别推进。

## 8 `__simd_vf__` 函数 + `asc_vf_call` 调用范式

```cpp
asc_vf_call<ScaleVf>(ubDst, ubSrc, count, scale);
```

在 Kernel-side 确保 MTE2→V 依赖后调用，VF 完成写入后再处理 V→MTE3。入口约束：`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/vf_call/asc_vf_call.md`。

## 9 VF 7 条硬约束

1. VF 内只访问合法 UB/寄存器数据流。
2. 不把 MTE 搬运放进 VF。
3. dtype 与真正存在的 C 原型一致。
4. mask 只覆盖有效通道。
5. 整寄存器访问有完整容量。
6. 转换位置、舍入和精度明确。
7. 同步按实际作用域和依赖设置。

## 10 `__simd_vf__` 函数约束

入口为普通函数或静态函数，参数及调用边界遵循 `asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/vf_call/asc_vf_call.md`；不要自行假定可嵌套调用 VF 入口。
