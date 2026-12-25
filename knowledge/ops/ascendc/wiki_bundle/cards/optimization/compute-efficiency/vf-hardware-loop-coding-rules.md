---
title: VF 循环退化成 Software Loop：uint16_t 计数、从 0 递增、循环内不跳转
summary: VF 里的 for 循环符合编码规范时被编译器优化成 Hardware Loop；不符合时由迭代变量和条件判断构成 Software Loop，VF 循环优化不会开启。迭代变量用 uint16_t、从 0 起每次加 1、循环内不放 if/else 和三元运算符、执行中不改循环边界，尾块判断改写成循环次数为 0 或 1 的 for。成员变量先读到局部变量，与索引无关的语句提到循环外，地址写成各层计数乘常量再相加的形式。
use_when:
  - VF 里的循环在编译结果或性能分析中由标量计数与跳转驱动，没有生成 Hardware Loop
  - 循环体里用 if (hasTail) 或三元运算符做尾块分支
  - 循环写成 for (uint16_t i = 2; i < n * 3; i += 2)，起点不是 0 或步长不是 1
  - 循环边界和地址偏移直接读 tiling 结构体的成员变量
platforms: [950]
exec_model: [regbase]
scope: [kernel]
tags: [domain/compute-regbase, symptom/perf-regression, mechanism/scalar-bound, mechanism/instruction-throughput, api/LoadAlign, api/StoreAlign, api/AddrReg, api/CreateAddrReg]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/operator_practice/simd_operator_optimization/vector_compute/vf_optimization/vf_loop_optimization.md
---

# VF 循环退化成 Software Loop：uint16_t 计数、从 0 递增、循环内不跳转

## 适用条件

- Ascend 950PR&950DT 系列产品上，用 Vector Function（VF）写的向量循环。VF 内最多四层嵌套循环，每层还可以有多个串行循环，也支持循环外的向量操作和标量操作；控制结构只支持 for 循环和条件判断，不支持 switch、do-while 和 while-do。
- 规则出自官方指南。指南没有附改成 Hardware Loop 前后的耗时数据，也没有说明怎样从编译产物确认 Hardware Loop 已生成。
- 不覆盖 VF 内指令依赖与寄存器上限的问题，也不覆盖 SIMD 基础 API 的循环写法。

## 要点

**先分清两种循环。** 循环满足编码规范时被编译器优化成 Hardware Loop；不满足时，循环逻辑由迭代变量和条件判断语句构成 Software Loop，VF 循环优化不会开启。编译结果或性能分析里看到循环由标量计数与跳转驱动，就是 Software Loop。

**四条编码规则。**

| 规则 | 要求 | 违反时的写法 |
| --- | --- | --- |
| 迭代变量类型 | VF 内所有循环的迭代变量都是 `uint16_t` | `int i`、`uint32_t i` |
| 起点与步长 | 起点为 0，每次迭代递增 1 | `for (uint16_t i = 2; i < LoopBound*3; i+=2)` |
| 循环内不跳转 | 不出现 if/else、三元运算符 `?:` 等条件判断跳转 | 循环体内 `if(cond){...}` |
| 边界不变 | 一旦执行，循环计数和边界不允许被更改 | 循环体内改写边界变量 |

编译器会尽可能消除循环内的 if/else，但不做完全性保证。要拿外层循环的计数做本层边界时，先把外层计数复制到另一个寄存器，再用它做循环边界。

**尾块分支改成循环。** `if constexpr` 在编译期完成，没有运行时开销，但条件必须是编译时常量，不能依赖运行时变量。运行时条件用 `for(1)` 替代 if：循环次数是 0 或 1，条件不成立时循环体不执行。在当前硬件条件下，Vector 侧执行循环的性能远好于条件分支跳转。

```cpp
// 反例：if 判断尾块
uint16_t tailK = srcK % floatRepSize;
uint16_t hasTail = 0;
hasTail = !!tailK;          // tailK 非 0 时为 1
if (hasTail) {
  // 尾块处理内容
}

// 正例：for(1) 代替 if
uint16_t tailK = srcK % floatRepSize;
uint16_t hasTail = 0;
hasTail = !!tailK;
for (uint16_t i = 0; i < hasTail; i++) {
  // 尾块处理内容
}
```

**成员变量先读到局部变量。** VF 内直接访问结构体或类对象的成员变量，相当于把内容从栈搬到 Tensor 寄存器，再通过地址访问 Tensor 上的内容，这会让 VF 融合失效。进循环之前把 `tiling.srcK`、`tiling.srcM` 这类成员复制到局部变量：

