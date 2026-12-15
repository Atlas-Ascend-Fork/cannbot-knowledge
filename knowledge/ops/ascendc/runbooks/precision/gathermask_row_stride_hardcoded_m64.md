---
type: "Runbook"
title: GatherMask 行距写死 M64/8，Lp=128 时行和全错
description: 用 GatherMask 抽取每行行和时，GatherMaskParams 的行距固定为 M64/8；Lp=128 的平面行距翻倍，行和取到错误数据，mixed 门新增 3 例 MR 大跌。
tags: [task.debugging, topic.data_movement, topic.alignment]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/compare_and_select/GatherMask.md
    role: primary
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-04T01:47:01Z'
platforms: ["310p"]
---

# GatherMask 行距写死 M64/8，Lp=128 时行和全错

## 现象

把 NYST-B 的 softmax 归一化改成“`GatherMask` 取每行行和 → 一次 `Div` 求倒数”后，默认 quick 的 10 个代表例（全是 Lp=64）精度与性能都正常；但附加的 mixed 容差门从基线 43/50 掉到 40/50，新增失败恰是 case23/27/36（Lp=128 或 bf16 长 landmark），MR 大幅下降（0.5 量级），不是既有的 vendor-parity 失败集合。主精度门（2×ref）此时仍通过。

## 适用场景

- 工程形态：kernel 直调；softmax 行和/行首提取用 `GatherMask` 一次抽取。
- API 路径：`GatherMask(dst, src, pattern, …)` + `GatherMaskParams(repeatTimes, repeatStride?, srcStride/blkStride, dstStride?)`，这里的块行距单位是 32B block。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002）+ CANN 9.1.0（上板实测）。
- 适用粒度：`platform_wide`（任何 `GatherMask` 行抽取）。
- 路线优先级：`recommended_fastpath`。
- 不适用/未验证：Lp=64 的单块平面不受影响。

## 根因

`GatherMaskParams(1, validRows, M64 / 8, 0)` 的第三个参数是源平面相邻行的步长（32B block 数）。行和为 `[M64, Lp]` 平面，行距应是 `Lp * 4 / 32 = Lp / 8`。写死 `M64 / 8`（Lp=64 时的正确值）后：

- Lp=64 → `Lp/8 == M64/8 == 8`，正确；
- Lp=128 → 正确步长 16，实际用 8，GatherMask 每隔半行取一次 → 取到的“行和”是平面中部/错位元素，`Div` 得到的倒数整行错。

默认 quick 集全是 Lp=64，因此性能筛查与主精度都“通过”，只有 mixed 长 landmark 例暴露。

## 解决配方

before：

```cpp
                   GatherMaskParams(1, validRows, M64 / 8, 0), rsvdRows);
```

after：

```cpp
                   GatherMaskParams(1, validRows, Lp / 8, 0), rsvdRows);
```

## 设计决策

- 用 `Lp / 8`（由平面宽度推出）而不是再引入常量：行距是布局属性，任何写死 64 的表达式在 Lp=128 都会错。
- 同时保留“逐行 `Muls`”而不用 Broadcast 归一化（Broadcast 路线已被判负，见对应卡），所以本修复只改行距，不改数值轨迹。
- 属 `recommended_fastpath`。

## 系统信息

- 工具链：CANN 9.1.0 / Ascend310P3。
- 相关文件：`kernel/op75_nyst_b_310p.cpp`（行和 GatherMask）。
- 探针：mixed 容差门 `verification_ascendc.py`（含 Lp=128 例）；定向 case23/27/36。

## 预防

- 所有 `GatherMaskParams`/`DataCopyParams` 的步长表达式都用“平面宽度推出”，禁止出现 `M64` 常量。
- 性能筛查用 quick 代表集时，必须另外跑一次含 Lp=128 的 mixed/全量门，防止“代表集全 Lp=64”的假绿。

## 验证信号

来源：op75 第 1 轮 B 变体（一遍 s3 + bf16 出口），mixed 门掉到 40/50 后定位行距，改一个参数后重跑。

- 修复前 mixed：`pass=40/50`，新增失败 `[23,27,36]`，MR 大幅下降（来源平台：310p；证据等级：tool_observed）。
- 修复后 mixed 恢复 `43/50`，失败集合回到基线 `[11,12,25,28,29,40,44]`，case27/36 的 MR=1.0（来源平台：310p；证据等级：tool_observed）。
- 定向 Lp=128 三例 3/3 通过（来源平台：310p；证据等级：tool_observed）。
- 最终全量主精度 50/50 PASS（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只影响 Lp>64 的平面；Lp=64 时 `M64/8` 恰等于 `Lp/8`。
- 未验证场景：若把行和平面改成其它行距（例如带 padding 的 `Lpp`），表达式需改成 `Lpp/8`。
- 未决项：无。

## 坏实践

- 在“行距”位置写 `M64/8` 这种“看起来像对齐常量”的表达式；它在单块形状下永远正确，掩盖了布局依赖。
- 只用默认 quick 的 10 例做精度判断（它们可能全是同一 Lp）。

## 误诊

- 一度怀疑“新加的长序列一遍 s3 扩展（Sp>2048）导致 f32 小 landmark 近奇异混沌”，核对形状后发现失败例的 Sp 只有 192/256/448，排除该假设（agent_reported）。
