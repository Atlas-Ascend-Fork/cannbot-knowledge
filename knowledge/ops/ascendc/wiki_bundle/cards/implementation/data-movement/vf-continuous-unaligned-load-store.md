---
title: VF 连续非对齐搬运：LoadUnAlignPre 与 StoreUnAlignPost 只在循环外做一次
summary: RegBase 在 UB 的非 32 字节对齐地址与 RegTensor 之间连续搬运时，靠非对齐寄存器缓存跨对齐边界的数据，所以初始化 LoadUnAlignPre 和后处理 StoreUnAlignPost 在整段搬运里各做一次，放在 for 循环外面；每轮迭代只调 LoadUnAlign 和 StoreUnAlign。偏移量用 uint32_t 配合 post update，这个场景不建议用 AddrReg 存偏移量。
use_when:
  - VF 里从非 32 字节对齐的 UB 地址连续搬入多个向量，或向连续的 UB 地址搬出
  - UB 到 RegTensor 的搬入初始化写在循环体第一行，搬出收尾写在循环体最后一行
  - 非对齐搬运的偏移量交给了地址寄存器管理
  - LoadUnAlign 的 postUpdateStride 和循环次数 repeatTimes 不知道怎么取
platforms: [950]
exec_model: [regbase]
scope: [kernel]
tags: [domain/data-movement, domain/compute-regbase, mechanism/dma-alignment, api/LoadUnAlignPre, api/LoadUnAlign, api/StoreUnAlign, api/StoreUnAlignPost, api/UnalignRegForLoad, api/UnalignRegForStore]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/operator_practice/simd_operator_optimization/vector_compute/vf_optimization/continuous_unaligned_optimization.md
---

# VF 连续非对齐搬运：LoadUnAlignPre 与 StoreUnAlignPost 只在循环外做一次

## 适用条件

- RegBase 的 Vector Function（VF）从 Unified Buffer（UB）向 RegTensor 做 32 字节非对齐的连续搬入，或从 RegTensor 向 UB 做连续非对齐搬出。整段地址连续。
- RegBase VF 路径对应 Ascend 950PR&950DT 系列产品，这是同目录的 VF 循环优化指南写明的适用范围；本指南自身没有标注产品型号。
- 能用连续对齐搬运时优先用对齐搬运，避免非对齐访问带来的额外开销。
- 不覆盖 GM 与 UB 之间用 DataCopy、DataCopyPad 做的非对齐搬运。

## 要点

**先分清四个调用的分工。** RegBase 引入非对齐寄存器缓存机制，用 `UnalignRegForLoad` 和 `UnalignRegForStore` 做临时缓存区，暂存跨对齐边界的数据：

| 调用 | 时机 | 作用 |
| --- | --- | --- |
| `LoadUnAlignPre` | 整段搬入开始前一次 | 初始化，把起始地址所在对齐块的数据缓存到 ureg，作为后续访问的前置缓存 |
| `LoadUnAlign` | 每轮迭代 | 搬入一个 RegTensor，由 ureg 里的数据和后续对齐数据拼接而成；ureg 更新为后面尚未对齐的数据 |
| `StoreUnAlign` | 每轮迭代 | 写出一个 RegTensor，并把跨边界的那段数据缓存到 ureg |
| `StoreUnAlignPost` | 整段搬出结束后一次 | 把 ureg 里缓存的有效数据写回 UB |

**初始化和后处理放到循环外。** 搬入时每次把 UB 数据搬到 RegTensor 后，非对齐寄存器会缓存后续的非对齐数据，下一次搬运直接取用，所以连续非对齐搬入的初始化只需执行一次，放在 for 循环外。搬出时每次把 RegTensor 数据搬到 UB 后，非对齐寄存器同样缓存后续数据，下一次搬运由它接着写出，所以后处理也只执行一次，放在循环结束后：

```cpp
// 反例：初始化和后处理都在循环内
for (uint16_t i = 0; i < repeatTimes; ++i) {
     AscendC::Reg::LoadUnAlignPre(ureg0, srcAddr + i * postUpdateStride);
     AscendC::Reg::LoadUnAlign(srcReg, ureg0, srcAddr + i * postUpdateStride);
     AscendC::Reg::StoreUnAlign(dstAddr, srcReg, ureg1, postUpdateStride);
     AscendC::Reg::StoreUnAlignPost(dstAddr, ureg1, 0);
}

// 正例：只在循环前后各调用一次
AscendC::Reg::LoadUnAlignPre(ureg0, srcAddr);
for (uint16_t i = 0; i < repeatTimes; ++i) {
     AscendC::Reg::LoadUnAlign(srcReg, ureg0, srcAddr + i * postUpdateStride);
     AscendC::Reg::StoreUnAlign(dstAddr, srcReg, ureg1, postUpdateStride);
}
AscendC::Reg::StoreUnAlignPost(dstAddr, ureg1, 0);
```

