---
title: ASCENDC_TPL 的 TilingKey 按声明位域编码：dtype 占低 8 位，UINT 取列表索引
summary: 用 ASCENDC_TPL_ARGS_DECL 加 ASCENDC_TPL_SEL_PARAM 做多模板路由时，TilingKey 按声明顺序位域拼接：DATATYPE 参数占低 8 位、直接用 ge::DataType 枚举值，UINT 参数按传入值在声明列表中的索引编码。TilingKey=0 合法，不能用 EXPECT_GT 判匹配；UT 期望值按公式算或从实测回读，不能手推位偏移，也不能信设计稿的概念编号。
use_when:
  - kernel 二进制实例后缀是 _1/_257/_27/_283 这类值，与设计稿的概念编号对不上
  - op_host UT 断言 TilingKey 全部失败，期望值是按参数顺序手算的
  - EXPECT_GT(tilingKey, 0) 断言把 tiling 函数已 PASS 的用例判失败
  - 换了 dtype 或增删模板参数后，旧的 TilingKey 数值对不上新实例
platforms: [950]
exec_model: []
scope: [host, kernel]
tags: [domain/kernel-launch, domain/build, symptom/wrong-result, symptom/test-false-pass, mechanism/integer-width, technique/probe, api/ASCENDC_TPL_SEL_PARAM, api/ASCENDC_TPL_ARGS_DECL, api/ASCENDC_TPL_UINT_DECL, api/ASCENDC_TPL_DATATYPE_DECL, api/ASCENDC_TPL_SEL]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/ascendc_tpl_routing_tilingkey_encoding.md
---

# ASCENDC_TPL 的 TilingKey 按声明位域编码：dtype 占低 8 位，UINT 取列表索引

## 适用条件

- 用 ASCENDC_TPL 模板路由的多 dtype、多切分策略 kernel：kernel 侧 ASCENDC_TPL_ARGS_DECL 声明组合空间，host 侧 TilingFunc 末尾一个 ASCENDC_TPL_SEL_PARAM 完成编码，以及需要断言 TilingKey 的 op_host UT。手写 SetTilingKey 的算子不适用。
- 实测在 Ascend 950（Ascend950PR）加 CANN 9.1.0，规则由多个算子的 UT 实测与 kernel 二进制后缀反推归纳，机制出自 template_argument.h 源码。其他 CANN 版本按同样办法先核对。
- 8 位宽之外的位宽（16、32）行为未实测；枚举值大于 255 的 dtype 未测。

## 要点

**编码规则。** TilingKey 按参数声明顺序做位域拼接：先声明的占低位，后声明的依次向高位；位段宽度由声明给出。DATATYPE 参数（ASCENDC_TPL_DATATYPE_DECL 声明）占 8 位，直接编码 ge::DataType 枚举值；UINT 参数（ASCENDC_TPL_UINT_DECL 声明）编码为传入值在声明值列表（ASCENDC_TPL_UI_LIST）中的索引，非 0 基列表也按索引。最常见的两参数形态（DATATYPE 加 8-bit UINT）：

```
TilingKey = dtype枚举 + uint索引 * 256
fp16: FullLoad=1, ColSplit=257      bf16: FullLoad=27, ColSplit=283
```

**UINT_DECL 的第二参数是位宽，不是手工位偏移。** 多参数按声明顺序连续分配位段。实测反例：DATATYPE 加 4-bit 加 8-bit 的组合里第三个参数落在 bit 12，FLOAT16 加双缓冲的 key 是 4097，按"N=位偏移"手算是 257。两个 8-bit UINT 且无 DATATYPE 时第二个参占 bit 8：fp32 加 colsplit 的 key 是 256，kernel 后缀为 _0/_256/_1/_257/_2/_258。按"参数个数进制"心算（如 DTYPE*2+MODE）同样全错。

**UT 期望值的两个可靠来源。** 一是按公式独立推导再打印实测校准一次；二是直接取 ExecuteTiling 回读值（gtest 失败输出 `Which is:`，或打印 tilingInfo.tilingKey）固化为常量并注明来源。期望常量必须带推导注释，裸写 27、283 极易被误改成 2、3。三重证据对齐才采信：template_argument.h 机制、UT 实测值、构建产物 kernel 名后缀。

**TilingKey=0 是合法值。** FLOAT 枚举为 0 加单缓冲（0）的 key 就是 0。`EXPECT_GT(tilingKey, 0)` 当"模板匹配成功"断言会把合法用例误判失败，实测 10 例里错判 9 例。断言写公式计算的具体期望值。

**三个易错点。**

- ASCENDC_TPL_SEL_PARAM 的实参顺序必须与 ASCENDC_TPL_ARGS_DECL 的声明顺序逐一对齐，顺序错会路由到错误实例；host 侧忘调 SEL_PARAM 时编译能过但路由不到正确实例。
- UINT 传入值不在声明列表时返回 INVALID_TILING_KEY（0xFFFF...FFFF），不是 0。
- FP16 的 DT_FLOAT16=1 恰与"序号 1"巧合，只用 FP16 用例验证编码会全部通过而规则理解错误；首个断言用例用 FP32（DT_FLOAT=0）最容易暴露。

常用 ge::DataType 枚举值（与 ACL 枚举同值，可互验）：FLOAT=0、FLOAT16=1、INT8=2、INT32=3、INT64=9、BF16=27。

写 UT 前，先看构建产物 kernel 实例名后缀（或 binary config JSON 的 kernelName 字段），设计稿里的概念编号只是逻辑模板序号。

## 验证与边界

- 实测（Ascend950PR，CANN 9.1.0）：规则覆盖 DATATYPE 加 8-bit、DATATYPE 加 4-bit 加 8-bit（第三参落 bit 12，key=4097）、双 8-bit UINT（_0/_256/_1/_257/_2/_258）、2-bit interp 等组合；含 6 个 uint 参数的最大组 24 例逐条与公式吻合。
- 具体键值只对各自的声明组合成立：增删模板参数、调整声明顺序或换 dtype 后位段重新分配，必须重新实测或重推，不能沿用 1/257/27/283 这些数值。
- 16、32 位宽未实测；枚举值大于 255 的 dtype 未测；ASCENDC_DEBUG 编译路径走 EncodeTilingKey（带 selectParams 的完整编码），与 release 的 FastEncodeTilingKeyDirect 行为可能不同，未实测。
- 按逻辑序号（fp32+bilinear=0、fp32+nearest=1 这类）填 UT 期望会批量失败，实测 13 例；框架产出是位域值 0/256/1/257。

## 来源与关联

- 来源：ascendc_tpl_routing_tilingkey_encoding.md（ops/ascendc/runbooks/compilation/），支持位域编码规则、列表索引编码与 UT 期望值配方。
- 同工程里 TilingData 的定义与内嵌结构见 [融合算子的 TilingData 直接内嵌 SoftMaxTiling、TopkTiling plain struct](tilingdata-embed-api-structs.md)。
- 非零 tilingKey 未逐 key 注册导致 361001 的另一类路由问题见 [361001：tilingKey 与 funcEntry 的映射、非零 tilingKey 须逐 key 注册](../../debugging/host-and-tiling/err-361001-tilingkey-funcentry.md)。
