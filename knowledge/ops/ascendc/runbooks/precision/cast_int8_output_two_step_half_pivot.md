---
type: "Runbook"
title: int8 量化尾段 Cast 走固定 half 两步中转
description: "Ascend950PR 量化尾段用固定 half 中转。950DT 的 int8 数据已搬回 GM 时，用双哨兵和 half 对照判断 float 或 BF16 路径实际有没有写结果；量化整数输出在半整数附近差 1 时，逐跳读回以定位舍入方式。"
tags: [task.debugging, topic.precision, topic.compute.elementwise.type_conversion, topic.compute.quantization]
status: stable
sources: []
created_at: '2026-09-17T01:58:00Z'
updated_at: "2026-12-03T11:05:00Z"
platforms: ["950"]
---

# int8 量化尾段 Cast 走固定 half 两步中转

## 现象

动态量化算子（per-token 对称量化：`scale = max(|x|)/127`，`y = clamp(round(x/scale), -128, 127)`，x fp16/bf16 → y int8 + scale fp32）在 Ascend950PR（arch35）上完成开发：host/kernel 全部编译通过、Kernel 二进制生成、UT（Tiling+InferShape）12/12 通过、ST Mock（CPU golden 自测）4/4 通过。部署算子包后跑 ST 真机（NPU 实测对比 CPU golden，标准 y |actual-golden|≤1.0、scale MERE<2^-13 / MARE<10×2^-13），结果**所有 5 条真机用例 y(int8) 全部失败、scale(fp32) 全部通过**：

```
[Real] shape [128, 256]:
  mismatch [0]: expected=-32, actual=116, diff=148
  mismatch [1]: expected=75,  actual=0,   diff=75
  [FAIL] y(int8) 32370 mismatches (max_diff=255, threshold=1)
  [PASS] scale(fp32) MERE=0.00e+00, MARE=0.00e+00, 128 elems
[Real] shape [1024, 1024]  → y 1036244 mismatches (max_diff=255)，scale PASS
... 5/5 用例同型失败
```

当时代码状态：kernel 的量化段（Cast fp16→fp32 → Abs → ReduceMax → 标量 scale → 重 Cast → Muls×invScale → Round → Mins/Maxs clamp）全部基于 fp32，最后一步直接把 fp32 转 int8：

```cpp
    // Step 9: Cast fp32 → int8
    Cast(yLocal, xFp32, RoundMode::CAST_NONE, lastDim_);
```

`yLocal` 是 `LocalTensor<int8_t>`，`xFp32` 是 `LocalTensor<float>`。这一行**编译完全通过**，但真机输出错乱：不是全 0 也不是溢出翻转，而是有规律的错误值（大量 0、部分位置错位样值）。

改为两步 Cast（fp32→half→int8）后 fp16 用例全过，但**仅 bf16 输入 + 非 32 对齐 lastDim 的 2 个用例** y(int8) 仍大量错值（shape [2^8] 74 处失配、[11,13,67] 3115 失配，max_diff=254，整字节翻转量级），scale 全对、同形 fp16 用例通过——因为该版两步 Cast 用输入缓冲（T_IN）作中间类型，bf16 输入时中间就是 bfloat16_t。

