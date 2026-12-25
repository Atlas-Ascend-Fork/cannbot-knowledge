---
title: 单 AIV 并发两条 DataCopy 没有双通道收益，保持一次拷贝加双缓冲
summary: 想在单个 AIV 里背靠背发两条 DataCopy 打满 MTE2 双读通道时，950 实测并发只比串行快约 10%（K2/K3=1.106 倍），远低于双通道应有的 1.5 倍，该 CANN 与 bisheng 组合上"两条并发换 2 倍搬运吞吐"不成立。保持一次拷贝加双缓冲 TQue 让计算重叠搬运，减少搬运字节才是实际收益。
use_when:
  - 计划在同一个 AIV 里背靠背发两条 DataCopy，期望 MTE2 读带宽翻倍
  - 文档写着每 AICore 两条 128B 读通道，想确认单个 AIV 能不能用满
  - 加了并发拷贝之后耗时几乎没变，怀疑双通道假设不成立
platforms: [950]
exec_model: [simd]
scope: [kernel]
tags: [domain/data-movement, mechanism/bandwidth-bound, mechanism/double-buffer, technique/ab-compare, api/DataCopy, api/TQue]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/concepts/mte2_parallel_channels.md
---

# 单 AIV 并发两条 DataCopy 没有双通道收益，保持一次拷贝加双缓冲

## 适用条件

- 单 AIV（单 block）kernel 的 GM 到 UB 搬运调优判断。实测平台 Ascend 950（按 Ascend950PR_9589 构建），CANN 9.0.0，bisheng clang 15.0.5（2026-03-21 构建）；aclrtEvent 计时，预热 10 次、计时 30 次取中位数，三组 kernel 的标准差都小于 1%，NPU 全程空闲。
- 探针缓冲为每条 64KB，两条共 128KB，装在单个 AIV 的 UB（192KB）内；更小与更大粒度都未测。
- 不覆盖双 block（两个 AIV 分摊 AXI）的并发行为，不覆盖 Cube 与 Vector 混合核；结论对 CANN 或 bisheng 升级敏感，换版本后重测。

## 要点

**判别：同字节量的并发对串行 A/B。** 三个探针 kernel 各自把循环放大 64 次、每条拷贝 64KB：K1 一条读加一条写；K2 两条半程拷贝串行，用显式 MTE2 与 MTE3 事件互相等待，强制串行；K3 两条读背靠背发射进两个缓冲后合并同步，随后两条写背靠背。同一空闲 NPU 上测得：

| kernel | 每次启动搬运量（读+写） | 中位数 | 关系 |
| --- | --- | --- | --- |
| K1 一条拷贝 | 8MB | 58.91us | 基准 |
| K2 两条串行 | 16MB | 114.74us | K2/K1 = 1.948，串行近似线性 |
| K3 两条并发 | 16MB | 103.76us | K2/K3 = 1.106，并发只快约 10% |

并发相对串行 1.106 倍，落在共享通道区间（低于部分并行 1.2 倍、双通道 1.5 倍的判定线）。K3/K1 = 1.761：搬双倍字节只花 1.76 倍时间，两条并发传输之间约有 12% 的重叠，与请求级流水重叠（前一条的尾巴搭上后一条的头）一致，够不到通道级并行。

**机制解释，两种可能。** bisheng 把背靠背的两次发射串行化了；或者单个 AIV 只有一个有效的 MTE2 发射槽，文档里的每 AICore 两条 128B 读通道由 AIC 与配对 AIV 分摊，单 AIV 内部用不到两条。两种解释指向同一个处理。

**处理：不排并发拷贝。** 该 CANN 与 bisheng 组合上，"两条并发 DataCopy 换 2 倍 MTE2 吞吐"的模式证伪，10% 的收益抵不上多出的寄存器压力、UB 碎片和同步复杂度。保持一次拷贝加双缓冲 TQue，让计算与搬运重叠；K2/K1 = 1.948 说明搬运耗时随字节数近似线性，砍搬运量才是大头。

## 验证与边界

- 以上数字来自单次探针测量，三个 kernel 的输出位精确（bit-exact）；属单次观测，按结论改动前在目标 CANN 与 bisheng 版本上复测。
- 64KB 粒度下测得。更小粒度发射开销主导，未测；更大缓冲受 UB 容量限制，两个 256KB 缓冲超出 AIV UB 的 192KB，运行报 aivec error 263（MTE write address out of range）。因此无法区分"共享通道"与"更大传输粒度才放开双通道"两种解释。
- 每轮循环复用同一 GM 区域，HBM 行缓冲偏热；K2 与 K3 访问模式相同、比值不受影响，但绝对带宽数字偏乐观。
- 跨 AIV（双 block 抢同一 AXI）未测，多核并发下的带宽行为可能不同。
- 相关问题见[队列深度与物理缓冲份数是两回事](../../implementation/sync-and-pipeline/tque-depth-double-buffering.md)与[双缓冲、搬运与计算重叠、同步降本](pipeline-overlap-sync-cost.md)。

## 来源与关联

- 来源：mte2_parallel_channels.md（`ops/ascendc/concepts/`），单 AIV 并发两条 DataCopy 的探针实测，支持全部数字、机制解释与"一次拷贝加双缓冲"的处理建议。
