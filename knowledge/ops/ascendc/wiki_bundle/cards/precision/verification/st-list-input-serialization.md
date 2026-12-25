---
title: 标量列表输入按目标 dtype 宽度逐元素序列化，宽类型源数组禁整块拷贝
summary: ST 用例表用 int64_t 数组存 axes 这类标量列表，目标张量 dtype 是 INT32 时按目标宽度计字节数整块 aclrtMemcpy，多元素只拷出第一个元素的窄化值加零填充（{1,2} 被设备读成 {1,0}），kernel 按错误轴算出错值。逐元素 static_cast 到目标宽度写字节即可修复；单元素用例探测不到这类截断。
use_when:
  - ST 失败是错值而非全零，数值恰好像少算了一个轴的 reduce 结果
  - 上传拷贝长度按 nAxes 乘目标 elemSize 计算，源指针指向 int64_t 数组
  - 单元素 int32 或 int64 用例全过，多元素窄 dtype 用例才失败
platforms: [agnostic]
exec_model: []
scope: [host]
tags: [domain/verification, symptom/wrong-result, symptom/test-false-pass, mechanism/type-punning, api/aclrtMemcpy]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/st_axes_input_dtype_width_serialization.md
---

# 标量列表输入按目标 dtype 宽度逐元素序列化，宽类型源数组禁整块拷贝

## 适用条件

- aclnn ST 或自建诊断程序里构造 axes/dims/shape 这类标量列表输入，且张量 dtype 与 host 侧存放数组的元素宽度不一致的场景。与具体算子无关，机制是宿主侧字节布局的通用事实。
- 实测在 Ascend950PR、CANN 9.1.0 的 EuclideanNorm 算子 ST 上闭环；其他平台按机制推断可迁移。
- 只覆盖整型 dtype（int32/int64）。float 等其他宽度的标量列表未验证；源数组与目标 dtype 一致时（int64 数组配 int64 张量）不存在此问题。

## 要点

**判别：错值非全零，且数值对得上"少一个轴"。** `[2,3,4,5] axes=[1,2] fp16 keep_dims` 用例失败，dev=150.375 对 golden=115.4375；150.375 恰是只按 dim=1（shape 3）reduce、漏掉 dim=2（shape 4）的量级，提示设备侧实际收到的 axes 是 [1,0] 而非 [1,2]。同一轮里输出全 0 的用例是另一类根因（路由到桩 kernel），两者不要混在一份失败清单里整体归因到 kernel。

**根因：字节数按目标 dtype 算，源数组是宽类型。** 上传写成 `axesBytesTotal = nAxes * elemSizeOf(axesDt)`，再对 `int64_t` 源数组直接 `aclrtMemcpy(..., ACL_MEMCPY_HOST_TO_DEVICE)`。INT32、nAxes=2 时只拷 8 字节，覆盖的是 int64 值 1 的低 4 字节加高 4 字节 0，设备侧 int32[2] 读回 {1, 0}，第二根轴变成 0。错误只在"多元素加窄 dtype"组合出现，单元素 int32 或 int64 用例都碰巧正确，极易漏检。

**处理：逐元素 cast 到目标宽度再写字节。**

```cpp
static void buildAxesBytes(const Case& tc, std::vector<uint8_t>& bytes) {
    size_t es = elemSizeOf(tc.axesDt);
    bytes.resize((size_t)tc.nAxes * es);
    for (int i = 0; i < tc.nAxes; ++i) {
        if (tc.axesDt == ACL_INT64) {
            int64_t v = tc.axesRaw[i];
            std::memcpy(bytes.data() + (size_t)i * es, &v, sizeof(v));
        } else {  // ACL_INT32 及其他宽度兜底按 int32
            int32_t v = static_cast<int32_t>(tc.axesRaw[i]);
            std::memcpy(bytes.data() + (size_t)i * es, &v, sizeof(v));
        }
    }
}
```

两处上传调用点统一改走这个 helper，`aclrtMemcpy` 的源换成 `axesHostBytes.data()`。修复方向是构造正确的输入字节，不放宽容差也不改期望值：错值是测试自身污染了被测输入，golden 没有错。负数轴索引（如 [-2,-1]）经同样的逐元素窄化，行为正确。

**用例设计留探测点。** 构造 aclnn 输入字节流时一律按目标张量 dtype 宽度逐元素序列化，只要 `elemSize(目标) != sizeof(源元素)`，多元素整块拷贝必错。用例表存 int64_t 覆盖面最宽没有问题，但序列化必须显式 static_cast 到目标宽度；给"多元素窄 dtype 输入"至少留一个用例，单元素用例探测不到这类截断。

## 验证与边界

- 实测（Ascend950PR，CANN 9.1.0）：修复前该用例 dev=150.375 失败，修复后 PASSED（maxRel=0.000e+00），精度用例合计 5/5 通过，后续多轮全量回归保持通过。
- 其他宽度或 float 型标量列表未验证，按机制推断可迁移。
- 该修复属测试脚手架正确性，不改变被测算子任何行为；修完后设备侧仍见错值时另寻根因，例如 tiling 读 axes 的 placement 问题。
- 逐例分类先于整体归因：同批失败里"错值"与"全 0"签名不同，根因不同。

## 来源与关联

- 来源：st_axes_input_dtype_width_serialization.md（`ops/ascendc/runbooks/validations/`），支持判别信号、根因字节推导与逐元素序列化配方。
- 同类输入构造问题的转置与 stride 版本见 [非连续输入的 ST 构造](st-non-contiguous-tensor-construction.md)。
- 标量输入被赋非标量 shape 引发的另一类失败见 [561002 标量输入 shape 与 rank](../../debugging/host-and-tiling/err-561002-scalar-shape-rank.md)。
