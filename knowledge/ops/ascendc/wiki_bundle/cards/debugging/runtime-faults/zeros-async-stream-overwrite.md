---
title: at::zeros 异步零初始化跨 stream 覆盖 kernel 写出：批量跑输出整行为 0
summary: kernel 直调工程里输出 tensor 用 at::zeros 预零初始化、kernel 却在另一条 stream 上启动时，两条 stream 没有同步。批量高负载下零初始化被推迟到 kernel 写出之后完成，整段输出被覆盖回 0，隔离单跑却通过。判别看 0 行分布与分配代码，处理默认换 at::empty，确需零初始化先同步两条 stream。
use_when:
  - 批量 pytest 下输出 new 区整行为 0，隔离单跑同一用例通过
  - 分桶统计显示 hist_zr=0 而 new_zr 随批量规模膨胀，流同步后写的历史区全对
  - 输出 tensor 由 host 层代码分配，compute 函数里能看到 allocate_xpu_zeros_like 调用
platforms: [950, a2, a3]
exec_model: []
scope: [host]
tags: [domain/synchronization, symptom/wrong-result, symptom/nondeterministic, mechanism/cross-iteration-race, technique/ab-compare, api/allocate_xpu_zeros_like, api/allocate_xpu_tensor_like, api/aclrtSynchronizeStream]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/at_zeros_stream_kernel.md
---

# at::zeros 异步零初始化跨 stream 覆盖 kernel 写出：批量跑输出整行为 0

## 适用条件

- kernel 直调工程（host 层负责输出 tensor 分配与 kernel 启动）里，输出由 host 预零初始化、kernel 在非 torch 默认 stream 上写入的形态。机制对所有这种双 stream 写同一 GM 的结构成立，不限于某个算子。
- Ascend 950（dav-3510）、CANN 9.1.0 实测。竞争来自 torch 默认 stream 与自建 stream 的调度模型，不依赖 950 特有硬件；a2、a3 上按机制推断适用，未复现验证。
- 不覆盖框架本身用 torch 默认 stream 启动 kernel 的形态（两条 stream 合一，竞争不存在）；也不覆盖 kernel 只写部分输出行、其余行必须为 0 的算子语义，那种情况不能简单换 at::empty。

## 要点

**判别：先看 0 行分布，再查分配代码。**

1. 失败只在批量跑出现，隔离单 case 通过。在批量入口按 region 分桶统计 0 行。来源实测输出：`zero_rows=254244 hist_zr=0 new_zr=254244`，0 行全部落在 kernel 负责写的 new 区，由第二个 kernel 在流同步之后回写的历史区全对。整段区域丢失而非个别边界行，直接排除 dispatch 遗漏：漏写一行应是确定性的边界缺失，不会随批量规模膨胀。
2. 查输出的分配代码：出现 `allocate_xpu_zeros_like`（底层是 at::zeros）即命中候选。再确认 stream：at::zeros 在 torch 默认 NPU stream 上异步零初始化；kernel launch 若走 `runtime::XpuRuntimeManager::get_ins<aclrtStream>()` 取到的 xpu_ops stream，两条 stream 之间没有显式同步，判别成立。
3. A/B 对照：把 allocate_xpu_zeros_like 临时换成 allocate_xpu_tensor_like（at::empty，不做 GM 写入）重跑批量，0 行归零即确认。

**机制。** host 调 at::zeros 后零初始化排入 torch 默认 stream（异步，一次整段 GM 写入）；host 接着把 kernel 排入 xpu_ops stream。两条 stream 独立调度：负载低时零初始化先完成，看不出问题；批量跑、序列长度大时零初始化被推迟到 kernel 写出之后完成，整段零初始化把 kernel 刚写的 new 区覆盖回 0。历史区时序晚于零初始化（在 aclrtSynchronizeStream 之后由第二个 kernel 写），调用方传入的 cache tensor 不走这条分配路径，所以都不受影响。

**处理。** kernel 会完整覆盖的输出，默认用 allocate_xpu_tensor_like（at::empty），把零初始化当安全默认加在所有输出上是坏实践。只有"某些行为 0"属于算子语义时才保留预零初始化，且必须在 kernel launch 前用 aclrtSynchronizeStream 同步当前 stream，或把零初始化放到 kernel 所在的 stream 上。代码评审把"host 分配 stream 与 kernel launch stream 是否一致或同步"作为常规检查项，优先级高于查 tiling 边界和流水 fence。

## 验证与边界

- 实测（Ascend 950、CANN 9.1.0）：批量 pytest 12 failed / 50 passed，分桶 `hist_zr=0 new_zr=254244`，缺陷在 layer 源码的 allocate_xpu_zeros_like 分配处坐实。
- 换 at::empty 的修后回归信号不完整，采用该替换后需自行跑批量回归确认闭环。
- "零初始化推迟到 kernel 写出之后完成"是按双 stream 调度模型给出的机制解释，与失败分布吻合，未做时序级证明。
- 排查弯路（均未修复）：tiling 边界与 dispatch 遗漏（逐项核对后确认覆盖完整）；TBuf 手动 fence 与 TQue 改造（四个方案无效，全 double 方案反而触发 507035 UB 崩溃）；跨迭代 WAR hazard（改 double buffer 后 0 行更多，254244 对 202447，且 replay 不复现，与同步冒险的确定性特征矛盾）。有效的定位信号组合是 new 区整段丢失、历史区全对、调用方传入的 tensor 不受影响、仅批量触发。

## 来源与关联

- 来源：at_zeros_stream_kernel.md（`ops/ascendc/runbooks/precision/`），支持判别步骤、双 stream 竞争机制、处理原则与误诊清单。
- 会全部写满的缓冲用 empty 替代 zeros 的性能视角见 [会被全部写满的 workspace 用 empty 替代 zeros](../../optimization/memory-and-cache/avoid-memset-written-workspace.md)；host 侧污染的另一类判别（单元素污染先查读回地址与缺同步）见 [单元素污染先查 host 读回](../diagnosis-methods/single-element-host-readback.md)。
