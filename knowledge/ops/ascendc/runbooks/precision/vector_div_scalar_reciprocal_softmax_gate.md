---
type: "Runbook"
title: Vector Div 求逆换掉标量倒数：边界例越精度门
description: 把逐行标量 1.0f/x + Duplicate 换成常量行 Div 求逆后，三个边界例从 1 ulp 级抬到 1.1–1.4e-3 越过 2×ref 门；恢复标量倒数后误差逐点回到基线，该向量化在 parity 门下应禁用。
tags: [task.optimization, task.debugging, topic.precision, topic.attention, topic.compute.normalization]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/memory_vector_compute/basic_arithmetic/Div.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-11T07:14:16Z'
platforms: ["310p"]
---

# Vector Div 求逆换掉标量倒数：边界例越精度门

## 现象

在 310P 纯 kernel 的双轴注意力上做性能优化时，剖析显示小例每次调用 attention kernel 的标量占比约 75%，其中一个热点是 **softmax 分母的行倒数**：原实现每行 `GetValue` 取出分母，用标量 `1.0f / l` 求逆，再 `Duplicate` 成整行广播块（64 行 = 64 次标量读 + 64 次 Duplicate）。该改动把它和"行最大值"一起向量化：

- 行最大值：`WholeReduceMax` + 共享偏移表 `Gather`（这一半保留下来了）；
- 行倒数：`Gather` 取出分母到 `rmT`，再 `Duplicate(rmax, 1.0f, T64*T64); Div(rmax, rmax, rmT, T64*T64);`

编译通过、构建成功，风险探针批（case4/7/36/46，覆盖小 fp16、中 fp32、hd=477 长序列 fp16、超长 W fp32）立刻出现三个边界失败：

```
.case  4 json_line=5 x=[1, 64, 13, 13]   dim=64   heads=4  hd=16  inner=64   dtype=float16 err=1.2624e-03/2.3901e-04 gate=1.0000e-03 FAIL
case  7 json_line=8 x=[2, 640, 9, 19]    dim=640  heads=10 hd=64  inner=640  dtype=float32 err=8.4943e-04/1.6976e-04 gate=1.0000e-03 PASS
.case 36 json_line=37 x=[1, 4776, 11, 13] dim=4776 heads=10 hd=477 inner=4770 dtype=float16 err=1.3979e-03/6.3860e-04 gate=1.2772e-03 FAIL
case 46 json_line=47 x=[2, 1186, 9, 1848] dim=1186 heads=16 hd=74 inner=1184 dtype=float32 err=1.1095e-03/5.1515e-05 gate=1.0000e-03 FAIL
==== 1/4 PASS; FAIL=3 ====
```

注意这些数的量级：比基线（1.9e-4 / 1.6e-4 / 3.4e-4 / 5.1e-5）高一个数量级，但仍在 1e-3 附近——典型的"轨迹漂移刚好压线"，不是布局错（布局错是 1e-1 量级）。

## 适用场景

- 工程形态：torch-extension raw-launch 纯 kernel，kernel 内手写在线 softmax（QK → 行 max → exp → 行和求逆 → P@V），host 只 staging/launch。
- API 路径：`WholeReduceMax` + 字节偏移表 `Gather`（取值/广播）、`Div`（常量行除张量）、`Duplicate`、`Muls`。
- 验证过的平台与 CANN 版本：Ascend310P3（DAV_2002 / dav-m200），CANN 9.1.0，上板实测（fp16 与 fp32 输入都复现）。
- 适用粒度：`operator_family` —— 凡是按"参考 eager 的逐位轨迹"验收（门 `max|ours-gold| <= max(2*max|ref-gold|, 1e-3)` 一类）的注意力/归一化 kernel。
- 路线优先级：`banned`（用向量 `Div` 替换逐行标量倒数）。可行替代：保留标量倒数（`safety_fallback`，见下）。
- 不适用/未验证：只按绝对容差（如 1e-2）验收、或参考本身不做逐行倒数（例如用 `Reciprocal` 全程）的实现，本约束不成立（未验证）。

## 根因

判别链（实测）：

1. 先确认误差不是行统计本身错。用分层 dump 对拍 case4 的两条轴：

```
qkv max 0.0001220703125 mean 1.1815122213931772e-08
q_stage max 0.0001220703125 mean 2.973619217527812e-08
ctx max 0.001708984375 mean 6.31061993772164e-05 actual_absmax 0.11859130859375 expected_absmax 0.118896484375
out_sum max 0.085906982421875 mean 0.01700638048350811
```

`qkv`/`q_stage` 与基线逐位一致（1.22e-4），而 `ctx`（attention context）从基线的 6.1e-5 抬到 1.7e-3（约 28 倍）——误差首次出现在 attention 输出归一化这一步。`mode1` 长键块路径也同步恶化，说明不是某条分支的索引问题，而是归一化数值本身。