```cpp
// 反例：循环内读成员变量
for (uint16_t i = 0; i < (uint16_t)tiling.srcM; i++) {
    AscendC::ReduceMax(maxAddr + i * FLOAT_NUM_PER_BLK, srcAddr + i * tiling.srcK, workAddr, (uint16_t)originalSrcShape.k);
}

// 正例：先复制到局部变量
uint16_t srcK = tiling.srcK;
uint16_t srcM = tiling.srcM;
uint16_t reduceK = FLOAT_NUM_PER_BLK;
uint16_t originK = (uint16_t)originalSrcShape.k;
for (uint16_t i = 0; i < srcM; i++) {
    AscendC::ReduceMax(maxAddr + i * reduceK, srcAddr + i * srcK, workAddr, originK);
}
```

**与索引无关的语句提到循环外。** for 循环里不依赖索引的语句每轮都会执行一次。下面 `Duplicate` 的结果不随 `i` 变化，放到循环外只执行一次，循环内只剩 `StoreAlign`：

```cpp
AscendC::Reg::RegTensor<T> dstReg;
AscendC::Reg::MaskReg mask = AscendC::Reg::CreateMask<T>();
AscendC::Reg::Duplicate(dstReg, scalarValue);          // 提到循环外
for (uint16_t i = 0; i < repeatTimes; i++) {
    AscendC::Reg::StoreAlign(dstAddr + i * oneRepeatSize, dstReg, mask);
}
```

**地址按计数乘常量相加的形式写。** 循环里的搬入搬出要算地址偏移，会引入标量计算开销。地址写成 `srcAddr + i * const1 + j * const2 + k * const3 + m * const4` 时，编译器有机会用地址寄存器（AddrReg）接管地址计算，消除这部分标量消耗，地址寄存器最多支持四层循环寻址：

```cpp
// 源码写法
for(uint16_t i = 0; i < extent1; i++){
    for(uint16_t j = 0; j < extent2; j++){
        for(uint16_t k = 0; k < extent3; k++){
            for(uint16_t m = 0; m < extent4; m++){
                AscendC::Reg::LoadAlign(srcReg, srcAddr + i * const1 + j * const2 + k * const3 + m * const4);
            }
        }
    }
}
// 编译器识别后的形式：循环嵌套不变，最内层换成下面两行
AscendC::Reg::AddrReg aReg;   // 声明在四层循环之外
aReg = AscendC::Reg::CreateAddrReg<T>(i, const1, j, const2, k, const3, m, const4);
AscendC::Reg::LoadAlign(srcReg, srcAddr, aReg);
```

编译器通过 `LoadAlign`、`StoreAlign` 这类指令做模式匹配；直接用 AddrReg 存偏移量或调用其他底层接口，可能限制编译器的全局优化。四层循环构成连续访问时，地址可以简化成一维：

```cpp
for (uint16_t i = 0; i < repeatTimes; ++i) {
    AscendC::Reg::LoadAlign(dstReg, srcAddr + i * oneRepeatSize);
    AscendC::Reg::StoreAlign(dstAddr + i * oneRepeatSize, dstReg, mask);
}
```

## 验证与边界

- 编码规范、成员变量访问、指令分布和地址管理四部分出自官方指南，指南未附平台实测数据与 CANN 版本标注；950 以外的平台先核对对应的编译器文档。
- `if constexpr` 只适用于编译期已知的条件；运行时条件靠 `for(1)`，它的收益来自 Vector 侧执行循环快于条件分支跳转这一硬件行为。
- 编译器对循环内 if/else 的消除不做完全性保证，写法上仍然不放条件跳转。
- 指南没有给出确认 Hardware Loop 已生成的方法。改写前后保持问题规模、尾块和索引语义一致，并保留改动前的版本，便于对照编译结果。

## 来源与关联

- 来源：vf_loop_optimization.md（`ops/ascendc/guides/operator_practice/simd_operator_optimization/vector_compute/vf_optimization/`），支持编码规范、成员变量访问、指令分布与地址管理四部分及全部示例。
- 多个 VF 自动融合的前提是循环已写成 Hardware Loop，见[多个 VF 没有自动融合](vf-fusion-conditions-continuous-api.md)。
- 循环内指令依赖与寄存器上限见[VF 双发靠无依赖指令填队列](regbase-dual-dispatch-limits.md)。
- 连续非对齐搬入搬出的循环写法见[VF 连续非对齐搬运](../../implementation/data-movement/vf-continuous-unaligned-load-store.md)。
- VF 编译失败的修复顺序见[RegBase VF 编译错误按固定顺序修](../../debugging/compile-errors/regbase-vf-compile-fix-order.md)。
