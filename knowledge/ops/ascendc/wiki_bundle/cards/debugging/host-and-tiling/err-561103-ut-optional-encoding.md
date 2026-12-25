---
title: Tiling UT 的可选输入：nullptr 崩、越界恒真、0 元素 shape 编码缺失
summary: Tiling UT 里可选输入有三种处理，各有限制：传 nullptr 在直调层即段错误；少传张量时 faker 的 GetInputTensor 越界返回非空、判空恒真，测不到缺失分支；把缺失编码为 0 元素 StorageShape 并让 tiling 侧按指针加元素数双条件判空，可对全部可选组合做完整断言。真实 aclnn 路径缺失输入得到 nullptr，与 UT 行为相反。
use_when:
  - "UT 直调 TilingFunc，可选输入槽在指针数组尾部补 nullptr，首用例即 Segmentation fault"
  - "只声明 2 个输入时 GetInputTensor(2) 仍非空，hasScales 判空恒真，tilingKey 多出标志位"
  - "想测可选输入缺失分支，注入 nullptr 或少传 TensorDescription 都得到退出码 139"
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/verification, symptom/crash, symptom/test-false-pass, mechanism/uninitialized-memory, technique/guard-check, api/GetInputTensor, api/GetInputShape, error/561103]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/tiling_gtest_optional_input_nullptr_segfault_placeholder_tensor.md
---

# Tiling UT 的可选输入：nullptr 崩、越界恒真、0 元素 shape 编码缺失

## 适用条件

- 带 optional 输入的算子写 op_host Tiling UT，两种工程形态都覆盖：dlopen liboptiling.so 的 CPU 直调 gtest（950 加 CANN 9.2.0 实测），tiling_context_faker 加 tiling_case_executor 框架（950 加 CANN 9.1.0 实测）。
- 真实 aclnn runtime 路径不适用：真实调用缺失可选输入得到 nullptr，行为与 UT 直调层相反，占位约定见关联卡。InfershapeContextFaker 的可选输入行为未测。
- 非双条件判空的存量 tiling（只看指针非空）见要点里对应的路线限制。

## 要点

**三种形态的判别对照。**

| 形态 | 信号 | 机制 |
| --- | --- | --- |
| nullptr 段错误 | 首个用例即 Segmentation fault (core dumped)，无 gtest 输出 | gert builder 与 TilingFunc 调用链解引用每个输入槽指针读 shape/dtype，直调层没有 runtime 的可选输入豁免 |
| 越界恒真 | 少传张量但 `GetInputTensor(N)` 仍非空，hasXxx 恒真 | faker 的 builder 对下标不做边界检查，越界读到残留值 |
| 0 元素编码正常 | tiling 的双条件判空随用例翻转，组合用例完整可断言 | UT 物化全部槽位，缺失表达为 0 元素 shape |

**路线一：全槽真实张量加 CaseIn 标志。** 输入槽按算子定义全量物化真实 `gert::Tensor`，可选输入给占位 shape {1}；"可选输入是否存在"的业务语义用用例参数（如 hasConvState）表达，不用张量存在性表达。tiling 实现内对可选输入的区分按真实 runtime 语义写（检查 `GetInputTensor(i)` 是否为 null）。代价是 UT 侧无从驱动"缺失"分支，缺失路径交给 ST Real 模式覆盖并在测试报告记为已知限制。

**路线二：越界恒真的掩位断言适配。** 只提供 2 个输入时 `GetInputTensor(2)` 仍返回非 nullptr，指针判空恒真。实测信号：tilingKey 期望 1 实得 257，即低 8 位 fp16 dtype 原始值 1、第 8 位 HAS_SCALES；dtype 各位的用例全过、标志位恒 1，即可定位到框架行为。两条死路不要再试：给 faker 注入 nullptr 张量指针，或让 NodeIoNum 与实际张量数不一致，两者都是段错误、退出码 139。可行适配是无该输入的用例只断言 TilingKey 的 dtype 位（`& 0xFF`）并在测试文件注明原因；被测 tiling 还依据可选输入改变其他字段（如 workspace 大小）时，那些分支同样测不到。

**路线三：0 元素 shape 编码缺失加双条件判空。** UT 不传 nullptr、不少传 TensorDescription，构造 0 元素 StorageShape 表示缺失，槽位与算子 IR 保持一一对应；tiling 侧判空从"仅指针"改为"指针非空加 shape 元素数大于 0"双条件：

```cpp
static gert::StorageShape MakeAbsentShape() { return gert::StorageShape({0}, {0}); }

auto IsOptionalPresent = [](gert::TilingContext* ctx, size_t idx) -> bool {
    auto shapePtr = ctx->GetInputShape(idx);
    if (shapePtr == nullptr) { return false; }
    auto shape = shapePtr->GetStorageShape();
    if (shape.GetDimNum() == 0) { return false; }
    int64_t n = 1;
    for (size_t d = 0; d < shape.GetDimNum(); d++) { n *= shape.GetDim(d); }
    return n > 0;
};
```

双条件对三类环境成立：faker 全槽物化时元素数判定生效，绕开越界恒真；真实图模式缺失输入的 `GetInputShape` 为 nullptr，由第一条件兜底；eager 模式 nullptr 可选输入推断生成 0 元素 placeholder，由元素数判定生效。该路线下掩位适配可回退为完整断言。

**不适用的机制。** `IrInstanceNum` 面向动态输入数量（多变长输入输出），不表达固定槽位的可选输入缺失。

## 验证与边界

- nullptr 崩：950 加 CANN 9.2.0 直调 gtest 单变量闭环，nullptr 换占位张量后 21 个用例全部执行完毕（预期失败的基线用例数不变）。越界恒真：950 加 CANN 9.1.0 faker 实测 tilingKey 257 对 1，单跑 filter 复现相同结果，排除用例间污染。0 元素编码：950 加 CANN 9.1.0 UT 28/28，7 个可选组合的标志位与用例设定一致。
- 0 元素编码要求 tiling 侧配合双条件；只看指针非空的 tiling 会把 0 元素 shape 判为"存在"，此时回到路线一。
- 真机可选输入缺失用例曾报 561103（ACLNN_ERR_INNER_NULLPTR）未闭环，tiling 判空修复不消除真机报错；"eager 下 GE 对 nullptr 可选输入生成 0 元素 placeholder"为推断标注，未直接观测。
- faker/builder 的越界行为是 CANN 9.1.0 的实现事实；后续版本若加了边界检查（缺失返回 nullptr），路线二适配过时、路线三的第一条件自然生效。

## 来源与关联

- 来源：tiling_gtest_optional_input_nullptr_segfault_placeholder_tensor.md（`ops/ascendc/runbooks/validations/`），支持三种形态、两条死路、掩位适配与 0 元素编码配方。
- aclnn 层对空可选输入的占位约定见 [可选输入输出为空时的占位约定](err-561103-optional-placeholders.md)。
- compileInfo 槽位引起的另一类 UT 段错误见 [Tiling UT 的 compileInfo 传 nullptr 无声段错误](tiling-ut-compileinfo-nullptr-segfault.md)。