2. 把该处的倒数实现**只**回退成标量形式（行 max 的 `WholeReduceMax`+`Gather` 保留不动），保留全部其它改动，同一批探针：

```
.case  4 ... err=1.9306e-04/2.3901e-04 gate=1.0000e-03 PASS
case  7 ... err=1.5890e-04/1.6976e-04 gate=1.0000e-03 PASS
.case 36 ... err=3.4094e-04/6.3860e-04 gate=1.2772e-03 PASS
case 46 ... err=5.1409e-05/5.1515e-05 gate=1.0000e-03 PASS
==== 4/4 PASS; FAIL=0 ====
```

四个数与基线逐点相同（bit 级一致），单变量对照闭合：**误差全部来自"逐行标量 `1.0f/x` + `Duplicate`"被换成"整平面 `Div(1.0, l)`"**。

推测机制（未实测确认）：两种写法在数学上是同一个商，但落地的指令与舍入路径不同——标量倒数是一次标量除法后广播，向量 `Div` 是逐 lane 走向量除法器。参考实现（eager 图）走的是逐行标量求逆，因此它的倒数末位模式与向量 `Div` 不同；这个 1 ulp 级差异在 `P@V` 之前被整行乘上去，再经第二次 out 投影放大。对 fp32 的 hd=74/超长 W 例（分母大、行内元素多），累积后的相对偏差正好越过 `2*max|ref-gold|` 这一紧门；对 8.49e-4 的 case7（ref 自身 1.70e-4）则刚好还在门内。这也解释了为什么"指标看起来只是差一点"：门是相对 ref 的 2 倍，ref 小的例门就小。

## 解决配方

**before（`kernel/op76_attn_310p.cpp`，该优化版：分母也向量化求逆）**

```cpp
        DataCopy(ubD, l0cl, DataCopyParams(4, 2, 0, 0), epM);
        SetFlag<HardEvent::MTE3_V>(ev3V);
        WaitFlag<HardEvent::MTE3_V>(ev3V);
        // l[r] 位于 ubD[16r]。换偏移表重载前先让两批 max-Gather 读毕。
        SetFlag<HardEvent::V_MTE2>(evV2);
        WaitFlag<HardEvent::V_MTE2>(evV2);
        DataCopy(tab, gmLenTab, 2048);
        SetFlag<HardEvent::MTE2_V>(ev2V);
        WaitFlag<HardEvent::MTE2_V>(ev2V);
        Gather(rmT, ubD, tab, 0, 2048);
        Gather(rmT[2048], ubD[16 * 32], tab, 0, 2048);
        Duplicate(rmax, 1.0f, T64 * T64);
        Div(rmax, rmax, rmT, T64 * T64);
        const int32_t validRows = (Nq - rb * T64 < T64) ? (Nq - rb * T64) : T64;
```

**after（回退成逐行标量倒数 + Duplicate；行 max 的 WholeReduce+Gather 不动）**

```cpp
        DataCopy(ubD, l0cl, DataCopyParams(4, 2, 0, 0), epM);
        SetFlag<HardEvent::MTE3_S>(evRs);
        WaitFlag<HardEvent::MTE3_S>(evRs);
        float invL[T64];
        for (int32_t r = 0; r < T64; ++r) {
            invL[r] = 1.0f / ubD.GetValue(16 * r);
            Duplicate(rmax[r * T64], invL[r], T64);
        }
        const int32_t validRows = (Nq - rb * T64 < T64) ? (Nq - rb * T64) : T64;
```

## 设计决策

- 为什么"只回退倒数、保留行 max 向量化"：行 max 的 384 次微 `Max` + 64 次 `GetValue`/`Duplicate` 换成一次 `WholeReduceMax` + 两次 `Gather` 后，attention kernel 相对原逐行折半 Max 形态约 1.9 倍加速（来源平台：310p；成对对比：向量化路线 vs 原逐行 Max 路线），且精度逐点不变；行倒数只占其中一小部分收益。用"精度不变的那一半"换性能、"会漂移的那一半"保轨迹，是本方案的取舍。
- 为什么不去调门/调 ref：门是用户既定验收口径，改门等于作弊；漂移来自指令路径差异，说明"用向量指令替代标量"在 parity 门下不是免费的。
- 为什么不用 `Reciprocal` 试一试：`Reciprocal` 的近似精度比一次除法更差，方向不对（会更偏离 reference）；本 trace 未实测，属未尝试。
- 放弃的候选：把整个 softmax 换成高阶 `SoftmaxFlash` 类 API（会改变整条数值轨迹，风险大于收益）。