**偏移量用 uint32_t，不用 AddrReg。** 受硬件支持限制，连续非对齐搬运时不建议用 AddrReg 存偏移量，推荐用 `uint32_t` 类型的偏移量，使用 post update 模式搬运，每次调用接口自动更新源操作数在 UB 上的地址。使用 uint32_t 存储偏移量的接口：

```cpp
// 连续非对齐搬入
__simd_callee__ inline void LoadUnAlignPre(UnalignRegForLoad& ureg, __ubuf__ T* srcAddr);
__simd_callee__ inline void LoadUnAlign(U& dstReg, UnalignRegForLoad& ureg, __ubuf__ T*& srcAddr, uint32_t postUpdateStride);
// 连续非对齐搬出
__simd_callee__ inline void StoreUnAlign(__ubuf__ T*& dstAddr, U& srcReg, UnalignRegForStore& ureg, uint32_t postUpdateStride);
__simd_callee__ inline void StoreUnAlignPost(__ubuf__ T*& dstAddr, UnalignRegForStore& ureg, int32_t postUpdateStride);
```

**步长与循环次数。** 以 256B 为一个向量长度、UB 上的数据类型为 `uint32_t` 为例：`postUpdateStride = 256B / sizeof(T)`，每次地址偏移 256B；`repeatTimes = dataSize / 256B`，迭代次数等于总数据量除以向量长度。

**数据怎样跨迭代衔接。** 把 UB 地址 48 到 560 的 128 个 `uint32_t` 搬入 dstReg 再搬回 UB，循环执行两次，初始化和后处理在循环外：

1. 搬入初始化：ureg 记下开头的 1、2、3、4。
2. 第一次搬入：后面的数据与 ureg 里的数据拼成 1 到 64，ureg 更新为 61 到 68。
3. 第一次搬出：1 到 60 写入 UB 地址 48 到 288，另一个 ureg 记下 61 到 64。
4. 第二次搬入：拼成 65 到 128。
5. 第二次搬出：上一个 ureg 里的 61 到 64 和这次的 65 到 124 写入 UB 地址 288 到 544，ureg 更新为 125 到 128。
6. 搬出后处理：ureg 里缓存的 125 到 128 写入 UB 地址 544 到 560。

非对齐寄存器里始终留着上一轮的数据，所以一段连续地址的搬运作为一个整体配好初始化和后处理。

**MaskReg 的搬出。** 把 MaskReg（32B）搬到 UB 时硬件会打包：UB 上数据类型为 b16 时，从每个 2 位数据中提取最低有效位，32B 打包成 16B 写入 UB，搬完后地址按 16B 偏移量更新；b32 时从每个 4 位数据中提取最低有效位，32B 打包成 8B，地址按 8B 更新。搬出 maskReg 的接口没有 postUpdateStride 参数：

```cpp
__simd_callee__ inline void StoreUnAlign(__ubuf__ T*& dstAddr, MaskReg& mask, UnalignRegForStore& ureg);
__simd_callee__ inline void StoreUnAlignPost(__ubuf__ T*& dstAddr, UnalignRegForStore& ureg, int32_t postUpdateStride);
```

MaskReg 的连续非对齐搬出与 RegTensor 的做法相同，只在搬出后调用一次 `StoreUnAlignPost`。

## 验证与边界

- 接口签名、调用时机和缓存机制出自官方指南。指南没有附耗时数据，省下多少开销要把正例与反例成对测量。
- 以上建议只针对连续非对齐搬运，能对齐搬运时优先对齐。
- 指南没有说明这段搬运与 MTE2、MTE3 之间的同步要求，VF 与搬运流水之间的依赖另行按同步规则处理。
- `UnalignRegForLoad`、`UnalignRegForStore` 在同一 VF 内各最多 4 个，超出直接编译失败，见[VF 双发靠无依赖指令填队列](../../optimization/compute-efficiency/regbase-dual-dispatch-limits.md)。

## 来源与关联

- 来源：continuous_unaligned_optimization.md（`ops/ascendc/guides/operator_practice/simd_operator_optimization/vector_compute/vf_optimization/`），支持调用时机、接口签名、步长与次数的算法、非对齐寄存器的工作过程和 MaskReg 搬出。
- 循环本身要满足的编码规则见[VF 循环退化成 Software Loop](../../optimization/compute-efficiency/vf-hardware-loop-coding-rules.md)。
- GM 与 UB 之间搬运的对齐陷阱见[DataCopy 与 DataCopyPad 的 32B 对齐陷阱](datacopy-32b-alignment-traps.md)，步距单位见[DataCopyExtParams 步距单位随方向变](datacopyextparams-stride-tail-round.md)。
