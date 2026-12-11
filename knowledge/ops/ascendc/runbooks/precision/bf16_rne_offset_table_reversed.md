---
type: "Runbook"
title: "bf16 RNE 高低半字偏移表写反"
description: "f32→bf16 RNE 链的 offH_/offL_ 指向写反：特殊值探针 n=16 为 15、n=65536 为 65659，随机 raw f32 n=65536 全错（65536）；交换后 TOTAL_BAD=0。"
tags: [task.debugging, topic.compute.elementwise.type_conversion, topic.alignment]
status: stable
sources: []
created_at: '2026-12-04T03:44:48Z'
updated_at: '2026-12-04T03:44:48Z'
platforms: [310p]
---
# bf16 RNE 高低半字偏移表写反
## 现象

在 Ascend310P3（dav-m200，CANN 9.0.0）上首次把自研 bf16 收窄链接入前，按流程先跑逐位探针 `probe_bf16_cast.py`。mode 2（f32→bf16）在 16 元素特殊值用例上 `TOTAL_BAD=15`，同一探针的 n=65536 特殊值用例 `TOTAL_BAD=65659`；随机原始 f32 位型 n=65536 时 65536 个全错；打印出的候选值与参考值呈「高低半字互换」特征：

```
bad[0] ours=0x7a22 ref=0x2206 ours_f=2.10288023e+35 ref_f=1.81603864e-18
bad[1] ours=-0x5f3c ref=0x20d9 ...
```

即我们的输出 `0x7a22` 恰是输入 f32 `0x7A222206` 的高半字（正确 RNE 结果），而参考（device torch）给的 `0x2206` 是低半字——一开始看起来像是 torch 错了；但同一探针的 mode 0（bf16→f32）全部 `TOTAL_BAD=0`，说明比较框架本身没问题。

## 适用场景

- 工程形态：kernel 直调（Ascend C 自定义 kernel + 位级探针）。
- API 路径：`CreateVecIndex`、`Muls`、`Adds`、`Gather(dst, src, srcOffset<uint32_t>, srcBaseAddr, count)`。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：same_operator（SlaFwd 的 bf16 收窄链）；偏移表构造方式可迁移到同类位级转换。
- 路线优先级：recommended_fastpath。
- 不适用/未验证：非 bf16 位级转换不适用。

## 根因

`Bf16Narrower::Init` 里构造两张 byte-offset 表：

```cpp
CreateVecIndex(hi, 0, kRneChunk);
Muls(hi, hi, 4, kRneChunk);      // 4i   = low half-word
Adds(lo, hi, 2, kRneChunk);      // 4i+2 = high half-word
offH_ = hi.ReinterpretCast<uint32_t>();   // ← 写反了
offL_ = lo.ReinterpretCast<uint32_t>();   // ← 写反了
```

`offH_` 本应指向高半字 `4i+2`，`offL_` 指向低半字 `4i`；实际反接后，RNE 链把「低半字」当成 bf16 的高半字来舍入，输出自然变成输入的低半字/错误位型。mode 0 不走这两张表，所以全绿——这正是定位的关键对照。

## 解决配方（before → after）

```cpp
// before
CreateVecIndex(hi, static_cast<int32_t>(0), static_cast<uint32_t>(kRneChunk));
Muls(hi, hi, static_cast<int32_t>(4), kRneChunk);
Adds(lo, hi, static_cast<int32_t>(2), kRneChunk);
offH_ = hi.ReinterpretCast<uint32_t>();
offL_ = lo.ReinterpretCast<uint32_t>();

// after
CreateVecIndex(hi, static_cast<int32_t>(0), static_cast<uint32_t>(kRneChunk));
Muls(hi, hi, static_cast<int32_t>(4), kRneChunk);   // 4i   = low half-word
Adds(lo, hi, static_cast<int32_t>(2), kRneChunk);   // 4i+2 = high half-word
offH_ = lo.ReinterpretCast<uint32_t>();
offL_ = hi.ReinterpretCast<uint32_t>();
```

交换后重新增量构建并重跑探针：mode 0 与 mode 2 在 n=16/48/128/4096/4112/8240/65536、特殊值、2×65536 随机原始位型上全部 `TOTAL_BAD=0`。

## 设计决策

- 用「高/低半字两张表」而不是在 kernel 里做向量 shift：dav-m200 的向量 ShiftLeft/ShiftRight 不支持（`ASCENDC_REPORT_NOT_SUPPORT`），只能用 `Gather` 按字节取半字。
- 表在 `Init` 里用 `CreateVecIndex + Muls + Adds` 生成一次，避免 host 传表。

## 系统信息

- 工具链：CANN 9.0.0，`SOC_VERSION=Ascend310P3`。
- 平台：Ascend310P3（dav-m200）。
- 相关文件：`op_kernel/sla_kernels.cpp`（`Bf16Narrower::Init`）、`perf/101_SlaFwd/opt_iter_02/probe_bf16_cast.py`。
- 验证命令：`python3 probe_bf16_cast.py`（device 1，flock）。

## 预防

- 位级转换的偏移表命名要带单位与语义：`offH_ = 4i+2`、`offL_ = 4i`，不要用 `hi/lo` 这种容易反接的变量名。
- 先跑 mode 0（不依赖 RNE 表）作对照：若 mode 0 绿、mode 2 红，优先查 RNE 链/偏移表，而不是 torch。
- 用随机原始位型 + 特殊值，而不是只用正态分布数据；后者会掩盖位型级错误。

## 验证信号

- 修复前 mode 2：16 元素特殊值 `TOTAL_BAD=15`；n=65536 特殊值 `TOTAL_BAD=65659`；随机原始 f32 位型 n=65536 全错（65536/65536）（来源平台：310p；证据等级：tool_observed）。
- 修复后 mode 0/2：n=16/48/128/4096/4112/8240/65536、特殊值、2×65536 原始位型全部 `TOTAL_BAD=0`；`PROBE_RESULT=PASS`（来源平台：310p；证据等级：tool_observed）。
- 接入后 R2 全量精度 50/50、确定性 5/5（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只验证了 dav-m200 + CANN 9.0.0。
- 偏移表假定 f32 小端布局：低半字在 `4i`、高半字在 `4i+2`；换平台需重验。
- 未决项：无。

## 坏实践

- 只跑正态随机数据就判定位级转换正确。
- 看到「torch 参考值像低半字」就怀疑 torch，而不先做 mode 0 对照。
- 用 `hi/lo` 命名却不在注释里写死字节偏移。

## 误诊

- 首轮探针输出看起来像「device torch 的 bf16 cast 把低半字当结果」，曾怀疑 torch_npu 的 bf16 cast 有 bug；实际是自己的 `offH_/offL_` 反接。