在 Ascend950DT 的独立向量用例中，量化整数输出在半整数附近差 1，整数对照全部正确。例如输入 +62.5，最近偶数参考是 62，改用 ROUND 后最终 int8 为 63。沿第一跳 FP32 舍入、显式夹紧、half 中转和 int8 输出逐步读回，可以看出差异出现在第一跳；±127.5 则在夹紧后得到相同的 ±127。详见[半整数舍入的修复对照](#ascend950dt-半整数舍入的修复对照)。

## 适用场景

- 工程形态：AscendC kernel（Vector 侧）+ aclnn ST 真机精度验证；fp32 计算链路末端需要落 int8 输出的量化/低比特算子。
- API 路径：`Cast(dst, src, roundMode, count)`（asc-devkit docs/api/context/Cast.md 按产品线分表的支持矩阵）；`Round`、`Mins`/`Maxs` clamp 链。
- 原固定 half 配方验证于 Ascend950PR（DAV_3510/arch35）和 CANN 9.1.0。Ascend950DT/CANN 9.1.0 已用双哨兵实测合法 half 写入。待判的其他重载仍需对应的原始产物及读回。
- 适用粒度：按产品表选择 MemBase 重载。运行输出与修法各限对应的算子和版本。
- 路线优先级：recommended_fastpath。
- 明确不适用 / 未验证场景：src=half → dst=int8_t 是支持的（表内明列），本卡针对 float→int8_t 与 bfloat16_t→int8_t 两个组合；其他产品线（A2 等）的 Cast 支持表未逐一核对，迁移前查对应表。

## 根因

两个叠加的 Cast 组合缺口，均在"编译通过、运行期静默错值"形态暴露：

1. **先查 float→int8_t 的产品支持表。** Ascend 950PR/DT 的 MemBase Cast 表未列出 float→int8_t。历史 Ascend950PR、CANN 9.1.0 的动态量化算子中，直接 Cast 路径编译通过。五个用例的 y 均未通过，最大绝对差达 255，独立的 scale 全部通过，因此先查 y 与 scale 分叉后的转换。Ascend950DT 的双预填对照只发射产品表内的合法链，尚无该直接重载的运行结论。
2. **bfloat16_t→int8_t 组合输出错误值**：两步 Cast 用输入 dtype（T_IN=bfloat16_t）作中间类型时，`Cast(bfloat16_t, fp32, CAST_ROUND)` + `Cast(int8_t, bfloat16_t, CAST_NONE)` 中后一组合在上述历史 Ascend950PR 算子中输出错误值，而同一代码路径在 T_IN=half 时正确——中间类型固定换成 half 后问题消失。

## 判别方法

### 数据搬回后，用两种 dst 哨兵判断 Cast 是否写结果

在 950DT MemBase 的 `Cast(dst, src, roundMode, count)` 上先查实际产品表。950PR/DT 表列出 `half→int8_t` 的 `CAST_RINT` 等模式，未列出 `float→int8_t` 或 `bfloat16_t→int8_t`。[MemBase Cast 表](../../apis/simd_api/basic_api/memory_vector_compute/type_conversion/cast.md)

1. 固定输入、偏移、count 及搬运长度。选可由 float、BF16 和 half 精确表示的整数，例如 `[-7, -1, 0, 5]` 循环填满待测范围。将相同 dst 有效字节分别预填 `0xA5` 和 `0x5A`，同时用第三个值预填 GM 目标区。记录 Cast 前的 UB 与 GM 字节。
2. 使用原有 UB/GM 队列同步。每次只运行产品表中支持的转换路径，记录转换后的 UB 有效字节与同一范围回写后的 GM 字节。随后只换为该 SDK 明列的 half 输入及 `CAST_RINT` 做阳性对照，结果应为原整数对应字节。
3. 两次的 UB 都逐字节保留各自哨兵、GM 随 UB 改变且 half 对照写出正确，才判定受测 Cast 没有写这段 dst。UB 被改写而 GM 一致时检查窄化、舍入或未写满的 lane。UB 与 GM 不一致时，先查写回和同步。没有可控预填时，只能判断观测到的 UB 值是否被搬回。

## 解决配方

**修复一（两步 Cast，中间跟随输入缓冲——对 fp16 输入正确）**：

```cpp
    // Step 9: Cast fp32 → int8 (两步：float→half→int8, 因为 Cast 不支持 float→int8_t)
    //   9a: fp32 → half (CAST_ROUND, 值已在[-128,127]整数范围, half可精确表示)
    //   9b: half → int8_t (CAST_NONE, 值已是整数无需再舍入)
    Cast(xLocal, xFp32, RoundMode::CAST_ROUND, lastDim_);
    Cast(yLocal, xLocal, RoundMode::CAST_NONE, lastDim_);
```

**修复二（中间类型固定为 half，不再跟随 T_IN——消除 bf16 错值）**：

```cpp
    // Step 7: Cast fp32 → int8 (两步：float→half→int8, 因为 Cast 不支持 float→int8_t)
    //   统一使用 half 作为中间类型（不使用 T_IN），避免 bfloat16_t→int8_t Cast 兼容性问题
    //   7a: fp32 → half (CAST_ROUND, 值已在[-128,127]范围, half可精确表示这些已取整的整数)
    //   7b: half → int8_t (CAST_NONE, 值已是整数无需再舍入)
    LocalTensor<half> xHalf = halfBuf.Get<half>();
    Cast(xHalf, xFp32, RoundMode::CAST_ROUND, lastDim_);
    Cast(yLocal, xHalf, RoundMode::CAST_NONE, lastDim_);
```

**修复三（消除独立 halfBuf，复用 absBuf/reduceTmpBuf 控 UB；SINGLE_TOKEN 复用 absBuf——ReduceMax 之后 absBuf 已无用）**：

```cpp
    //   absBuf 在 ReduceMax 后不再需要，复用为 half 中间缓冲区
    LocalTensor<half> xHalf = this->absBuf.template Get<half>();
    Cast(xHalf, xFp32, RoundMode::CAST_ROUND, lastDim_);
    Cast(yLocal, xHalf, RoundMode::CAST_NONE, lastDim_);
```

MULTI_TOKEN 同理复用 reduceTmpBuf（循环内该行 ReduceMax 完成后 scratch 即可复用），模板类内注意依赖名需 `template Get<half>()`：

```cpp
        // reduceTmpBuf 在 ReduceMax 后不再需要，复用为 half 中间缓冲区
        LocalTensor<half> xHalf = this->reduceTmpBuf.template Get<half>();
        Cast(xHalf, xFp32[rowOffset], RoundMode::CAST_ROUND, lastDim_);
        Cast(yLocal[rowOffset], xHalf, RoundMode::CAST_NONE, lastDim_);
```

配套（op_host tiling）：MULTI_TOKEN 的 reduceTmpSize 需同时容得下归约 scratch 与 half 中间缓冲：

```cpp
    uint32_t reduceTmpSizeSingle = ComputeReduceBufSize(lastDimAlign, sizeof(float));
    uint32_t halfBufNeeded = lastDimAlign * 2;  // half 中间缓冲区大小（2 bytes per half element）
    uint32_t reduceTmpSizeMulti = std::max({ComputeReduceBufSize(lastDimAlign, sizeof(float)),
                                             halfBufNeeded, MIN_REDUCE_TMP_SIZE});
```

改后必须清干净重编：`rm -rf <算子>/build` 并清 atc kernel cache（`rm -rf $HOME/atc_data/kernel_cache*`），再 `bash build.sh --soc=ascend950 -j8`、重装 .run 包后复跑 ST。

机制链（为何两步转换在本场景无损）：

1. Round + clamp 之后 `xFp32 ∈ [-128, 127]` 且均为整数。
2. half（fp16）可在 `[-2048, 2048]` 整数范围内精确表示每个整数（fp16 尾数 10 位，`2^11` 以内整数全部可精确编码），因此 fp32→half（CAST_ROUND）对已 clamp 的整数值是**无损**的（round 到的仍是同一整数）。
3. half→int8_t 走表内支持组合（CAST_NONE，值已是整数无需再舍入，溢出按饱和处理——但值域已在 int8 内，不触发）。
4. bf16 尾数仅 8 位，即使转换语义正确也不是理想的整型中转——中间类型必须显式写 `half`。

## 设计决策

- 为什么选 fp32→half→int8 而不是 fp32→int16/int32 再截位：half 中转只需要一次额外的支持内转换，且 [-128,127] 整数在 half 上无损（见机制链）；int32/int16 中转需要再自行做 `& 0xFF` 或饱和截位，多一次元素级运算且易引入符号截断 bug，放弃。
- 固定使用 half 中转。进入这一步的 FP32 已经取整并夹紧到 [-128,127]，每个整数都能在 half 中精确表示。对原始小数取整发生在更早的步骤，须单独核对该步的模式和读回值。
- 为什么消除独立 halfBuf：SINGLE_TOKEN 的 UB 预算 = lastDimAlign×14 + reduceTmp + 32；若额外加 lastDimAlign×2 的 halfBuf，lastDim=16384 时约 260KB，超过 248KB UB 上限（该算术为预算推导，非运行时实测溢出）；复用 absBuf/reduceTmpBuf 后约 228KB，且无需新增任何缓冲。复用前提是归约与尾段 Cast 的生命周期不重叠（absBuf 只在 Abs~ReduceMax 间被读、reduceTmp 只在 ReduceMax 调用期间作 scratch）。
- 当前方案属 recommended_fastpath。

## 验证信号

- 在 Ascend950DT、CANN 9.1.0 上，以 FP32 最近偶数取整为参考，第一跳 FP32→FP32 改用 ROUND 时，半整数组 16/32、饱和边缘组 2/32 的最终 INT8 不同；恢复 RINT 后两组均为 0/32。整数对照三版均为 0/32。（来源平台：950；证据等级：tool_observed）

来源：该算子在 Ascend950PR 上的三轮 NPU 联调（修复前全错 → 两步 Cast → 固定 half 中间与缓冲复用），CANN 9.1.0。

- 修复前：5/5 真机用例 y(int8) 全失败（mismatch 最高 1036244/1048576、max_diff=255/254/228）；同批 scale(fp32) 全过（MERE=0、MARE=0）；CPU golden 自测 4/4 过（golden 逻辑本身正确）（来源平台：950；证据等级：tool_observed）。
- 查证 API 支持表：asc-devkit Cast.md Ascend 950PR/DT 产品表 src=float 无 int8_t dst、src=half 有（来源平台：950；证据等级：tool_observed）。
- 修复一后（清缓存重编译）：ST 5/5 通过，NPU 实测 y(int8) max_diff=0~1（标准 ≤1.0），scale MERE=0、MARE=0；UT 12/12（来源平台：950；证据等级：tool_observed）。
- 扩展 bf16 后：仅 2 个 bf16 用例 y(int8) 大量错值（74/3115 mismatches，max_diff=254），scale 全 PASS、同形 fp16 用例 PASS——两步 Cast 以 T_IN（bfloat16_t）作中间（来源平台：950；证据等级：tool_observed）。
- 修复二（固定 half 中间 halfBuf）：ST 31/33 → 33/33，y max_diff≤1、scale MERE=0（来源平台：950；证据等级：tool_observed）。
- 修复三（absBuf/reduceTmpBuf 复用替代独立 halfBuf）后回归：UT 21/21 + ST 33/33 NPU 通过，含 bf16 全部用例（来源平台：950；证据等级：tool_observed）。

### Ascend950DT 上双预填验明末步写入

在 Ascend950DT、CANN 9.1.0 的四参 MemBase 路径上，固定每例 32 个精确整数。FP32 入口先转 half，BF16 入口先扩为 FP32 再转 half。将 UB 有效区分别预填 `0xA5`、`0x5A`，正式 GM 目标另预填 `0x0E`。末步前后记录同一 UB 区间的快照，再独立把它搬到正式 GM。对照版只让 FP32 和 BF16 分支跳过末步 Cast，half 入口始终执行同一合法转换。恢复版以对照源重新构建并恢复这一行，原同步和两次读回均保留。（来源平台：950；证据等级：tool_observed）

```cpp
if (finalWrite || kind == HALF_INPUT) {
    AscendC::Cast(output, pivot, AscendC::RoundMode::CAST_RINT, count);
}
```

| 固定输入的循环值 | 正常、跳过末步、恢复后的错值数（每种预填） | 跳过末步时的实际读回 |
| --- | --- | --- |
| FP32 `[-7,-1,0,5]` | 0、32、0 | 32 B 全为各自的 `0xA5` 或 `0x5A`，UB 与 GM 一致。 |
| BF16 `[-128,-127,0,126,127]` | 0、32、0 | 32 B 全为各自的 `0xA5` 或 `0x5A`，UB 与 GM 一致。 |
| half `[2,-2,9,-9]` | 0、0、0 | 两种预填都被正确的 32 B 完全覆盖。 |

独立的写错对照在 UB 写满 32 个 `42`，两种预填均被覆盖，GM 仍读出 32 个 `42`。以上观察区分了末步未写、已有写入但数值错误两类故障。16 次进程退出 0，另外两次在完整读回落盘后退出 137；恢复版和正常版的对应文件逐字节相同。本实验只发射产品表内的合法链。

## 失效边界

- "fp32→half 无损"依赖值域先 clamp 到 `[-128,127]` 整数；若把未 clamp/未取整的任意 fp32 值走两步 Cast，CAST_ROUND 舍入与 half 精度（11 位有效尾数）会引入误差，结论不外推。
- 支持表按产品线分档：分别查 Ascend 950PR/DT 和 Atlas A2 产品表。RegBase 的寄存器 Cast 是独立接口，应核对其模板与 mask。
- bfloat16_t→int8_t Cast 的确切失败机制（不支持的类型组合产生错误指令 vs 数值语义差异）未定位；本卡结论是"该组合输出错误值，换固定 half 中间即正确"，不是对该 API 的完备性判定。
- 复用 absBuf/reduceTmpBuf 的前提是归约与尾段 Cast 的生命周期确实不重叠；改变计算顺序（如把 Cast 提到 ReduceMax 前）会破坏该复用。
- lastDim=16384 + 独立 halfBuf 的 UB 溢出为预算算术推导（未运行时触发）；复用方案本身经 UT/ST 实测。
- 仅 CANN 9.1.0 + ascend950 实测（其他版本未验证，推断可迁移）。

**未决项**：

- 【优先】复现 bfloat16_t→int8_t Cast 单 API 最小用例（固定输入值对照输出），确认是不支持组合还是数值错误。
- float→int8_t 未支持组合**为何能通过编译**（模板实例化成功）而在运行期输出错乱的指令级机制未追查（trace 内无反汇编证据）；复现并追到微架构层可作为后续优先项。
- 原量化用例按最大差 1 验收，单凭该用例无法分辨中点如何取整。下文的独立 950DT 对照固定 FP32→FP32 重载并逐步读回，区分了 RINT 和 ROUND。
## 坏实践

- 见"编译通过"就认定类型转换组合被支持——Cast 的支持表是产品线相关的运行时契约，模板能实例化不等于硬件转换路径存在；对低比特（int8/int4）落点必须先查表。
- 用输入 dtype 的 LocalTensor 兼作转换中间缓冲（`Cast(xLocal, xFp32, ...)`）——类型正确性依赖于"恰好 T_IN 是个合适的中间类型"这一巧合。
- 为修精度问题盲目加独立 UB 缓冲而不核 UB 预算——大 lastDim 场景会从精度问题换成 UB 超限。
- y 全错时先怀疑数据搬运/DataCopyPad 对齐——本例 scale 同链路搬运全对，可直接排除搬运问题，应从两输出的分叉点（最后的类型转换）入手。

## Ascend950DT 半整数舍入的修复对照

在 Ascend950DT、CANN 9.1.0 的四参 MemBase `Cast` 上，先约定量化参考为最近偶数取整，再将结果限制到 `[-127,127]`。若输出只在半整数附近差 1，按顺序记录第一跳 FP32、夹紧后 FP32、half 和最终 int8，找到第一次偏离参考的位置。该实验使用独立向量样例，每组 32 个 FP32 输入，正负成对。转换类型和模式见 [MemBase Cast 产品支持表](../../apis/simd_api/basic_api/memory_vector_compute/type_conversion/cast.md)。

```diff
- constexpr auto fp32Mode = AscendC::RoundMode::CAST_ROUND;
+ constexpr auto fp32Mode = AscendC::RoundMode::CAST_RINT;
```

`Cast(rounded, source, fp32Mode, count)` 的出入类型均为 FP32。两版随后均用 `Mins` 和 `Maxs` 在 FP32 显式夹紧，再用 `CAST_RINT` 依次转为 half、int8。三次构建只改变并恢复第一跳的枚举。

| 输入 | 正常 RINT 错数 | 改用 ROUND 错数 | 恢复 RINT 错数 |
| --- | ---: | ---: | ---: |
| 正负精确半整数 | 0/32 | 16/32 | 0/32 |
| 正负饱和端点附近 | 0/32 | 2/32 | 0/32 |
| 正负整数 | 0/32 | 0/32 | 0/32 |

`±62.5` 在第一跳分别得到 `±62`（RINT）与 `±63`（ROUND），差异一直保留到 int8。两种模式下 `±127.5` 的第一跳都是 `±128`，显式夹紧后读回 `±127`，half、int8 均保持此值。三组修复快照与正常版逐字节相同，九次运行退出成功。本组数值仅覆盖上述 FP32→FP32 舍入及显式对称夹紧链。未经夹紧时窄化转换的溢出行为仍需另测。

## 误诊

- bf16 错值问题最初混在 20 例失败里被当作 scale 搬运问题的同批表现（同 trace 另行修复的 507035 崩溃消除后）；通过"仅 bf16 失败、fp16 同形通过、y 错而 scale 对"的组合定位到 dtype 相关的 Cast 路径。
