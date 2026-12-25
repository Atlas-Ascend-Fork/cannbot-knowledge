---
title: arch35 后端不支持 64 位 div/mod：报 bitwidth greater than 32
summary: ascend950（dav-3510）上 uint64_t 的除法与取模前端编译通过，backend 阶段对全部 dtype 实例化一致失败。这是后端硬约束，与算子逻辑无关；把 div/mod 的操作数在入口降到 uint32_t 再运算，shape 超出 uint32 范围时改软件 64 位除法或拆维。
use_when:
  - "编译报 fatal error: error in backend: Div of bitwidth greater than 32 not supported"
  - 前端无语法错误，失败发生在 backend codegen 阶段且全部 dtype 实例化一致
  - kernel 用 uint64_t 存线性偏移或元素总数，并对其做 % 或 / 求索引
platforms: [950]
exec_model: []
scope: [kernel]
tags: [domain/build, domain/migration, symptom/compile-error, mechanism/integer-width, mechanism/compile-support]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/arch35_64_div_mod_bitwidth_32.md
---

# arch35 后端不支持 64 位 div/mod：报 bitwidth greater than 32

## 适用条件

- ascend950（dav-3510）与 CANN 9.1.0 上实测；证据来自一次 Triu 算子 kernel 编译（`__simd_vf__` 加 `asc_vf_call` 的 RegBase 范式），来源将其归为 dav-3510 平台级约束，所有 kernel 的 64 位 div/mod 都受同一后端限制。
- a2、a3 平台未验证；shape 超出 uint32 表示范围（约 42.9 亿）时降位解法不安全，见要点末尾。

## 要点

**判别。** 三个特征同时成立即命中：前端编译无语法错误；失败发生在 backend（LLVM/dav-3510 codegen）阶段，报错不带源码行号；同一错误对算子全部 dtype 实例化（例中 14 个）一致出现。清缓存重编后仍复现，排除旧产物干扰：

```bash
rm -rf operators/<pkg>/build ~/atc_data/kernel_cache/ 2>/dev/null
cd operators && ./build.sh <pkg> 2>&1 | grep -E "Div of|error:|SUCCESS" | sort -u | head -10
```

报错原文：`fatal error: error in backend: Div of bitwidth greater than 32 not supported`。

**根因。** dav-3510 后端不把 64 位整数除法/取模指令降级为硬件指令，任何 `uint64_t` 的 `/`、`%` 都在 codegen 阶段触发该硬约束。典型来源是用 uint64_t 存全局线性偏移 `gmOffset`、元素总数 `mn`、列数 `N`，再做 `gmOffset % mn`、`ij0 / N`、`newJ % N` 之类的索引推算。改计算逻辑无效，必须在 div/mod 之前降位。

**处理。** div/mod 的操作数降到 32 位以内再运算。host 以 int64_t/uint64_t 传入的 tiling 字段，函数签名可保持 uint64_t，在函数入口 `static_cast<uint32_t>` 后再做除法取模。测试用例的最大 shape 在 uint32 范围内时该做法安全。

shape 超出 uint32 范围（来源例：约 86 亿元素的 bf16 shape）时截断会出错，改用软件 64 位除法（移位减法循环）或拆维避免单次 div 超限。

## 验证与边界

- 实测：ascend950（dav-3510）加 CANN 9.1.0，Triu 算子清缓存重编后全 14 个 dtype 实例化一致报同一 backend 错误；来源未记录降位之外的其他解法实测。
- a2/a3 是否同样受限未验证，迁移前先在目标平台编译确认。
- 降位解法的失效条件只有一条：参与 div/mod 的值真实超出 uint32 表示范围。此时任何截断都是静默数值错误，须走软件除法或拆维。

## 来源与关联

- 来源：arch35_64_div_mod_bitwidth_32.md（`ops/ascendc/runbooks/compilation/`），支持判别特征、后端约束与降位/拆维两条出路。
- int64 在向量与比较上的开销与窄化做法见 [int64 在向量与比较上的开销，拆高低位或窄化到 int32](../../optimization/compute-efficiency/int64-cost-split-32bit.md)。
