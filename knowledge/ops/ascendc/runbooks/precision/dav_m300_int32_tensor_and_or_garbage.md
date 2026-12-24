---
type: Runbook
title: int32 张量 And/Or 在 dav_m300 返回垃圾
description: 310B/CANN 8.5.1 上 LocalTensor<int32> 的 And/Or 张量位运算输出浮点位样垃圾；改用 (x<<k)>>k
  清位与浮点 ±1.0 乘拼符号后精度全通。
tags:
- task.debugging
- topic.precision
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-12T01:50:39Z'
platforms:
- 310b
---

# int32 张量 And/Or 在 dav_m300 返回垃圾

## 现象

Interleave RoPE 的 AscendC kernel 用「uint32 字对打包两个 2 字节元素」做行内解交织，位域拼接依赖 `And` / `Or` 张量位运算。首次设备冒烟（kernel 能跑完、无挂死）结果**全错**：fp16/bf16 全部用例 `matched≈0`，例如最小直读用例 `matched=0.000000 max_abs=5.056e+01`；把 cos 换成 2.0 后输出精确等于 2× 原输出，说明 cos 通路与乘法正确，只有「由 x 恢复出来的偶/奇值」是乱的。

隔离探针 `intprobe_ops`（输入 8 个 int32 lane、输出 7 个结果平面）给出决定性证据（输入 lane0=0x3C000000 等）：

```
And(m1)  ['0x42A9A469', '0x429991E8', ...]     <- 期望 0x00000000，得到浮点量级位样
Or(m4)   ['0x42A52591', '0x42B03FCA', ...]     <- 同样垃圾
SL13     ['0x00000000', '0x08000000', ...]     <- 正确
SR3      ['0x07800000', '0x08400800', ...]     <- 正确（逻辑右移）
Adds     ['0x74000000', '0x7A004000', ...]     <- 正确
```

即 310B 上 int32 的**张量位与/位或**不可用，而 `ShiftLeft` / `ShiftRight(uint32)` / `Adds(int32 标量)` 精确。

## 适用场景

- 工程形态：AscendC MemBase kernel，位级解交织、fp16↔fp32 位域重建、符号/掩码拼装。
- API 路径：`And` / `Or`（LocalTensor 张量版）在 `dav_m300` 的实现。
- 已验证平台：310B（dav-m300 / DAV_3002）+ CANN 8.5.1；路线优先级：safety_fallback（规避路径）。
- 不适用：若后续 CANN 版本修复该实现，可直接用 And/Or（未验证）。

## 根因

`dav_m300`/CANN 8.5.1 的 int32 张量 `And`/`Or` 指令路径在设备上给出了错误的位结果（输出呈现浮点指数位样，如 0x42A9A469），而同一探针里移位与标量加结果逐位正确——因此不是数据搬运或掩码构造问题，而是这两个张量位运算在 3002 上的实现缺陷（errata 候选）。所有依赖「张量 & 掩码」「张量 | 张量」的位域逻辑都会静默出错（不报错、不崩溃）。

## 解决配方

修改前（依赖 And/Or，结果错误）：

```cpp
And(t1, uu, m1, n);                 // u & 0x7FFF
PipeBarrier<PIPE_V>();
ShiftLeft(t1, t1, 13, n);
PipeBarrier<PIPE_V>();
Adds(t1, t1, 0x38000000, n);
PipeBarrier<PIPE_V>();
And(t2, uu, m2, n);                 // 取符号位
PipeBarrier<PIPE_V>();
ShiftLeft(t2, t2, 16, n);
PipeBarrier<PIPE_V>();
Or(ei, t2, t1, n);                  // 拼回 fp32 位串
```

修改后（只用移位 + 标量加 + 浮点乘，逐位等价）：

```cpp
// 清低 k 位 == (x << k) >> k（uint32 视图的逻辑右移）
ShiftLeft(s1u, u, static_cast<uint32_t>(17), n);
ShiftRight(s1u, s1u, static_cast<uint32_t>(17), n);   // == u & 0x7FFF
ShiftLeft(s1u, s1u, static_cast<uint32_t>(13), n);
Adds(s1i, s1i, 0x38000000, n);                        // |even| 的 fp32 位
// 符号位 -> 浮点 -1.0/+1.0，再乘
ShiftRight(s2u, u, static_cast<uint32_t>(15), n);
ShiftLeft(s2u, s2u, static_cast<uint32_t>(31), n);    // sign << 31
Adds(s2i, s2i, 0x3F800000, n);                        // ±1.0f
Mul(dstLo, s1, s2, n);
```

不连续位段的「或」改为：先分别算出各不重叠位段，再用浮点域 ±1.0 乘拼符号（等价于按位或，因为位段互斥）。

## 设计决策

- 不解交织而是「按 32 位字重解释 + 位重建」，因为行内 stride-2 抽取（4 字节步长）无法用 32B 块粒度的 strided MTE 表达，也没有向量 shuffle。
- 符号拼装用 float 乘法而非整数或：`((u>>31)<<31) + 0x3F800000` 得到 ±1.0f，`Mul` 一步得到带符号值，避免引入任何张量位运算。
- 所有位运算都保留 `PipeBarrier<PIPE_V>()` 串行化同一缓冲区的多视图读写。

## 系统信息

- 平台：310B（Ascend310B1 / dav-m300 / DAV_3002）
- 软件栈：torch_npu 2.9.0 + CANN 8.5.1；远程 aarch64 服务器同机编译与运行
- 探针：`intprobe_ops`（7 结果平面：And/ShiftLeft/ShiftRight/Or/Adds/偶式/奇式），CMake `ascendc_library` 独立工程

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 探针逐平面比对：`And(m1)`/`Or(m4)` 输出为浮点位样（0x42A9A469…），`SL13`/`SR3`/`Adds` 与手算逐位一致。来源平台：310b；证据等级：tool_observed
- 改用移位清位 + 浮点符号乘后，冒烟用例 broadcast 与小直读形态 fp16/bf16 全部 `matched=1.000000`（bf16 逐位一致）。来源平台：310b；证据等级：tool_observed
- 最终全量精度：67/67 通过，fp16 最差 max_abs 0.00390625（限 0.1），bf16 max_abs 0.0。来源平台：310b；证据等级：tool_observed

## 失效边界

- 未决项：未区分是编译器生成指令错误还是硬件实现缺陷（只证明「张量 And/Or 的结果不可信」）；需在指令级追踪或换 CANN 版本复测才能定性为 errata。
- 未验证 uint16/int16 等其它位宽的张量位运算是否同样受影响；本方案不使用任何张量位运算，故不受影响。
- 位式重建对 fp16 指数为 0（零/denormal）不精确（见 fp16 零/denormal 条目），bf16 路径精确。

## 坏实践

- 首次实现把「掩码 Duplicate + And/Or」当成低成本路径，直到设备冒烟失败才做隔离探针；位运算类语义在跨代迁移时应当先探针后编码。
- 冒烟只有 matched≈0 的总体指标时容易怀疑搬运/布局；本次靠「cos 换 2.0 输出精确 ×2」的对照才把范围压到 x 值重建，值得作为同类问题的第一刀。

