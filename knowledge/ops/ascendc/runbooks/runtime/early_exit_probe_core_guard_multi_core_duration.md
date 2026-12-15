---
type: "Runbook"
title: 早退探针带 core==0 守卫=只退 1 核，量到假停顿
description: 分相计时用的 if (core==0 && dbg==N) return 只让 0 号核早退，kernel 时长仍是其余核的全程；同一程序点改名（并去掉守卫）后读数降到全程的约 1/350。
tags: [task.debugging, topic.performance.analysis, topic.implementation.debugging]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/tool_interface/system_resources_and_variables/GetBlockIdx.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-04T01:50:21Z'
platforms: ["310p"]
---

# 早退探针带 core==0 守卫=只退 1 核，量到假停顿

## 现象

在一个多核 kernel 上做设备侧分相计时：在若干位置插入早退钩子

```cpp
if (core == 0 && c == 0 && dbg == N) { PipeBarrier<PIPE_ALL>(); return; }
```

用 `KDBG=N` 跑一次、读 `msprof` 的 kernel 设备时长，希望得到“执行到第 N 个阶段”的累计时长。得到的曲线非常反常：

- 入口附近的钩子读数就等于「全程」（`dbg=153` 与全 kernel 相差 <1%）；
- 越往后的钩子反而更快（`dbg=123` 仍是全程量级，而插入点更靠后的 `dbg=178` 只有全程的约 8%）——**非单调**；
- 同一个钩子在“原地改名（并顺手去掉守卫）”后，读数从「等于全程」变成「约为全程的 1/350」（`dbg=160`、`dbg=161` 均为全程的 0.3% 量级）。

这些数字无法拼出一条“时间随执行推进而增长”的曲线，导致前面几轮“停顿在 q tile / 在短 MTE2 读 / 在 eye 块”的结论全部建立在假数据上。

## 适用场景

- 工程形态：kernel 直调（多核 `blockDim > 1`），用早退钩子 + `KDBG` 做设备侧分相。
- API 路径：AscendC `GetBlockIdx()`、`PipeBarrier<PIPE_ALL>` + `return`；计时用 `msprof` 的 `Task_Duration`（整 kernel 时长）。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002/m200）+ CANN 9.1.0。
- 适用粒度：`platform_wide`（“kernel 时长 = 最慢核的时长”是通用语义）。
- 路线优先级：`recommended_fastpath`（这是分相计时的前置纪律）。
- 不适用/未验证：单核 kernel（`blockDim == 1`）不受影响；用 `GetBlockIdx()` 以外的分核手段（如 per-core 打点上报）不在本卡范围。

## 判别方法

1. **看曲线是否单调**：早退钩子的设备时长必须随插入点后移而单调不减。出现“后面的钩子更快”，几乎必然是只有部分核早退。
2. **查钩子条件里有没有 `core == 0`**：有则只退 1 核，其余核继续跑完整 kernel，量到的是**其余核的全程**，与插入点无关。
3. **对照实验**：在同一程序点放两个钩子（一个带 `core == 0`、一个不带），时长应分别 ≈ 全程 与 ≈ 到该点的累计。
4. **正例读数**（去掉守卫后，同 trace 的 `dbg=4/125/126/127/140/145/153/160/161` 链）：读数都落在全程的 0.06%~0.8%，且随插入点后移单调；直到进入 chunk 体才跳到全程量级。

## 根因

**根因句：`if (core == 0 && ...) return;` 只让 0 号核早退，kernel 的设备时长由剩余 7 个核的完整执行决定，因此该时长与钩子插入位置无关——“停顿”是测量口径造成的假象。**

推导：`msprof` 的 kernel `Task_Duration` 是**整个 kernel 任务**的墙钟（从第一个 block 开始到最后一个 block 结束），不是单核时长（按 msprof 语义、由守卫对照反推，未直接验证）。`blockDim = min(units, 8)`（本例最大 8），带 `core == 0` 守卫的钩子只让 1 个核在 N 点退出，另外 7 个核照常跑完全程 ⇒ 量到 ≈ 全程。于是：

- 所有带守卫的钩子读数都 ≈ 全程（彼此相差 <1%），看起来像“入口就有一次大停顿”；
- 不带守卫的钩子（所有核一起退）才真的缩短墙钟，读数落到全程的 0.06%~0.8%；
- “原地改名变快”是因为改名那次顺手把守卫去掉了。

## 解决配方

A. 分相钩子一律不加 `core` 守卫（verbatim，正确形态）：

```cpp
            if (dbg == 153) { PipeBarrier<PIPE_ALL>(); return; }
```

B. 已经有守卫的钩子，用脚本批量剥掉（verbatim，本 trace 的做法；脚本只覆盖了前缀 `&& c == 0` 形态，后缀 `&& i == 0` 未覆盖——这正是 C 段假数据的来源，扩脚本时须同时处理前后缀）：