## 系统信息

- 平台/工具链：Ascend310P3、CANN 9.1.0、torch_npu 2.10.0.post3；`build.sh`/CMake raw-launch，kernel 文件 `kernel/op76_attn_310p.cpp`（单文件内含 QK Mmad、行 max、exp、行和、AV Mmad、写出）。
- 探针：`tests/test_op76.py --cases 4,7,36,46`（三 dtype、hd=16/64/74/477、含超长 W），分层 dump `tests/debug_intermediates.py --case 4 --axis 0/1`。
- 精度口径：主门 `max|ours-gold| <= max(2*max|ref-gold|, 1e-3)`。

## 验证信号

来源：迁移的性能优化过程，同一批 4 例风险探针前后对照（来源平台：310p；证据等级：tool_observed）。

- 向量 `Div` 求逆版：case4 `1.2624e-03` vs gate `1.0000e-03` FAIL；case36 `1.3979e-03` vs `1.2772e-03` FAIL；case46 `1.1095e-03` vs `1.0000e-03` FAIL；case7 `8.4943e-04` PASS（来源平台：310p；证据等级：tool_observed）。
- 分层 dump：`ctx max` 由基线 6.1e-05 抬到 0.001708984375，`qkv`/`q_stage` 保持 1.22e-04 不变（来源平台：310p；证据等级：tool_observed）。
- 回退标量倒数后：case4 `1.9306e-04`、case7 `1.5890e-04`、case36 `3.4094e-04`、case46 `5.1409e-05`，4/4 PASS，与基线逐点一致（来源平台：310p；证据等级：tool_observed）。
- 全量 50/50 PASS，附加 mixed-tolerance 口径 36/50 与基线一致；确定性双跑（case1/4/36/46）`bit_exact=True max_diff=0.0`（来源平台：310p；证据等级：tool_observed）。

## 性能影响

保留下来的是"行 max 向量化"这一半：attention kernel 相对原逐行折半 Max 形态约 1.9 倍（来源平台：310p；成对对比：向量化路线 vs 原逐行 Max 路线）。被放弃的这一半（分母向量求逆）没有单独量化——它与行 max 一起提交，回退时只撤了它，因此"它本身值多少时间"没有独立读数。可以确定的是：把 64 次标量 `GetValue` + 64 次 `Duplicate` 留在热循环里，会让 attention kernel 的 scalar 占比继续偏高（剖析显示小例 scalar 占比约 75%，是当时的第一优化目标）。

## 预防

- 在"参考轨迹决定门"的迁移里，凡是用向量指令替换**标量数学**的改动（求逆、逐标量累加、标量常数折叠），都要先用**边界例**（ref 误差小、形状大的例）做单变量验证，不要只跑小例。
- 把"精度中性"和"可能漂移"的改动分开提交与验证：本例正是靠这一点在整体回退与保留之间做出细粒度取舍。
- 出现 1e-3 量级、只压在门口的误差时，优先查"指令路径替换"，而不是先怀疑搬运/索引（后者是 1e-1 量级）。
- 分层 dump 要覆盖"误差首次变大的那一层"：本例 `ctx` 从 6e-5 抬到 1.7e-3 就是定位点。

## 失效边界

- 验证平台为 310P（dav-m200）；其他代际的向量除法器与标量除法是否同样存在末位差异未验证（推断可迁移）。
- 本结论绑定 "与 eager ref 逐位对齐 + 2×ref 紧门" 这一验收口径；若验收改用与 kernel 无关的绝对容差（如 1e-2），向量 `Div` 完全可用（未验证）。
- 未验证：把 `Duplicate(1.0)+Div` 改成 `Muls` 乘"预先算好的倒数表"（把求逆整体移出热循环）的写法——理论上可去掉逐行标量读，但会改变倒数来源，需重新做边界例验证。
- 未决项（优先项）：本卡未把差异追到"向量 `Div` 的哪一步舍入与标量除法不同"的机制层（只做到单变量对照与逐点复原）；复现并定位到指令级是本卡的第一接续点。

## 坏实践

- 把"看起来只有 1e-3、比 1e-1 小得多"当成可接受漂移；门是按 ref 误差 2 倍算的，ref 小的例门极紧。
- 一次优化里同时改行 max 与行倒数，出问题后无法判断该退哪一半（要靠单变量回退才切得开）。
- 发现越门后去放宽容差/换 metric——应明确拒绝这条捷径，改回等价求逆形式。

## 误诊

- 失败后先怀疑"WholeReduce/Gather 行统计错位"（agent_reported 假设）：分层 dump 显示行 max 相关路径的 `q_stage` 与基线逐位一致，且回退倒数即全绿，排除。
