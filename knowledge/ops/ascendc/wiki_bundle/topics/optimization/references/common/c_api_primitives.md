# DAV_3510 C API 基础片段

片段使用 `#include "c_api/asc_simd.h"`。片上地址由调用方统一规划，按对应接口要求对齐并预留完整读写范围；`asc_get_phy_buf_addr` 不能与数组式片上内存申请混用。动态 UB launch 预算必须覆盖全部存活区间。固定事件 ID 必须全局预留，不能被其他流水复用。

以下 `AddUb` / `FillUb` 是本文定义的工程辅助函数，不是 SDK 接口。适用 dtype 为 int8/uint8/int16/uint16/half/bfloat16/int32/uint32/float。load 每拍读取 256B，源 buffer 需预留完整末拍空间；store mask 只写有效元素。调用方负责 MTE2→V、V→MTE3 和重用前的反向事件。

```cpp
#include "c_api/asc_simd.h"

template<class T>
__aicore__ inline void FillUb(__ubuf__ T* dst, T value, uint32_t count)
{
    __VEC_SCOPE__ {
        uint32_t remaining = count;
        const uint16_t loops = (count + 256 / sizeof(T) - 1) / (256 / sizeof(T));
        for (uint16_t i = 0; i < loops; ++i) {
            vector_bool mask;
            if constexpr (sizeof(T) == 1) mask = asc_update_mask_b8(remaining);
            else if constexpr (sizeof(T) == 2) mask = asc_update_mask_b16(remaining);
            else mask = asc_update_mask_b32(remaining);
            auto valueReg = asc_duplicate_scalar(value, mask);
            asc_storealign(dst + i * (256 / sizeof(T)), valueReg, mask);
        }
    }
}

template<class T>
__aicore__ inline void AddUb(__ubuf__ T* dst, __ubuf__ T* x, __ubuf__ T* y, uint32_t count)
{
    __VEC_SCOPE__ {
        uint32_t remaining = count;
        const uint16_t loops = (count + 256 / sizeof(T) - 1) / (256 / sizeof(T));
        for (uint16_t i = 0; i < loops; ++i) {
            vector_bool mask;
            if constexpr (sizeof(T) == 1) mask = asc_update_mask_b8(remaining);
            else if constexpr (sizeof(T) == 2) mask = asc_update_mask_b16(remaining);
            else mask = asc_update_mask_b32(remaining);
            auto a = asc_loadalign(x + i * (256 / sizeof(T)));
            auto b = asc_loadalign(y + i * (256 / sizeof(T)));
            auto c = asc_add(a, b, mask);
            asc_storealign(dst + i * (256 / sizeof(T)), c, mask);
        }
    }
}
```

两函数每次最多处理 `65535 * (256 / sizeof(T))` 个元素，超过该范围由外层切片。纯搬运不会因为使用较宽整数类型而需要进行数值转换。

全 AIV 屏障只适用于普通 `__mix__(0, 1)` kernel，所有参与 AIV 必须执行相同次数，host 使用 schedule mode 1。以下序列对应先完成本核全部流水，再通知并等待所有 AIV；预留跨核事件 14。混合 AIC/AIV、SuperKernel 或自定义 trigger/wait pipe 必须另行核对同步协议。

```cpp
asc_sync();
asc_sync_inter_arrive(PIPE_MTE3, 14);
asc_sync_inter_wait(PIPE_S, 14);
```

块间搬运的 stride 单位须区分：3510 `asc_copy_gm2ub_align` / `asc_copy_ub2gm_align` 的 stride 为相邻块**起点到起点的字节距离**。Normal UB 的块起点按 32B 对齐；Compact UB 则取有效 `burst_len`。不能把块间 gap 原值传给 stride。

`TransposeLists` 使用 16 个源、目的 DataBlock 地址；VA0/VA1 和 VA2/VA3 分别装入前后 8 项，不能只设置一个地址寄存器。repeat 和 stride 保持原始 32B DataBlock 单位。地址不允许重叠；调用方确认所有 repeat 的地址范围。

```cpp
template<class T>
__aicore__ inline void TransposeLists(__ubuf__ T** dst, __ubuf__ T** src,
    uint8_t repeat, uint16_t dstStride, uint16_t srcStride)
{
    static_assert(sizeof(T) == 2 || sizeof(T) == 4);
    // 以等宽无符号整数解释地址，不改变元素的 bit 模式。
    if constexpr (sizeof(T) == 2) {
        __ubuf__ uint16_t* d[16]; __ubuf__ uint16_t* s[16];
        for (uint32_t i = 0; i < 16; ++i) {
            d[i] = reinterpret_cast<__ubuf__ uint16_t*>(dst[i]);
            s[i] = reinterpret_cast<__ubuf__ uint16_t*>(src[i]);
        }
        asc_set_va_reg(ub_addr8_t::VA0, d);
        asc_set_va_reg(ub_addr8_t::VA1, d + 8);
        asc_set_va_reg(ub_addr8_t::VA2, s);
        asc_set_va_reg(ub_addr8_t::VA3, s + 8);
        asc_transto5hd_b16(ub_addr8_t::VA0, ub_addr8_t::VA2, repeat, dstStride, srcStride);
    } else {
        __ubuf__ uint32_t* d[16]; __ubuf__ uint32_t* s[16];
        for (uint32_t i = 0; i < 16; ++i) {
            d[i] = reinterpret_cast<__ubuf__ uint32_t*>(dst[i]);
            s[i] = reinterpret_cast<__ubuf__ uint32_t*>(src[i]);
        }
        asc_set_va_reg(ub_addr8_t::VA0, d);
        asc_set_va_reg(ub_addr8_t::VA1, d + 8);
        asc_set_va_reg(ub_addr8_t::VA2, s);
        asc_set_va_reg(ub_addr8_t::VA3, s + 8);
        asc_transto5hd_b32(ub_addr8_t::VA0, ub_addr8_t::VA2, repeat, dstStride, srcStride);
    }
}
```

`HalfToFloatUb` 将连续 half 精确扩展到 float；源区域每拍可读取 128B，目的区域可容纳完整末拍。每次最多处理 `65535 * 64` 个元素，超过时由外层切片。两个地址均按 32B 对齐。此处 unpack 将数据放到偶数半字，转换必须选 EVEN；不能直接把连续 half 的默认 load 与 EVEN 转换组合使用。

```cpp
__aicore__ inline void HalfToFloatUb(__ubuf__ float* dst, __ubuf__ half* src, uint32_t count)
{
    __VEC_SCOPE__ {
        uint32_t remaining = count;
        const uint16_t loops = (count + 63) / 64;
        for (uint16_t i = 0; i < loops; ++i) {
            auto mask = asc_update_mask_b32(remaining);
            vector_half h;
            asc_loadalign_unpack(h, src + i * 64);
            auto f = asc_half2float(h, mask,
                std::integral_constant<asc_position_mode, asc_position_mode::EVEN>{});
            asc_storealign(dst + i * 64, f, mask);
        }
    }
}
```
