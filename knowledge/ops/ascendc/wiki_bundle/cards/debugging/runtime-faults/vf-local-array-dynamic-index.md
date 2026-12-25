---
title: VF 里的数组动态索引：SIMT 栈数组输出静默全零，RegBase 数组化编译失败
summary: __simt_vf__ 函数体内栈数组按运行期变量下标索引时编译器生成错误代码，读写不落栈位，kernel 静默输出全零；__simd_vf__ 下把 RegTensor 组成数组加 unroll 则后端编译失败。前者改标量或直读 GM，后者用具名寄存器静态展开。
use_when:
  - SIMT kernel 编译通过、运行无报错，Convert 类 kernel 输出全零而未改动的 kernel 输出正确
  - 性能优化在 __simt_vf__ 函数里加 int32_t rowPtrStart[32] 这类栈数组缓存 GM 读
  - 多个轮转累加器写成 RegTensor acc[K] 用循环批量管理，编译在降低阶段失败
  - perf sweep 跑通但功能参数化用例全 FAIL，输出是 (0,0,0,0) 而 golden 非零
platforms: [950]
exec_model: [simt, regbase]
scope: [kernel, toolchain]
tags: [domain/compute-simt, domain/compute-regbase, symptom/wrong-result, symptom/compile-error, mechanism/compile-support, mechanism/register-residency, technique/bisect, api/RegTensor]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/simt_vf.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/simd_regtensor_array_compile_failure.md
---

# VF 里的数组动态索引：SIMT 栈数组输出静默全零，RegBase 数组化编译失败

## 适用条件

- 两类写法都源于同一个限制：VF 作用域里的数组语义不受支持。SIMT 一侧在 `__simt_vf__`/`__simt_callee__` 计算函数体内声明栈数组并做运行期变量下标索引；RegBase 一侧在 `__simd_vf__` 里把 RegTensor 组织成数组、用循环或模板批量管理。
- SIMT 栈数组的失效在 Ascend 950（dav-3510）CANN 9.0.0-beta.2 上实测（csr2gebsr 的 Convert kernel）。RegBase 数组化的编译失败来自负边界记录，无归档的复现细节，按"先最小示例验证"的流程消费。
- 传统 AscendC Vector（非 SIMT）编程模型的 UB 与栈行为不同，栈数组失效的结论不适用那里。a2/a3 未实测，推断同 SIMT 编译器可迁移。

## 要点

**SIMT：全零且无报错时先怀疑栈数组。** 失败形态很特别：编译无 error、运行无 errno，被改的 kernel 输出全零（如 `bsrColIndC` 与 `bsrValC` 全零），而未改动的 kernel 输出（如 `bsrRowPtr`）正确。机制是数组读写没有落到预期栈位置，前面的标记阶段与后面的填充阶段全部失效，输出保持初始全零缓冲。

判别用加减法做单点归因，不做逐行推理：先跑移除局部数组、直读 `__gm__` 指针的版本，再逐步叠加无关修复，最后单独加回局部数组缓存，看是否复现 FAIL。

```
含局部数组（rowPtrStart[32] 动态索引）  -> 全 FAIL
移除数组、Pass1 直读 __gm__ csrRowPtrA  -> 64/64 PASSED
仅加回局部数组缓存                      -> FAIL
```

修法：`__simt_vf__` 函数体内不用栈数组做运行期变量下标的动态索引。需要缓存多值时改用标量集合、`__ubuf__` 缓冲，或直接重读 `__gm__`。VF 函数声明规范只承诺参数支持 `__gm__ T*`/`__ubuf__ T*` 指针与标量类型，栈数组动态索引超出承诺范围。

**RegBase：先最小示例验证，再决定数组化。** RegTensor 往往对应编译器的特殊寄存器资源和静态 SSA 值，后端要在编译期确定每个对象与生命周期；数组、动态下标或某些 unroll 组合前端语法合法、后端无法降低，直接编译失败。写法本身不要默认成立：

1. 用最小 `__simd_vf__` 函数验证 RegTensor 数组声明、索引和循环展开是否受支持；
2. 不支持时改用具名 RegTensor，用显式分支或模板递归在编译期静态展开；
3. 缩短每个寄存器的活跃区间，避免一次声明过多槽位；
4. 可数组化的状态放到对齐 UB buffer，只把当前计算窗口载入具名寄存器。

两种代价值得先知道：静态展开增大代码体积与寄存器压力，转存 UB 增加 load/store 指令。

**放行前跑功能测试。** 这类问题编译通过、perf 也可能跑通，只跑 perf sweep 会放行一个功能全零的版本。引入局部数组或数组化重构后，必须跑全量功能参数化用例。

## 验证与边界

- SIMT 栈数组：Ascend 950、CANN 9.0.0-beta.2，csr2gebsr_test。含数组版本全部参数化用例 FAIL，最小用例输出 bsrColInd=(0,0,0,0) 而 golden 为 (1,2,1,2)；移除后 64/64 通过（37 参数化 + 26 异常 + 1 perf）；加减局部数组的对照锁定其为唯一元凶。
- 编译期常量下标（如 `rowPtrStart[2]`）是否同样触发未单独验证，本卡结论只覆盖运行期变量下标。
- RegBase 数组化：负边界记录，机制解释（静态 SSA 值无法数组化降低）为推断，没有归档的报错原文与版本号；落到具体工具链版本前先跑最小示例。
- 展开因子、尾循环、槽位轮转改法的结果一致性需按常规验证流程确认；静态展开后若编译时间、代码尺寸失控或寄存器溢出，减少展开。

## 来源与关联

- 来源：simt_vf.md（`ops/ascendc/runbooks/precision/`），支持 SIMT 栈数组全零的现象、二分判别与修法。
- 来源：simd_regtensor_array_compile_failure.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持 RegBase 数组化的编译边界与静态展开改法。
- RegBase VF 编译错误的修复顺序见 [RegBase VF 编译错误修复顺序](../compile-errors/regbase-vf-compile-fix-order.md)。
- SIMT helper 误标 `__simt_vf__` 的另一类编译失败见 [SIMT helper 误标编译失败](../compile-errors/simt-vf-helper-attribute-misuse.md)。
- RegTensor 驻留计算链的正面写法见 [RegTensor 驻留计算链](../../implementation/compute/regtensor-resident-compute-chains.md)。
