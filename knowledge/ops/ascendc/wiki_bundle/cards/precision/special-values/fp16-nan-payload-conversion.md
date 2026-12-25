---
title: fp16 与 bf16 转换通路丢 NaN：ACL host 转换与 bf16 标量 GM 读写
summary: 两类丢 NaN 的通路：CANN 9.1.0 host 库 aclFloatToFloat16(NaN) 得 0x7bff、aclFloat16ToFloat 对 exp=0x1F 段返回有限值，测试数据往返后 NaN 变 65504；arch35 上 GlobalTensor<bfloat16_t> 的标量 GetValue/SetValue 把 0x7FC0 读成 0。规避都走位级：NaN 透传加规范位模式、指数段特判；bf16 数据全程按 uint16 位模式读写。
use_when:
  - 测试报 actual 与 expected 是同一个有限值仍判 mismatch，注入 NaN 的位置输出正常值
  - aclFloatToFloat16(NAN) 的原始位是 0x7bff，即 fp16 最大值，而不是 0x7e00
  - bf16 add 用例 golden=nan(0x7fc0) 而 actual 是 0x8000、0x0000 或普通值，amax/amin 用例反而通过
  - fp16/fp32 的特殊值用例全通过，只有 FP16 组合或只有 bf16 路径失败
platforms: [950]
exec_model: []
scope: [host, kernel]
tags: [domain/precision, domain/verification, symptom/precision-mismatch, symptom/wrong-result, mechanism/nan-propagation, mechanism/type-punning, technique/bit-exact-compare, api/aclFloatToFloat16, api/aclFloat16ToFloat, api/GetValue, api/SetValue, api/ReinterpretCast]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/acl_fp16_conversion_nan_lost.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/arch35_bf16_gm_scalar_nan_lost.md
---

# fp16 与 bf16 转换通路丢 NaN：ACL host 转换与 bf16 标量 GM 读写

## 适用条件

- 两类通路各有一张规避配方：aclnn 测试程序在 host 侧用 ACL 转换函数生成或读回 fp16 特殊值数据；kernel 在 arch35 上对 GM 的 bf16 张量做标量读改写。fp16/fp32 的 kernel 标量通路实测 NaN 传递正常，host 侧 bf16 手写位运算路径天然保 NaN，都不需要这层规避。
- 实测：host 库行为来自 cann-9.1.0 x86_64 host 库（ascend950 环境）；bf16 标量通路来自 Ascend950PR（arch35）加 CANN 9.1.0 的 scatter 类算子。设备侧 Cast 的饱和丢 NaN 是另一层机制，见关联卡。
- 其他 CANN 版本的 host 库行为未验证，更高版本可能已修，换环境先重跑探针。

## 要点

**host 侧：ACL 转换函数只坏 exp=0x1F 的特殊值段。** 判别签名：注入 NaN 的用例报 actual 与 expected 显示同一个有限值仍判 mismatch（如 `idx=4 actual=0.418213 expected=0.418213`），且只有 FP16 dtype 组合失败、FP32 与 BF16 组合通过。写独立探针程序直接调转换函数对拍：

```text
aclFloatToFloat16(NAN)   raw bits=0x7bff   # fp16 最大值 65504，不是 NaN
aclFloat16ToFloat(0x7e00) = 98304          # 0x7e00 是 NaN 编码，读回有限值
Inf+(7c00) acl=65536；1.0 / 2.0 / ±0 与手工转换一致
```

规避三步：生成期望值时 NaN 透传，不做 dtype 舍入；写设备输入时 NaN 用规范 quiet NaN 位模式（fp16 0x7e00、bf16 0x7fc0）直接 memcpy，不走 `aclFloatToFloat16`；读回时只对 exp==0x1F 段手动还原（尾数非 0 组装 0x7fc00000 的 quiet NaN、尾数为 0 组装 0x7f800000 的 Inf，符号位搬到 bit31），普通值继续委托库。只特判探针确证坏掉的指数段：第一版把读回换成全手动 FP16 转 FP32 转换器，普通值也跟着错（约 256 倍偏差、56/401408 mismatch）；仅特判版 48/48 通过，+Inf、-Inf、全零、上溢用例无回归。

**kernel 侧：bf16 标量 GM 通路把 0x7FC0 读成 0。** 判别签名：bf16 加法特殊值用例报 `golden=nan(0x7fc0)` 而 actual 是 0x8000（负零）、0x0000 或普通值；bf16 的 amax/amin 特殊值用例反而通过，因为比较对 NaN 恒 false、返回另一操作数，部分数据分布下与 golden 巧合一致；fp16/fp32 全通过。比对脚手架对失配位置打印 2 字节 hex 位模式，是区分数值错与位模式错的关键。

规避：bf16 数据全程按 uint16 位模式流动，`GlobalTensor<bfloat16_t>` 改用 `ReinterpretCast<uint16_t>()` 视图做 `GetValue`/`SetValue`，算术在 float 上进行（位级转 float 用位复制，转回 bf16 用带就近舍入的移位），kernel 内不物化 __bf16 标量。两个配套要点：模板类内必须写 `.template ReinterpretCast<uint16_t>()`，缺 template 关键字会编译失败，且编译失败会被陈旧二进制掩盖成修复无效；修复后干净重建并核对 kernel .o 时间戳，确认新代码进了二进制。

## 验证与边界

- host 侧：探针确证库只坏特殊值段后，三步规避使 NaN 用例通过、ST 48/48（cann-9.1.0 x86_64 host，ascend950 实机）。库内部缺陷根因（为何落到 0x7bff）未追，推测是把 exp=0x1F 按 0x1E 处理；signaling NaN 位模式未单独处理；denormal 委托库路径未独立复验。
- kernel 侧：位模式通路修复后 bf16 加法与 amax/amin 特殊值用例 MERE、MARE 均为 0，全量 ST Real 875/875（arch35，CANN 9.1.0）。NaN 被改写的精确环节（标量 load、寄存器传递还是 store）未做指令级隔离，结论以整条 __bf16 标量通路不可信、uint16 通路已验证的形式成立。
- 位模式通路保值不规范化：多个合法 NaN payload 会按位原样传递，golden 若做 NaN 规范化比较需另行适配。
- 其他架构的 bf16 标量通路行为未验证，可用同一 uint16 位模式方法规避并实测确认。

## 来源与关联

- 来源：acl_fp16_conversion_nan_lost.md、arch35_bf16_gm_scalar_nan_lost.md（`ops/ascendc/runbooks/precision/`）。前者支持 ACL host 转换函数的特殊值段缺陷、探针对拍与三步规避；后者支持 bf16 标量通路丢位模式的判别签名与 uint16 位模式通路。
- 设备侧 Cast 饱和丢 NaN 与 Inf 见 [Cast 饱和丢 NaN 与 Inf](cast-satmode-drops-nan-inf.md)。
- 比较与保护写法里 NaN 的方向问题见 [三目比较与保护的 NaN 方向](nan-propagation-max-min.md)。