```python
src = open('kernel/op29_fused_recurrent_kda.cpp').read()
n = 0
for d in [120, 121, 122, 123, 124, 125, 126, 127, 128, 129, 130]:
    old = f"if (core == 0 && dbg == {d})"
    if old in src:
        src = src.replace(old, f"if (dbg == {d})")
        n += 1
    old2 = f"if (core == 0 && c == 0 && dbg == {d})"
    if old2 in src:
        src = src.replace(old2, f"if (dbg == {d})")
        n += 1
open('kernel/op29_fused_recurrent_kda.cpp','w').write(src)
print(f"stripped {n} guards")
```

C. 剥守卫时**逐个核验替换命中数**（本 trace 曾因 `&& i == 0` 后缀未匹配而漏剥，得到“`dbg=123` 仍是全程、而它后面的 `dbg=178` 只有全程约 8%”的非单调曲线）：

```text
dbg=123/124 的守卫漏剥（`&& i == 0` 后缀未匹配）——又是假数据！
真实 i=0 体 = 全程的约 8%→8.5%（快）
```

D. 需要“单核视角”时不要用早退钩子：改用 per-core 计时写入 GM（每个核写自己的时间戳），或只在 `blockDim == 1` 的调试构建里做早退。

## 设计决策

- 为什么保留早退钩子而不改成打点：早退钩子不改数据流、零额外 UB、可批量插拔；只要所有核一起退，它就是合法的“到该点的累计墙钟”。
- 为什么用脚本批量剥守卫而不是手工改：钩子有几十处、条件前缀/后缀各不相同，手工改必漏；脚本 + 命中数打印才能一次改对。
- 路线档位：`recommended_fastpath`（测量纪律）。

## 系统信息

- toolchain：CANN 9.1.0，`SOC_VERSION=Ascend310P3`；`KDBG` 环境变量选钩子；会话内临时脚本（未随卡入库）读 `msprof` 自定义 kernel 事件的 `Task_Duration`。
- 文件：`kernel/op29_fused_recurrent_kda.cpp`（数十处 `if (... dbg == N) { PipeBarrier<PIPE_ALL>(); return; }`）。
- 核数：`blockDim = min(units, 8)`，本例最多 8。

## 完整代码

错误形态 vs 正确形态（verbatim）：

```cpp
            // 错误：只有 0 号核早退，其余核跑完全程
            if (core == 0 && c == 0 && dbg == 123 && i == 0) { PipeBarrier<PIPE_ALL>(); return; }

            // 正确：所有核在同一个程序点一起早退
            if (dbg == 123) { PipeBarrier<PIPE_ALL>(); return; }
```

## 验证信号

310P3 / CANN 9.1.0 上的实测：

- 带守卫：`dbg=153`、`dbg=123`、`dbg=131` 三个不同程序点的读数彼此相差 <1%，且都≈全程（来源平台：310p；证据等级：tool_observed）。
- 去掉守卫（同一程序点）：`dbg=153/145/146/140/160/161` 的读数落到全程的 0.06%~0.3%（相对带守卫时缩小约 350~1500 倍）（来源平台：310p；证据等级：tool_observed）。
- 去守卫后的完整 chunk 内钩子链（另一组）：`dbg=126/127/125` 为全程的 0.4%~0.8%，`dbg=178/179/180` 为全程的 8%~8.5%，单调（来源平台：310p；证据等级：tool_observed）。
- 漏剥一处守卫会造成非单调（`dbg=123` 为全程量级，而其后的 `dbg=178` 只有全程约 8%）（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只有在 `blockDim > 1` 时才会出现；单核调试构建里带守卫的早退是合法的。
- “所有核一起早退”要求钩子不依赖只在部分核上成立的条件（例如 `c == 1` 在 `Mc == 1` 的案例上不成立，会得到“没有核早退”的全程时长）。
- 未验证：`PipeBarrier<PIPE_ALL>` 在早退路径上的行为是否对所有阶段等价（本 trace 只在向量/Mmad 阶段用过）。
- 未决项：没有实现“per-core 时间戳写 GM”的单核视角工具，本 trace 靠“全核早退 + 分段插点”替代。

## 坏实践

- 用 `core == 0` 守卫做分相：最典型的“看起来能跑、结论全错”。
- 只看一两个钩子的读数就下“停顿在 X”的结论：必须先验证曲线单调性。
- 批量剥守卫后不核验命中数：漏一处就会在曲线里制造一个假台阶，把结论带偏一整轮。
- 在“早退钩子”的读数上做性能结论（例如“某个短 MTE2 读带来一次大停顿”）：早退钩子只给累计墙钟，不能定位单条指令。

## 误诊

- 误诊一：“停顿在 q tile”——守卫假数据（agent_reported，被去守卫后同点的全程 0.8% 推翻）。
- 误诊二：“4 块（128B）短 MTE2 读每 launch 有一次大停顿”——同一批守卫假数据的延伸（agent_reported）。
- 误诊三：“停顿在 eye 块 / 在首个向量指令 / 在取指”——依次被“去守卫后同点降到全程的 0.06%~0.3%”推翻（agent_reported）。
