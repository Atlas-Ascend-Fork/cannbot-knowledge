---
title: 310P 没有 DataCopyPad：按四分支换写法，ragged 尾巴在核内补齐
summary: 310P（dav-m200）不支持 DataCopyPad，搬运只能按 32B 对齐组织。把每个调用点归入四分支：对齐走普通 DataCopy，GM 到 UB 的非对齐读用兼容封装，UB 到 GM 的非对齐写用尾安全写回，ragged 尾巴在核内标量暂存或用末尾锚定的重叠 32B 拷贝补齐。
use_when:
  - 编译 310P 分支报 ASCENDC_REPORT_NOT_SUPPORT，行号指向 DataCopyPad
  - 上游 vendor kernel 里有 AlignUp 拷贝长度，搬到 310P 后 ragged numel 越界
  - 逻辑搬运长度不是 32B 整数倍，输出结尾几行要写回 GM
  - 移植后个别 ragged 用例结果错或 GM 越界，对齐路径正常
platforms: [310p]
exec_model: [simd]
scope: [kernel]
tags: [domain/data-movement, domain/migration, symptom/compile-error, symptom/oob, mechanism/platform-capability, mechanism/dma-alignment, technique/align-tile, api/DataCopyPad, api/DataCopyExtParams, api/DataCopy, api/GetValue, api/SetValue]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/ol_692_dav_m200_310p_datacopypad_replacement_decision_t.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/p_p201_in_kernel_ragged_tail_on_datacopypad_less_socs.md
---

# 310P 没有 DataCopyPad：按四分支换写法，ragged 尾巴在核内补齐

## 适用条件

- 把带 DataCopyPad 或 DataCopyExtParams 的 kernel 从 950、A2、A3 移植到 310P（dav-m200，Ascend310P3）时使用。310P 上这两个接口在 GM 到 UB、UB 到 GM 两个方向都不支持，也没有 SIMT 回退。
- 核内 ragged 尾巴配方在 310P 与 CANN 9.0.0 上经 10 个算子实测（celu、add、is_finite、pows、lin_space、histogram_v2、scatter、group_norm_silu、swi_glu、reduce_sum）。GM 到 UB 的兼容封装来自上游迁移样例，本项目未上板复测，见验证与边界。
- 950 有 DataCopyPad，直接用 pad API，不需要这套替代。310B、910 的支持情况各平台不同，使用前先探测。不覆盖 GM 到 GM 直拷（各平台都没有这个重载）。

## 要点

**先确认是缺接口。** 编译 310P 分支时对每个 DataCopyPad 调用点过下面的四分支：

| 调用点形态 | 310P 写法 |
| --- | --- |
| 能证明 32B 对齐，也不需要 pad 值 | 普通 DataCopy，count 是元素个数（blockLen 除以 sizeof(T)） |
| GM 到 UB，逻辑长度非 32B 对齐 | 兼容封装搬运，之后检查后续计算是否读 pad 区 |
| UB 到 GM，逻辑输出非 32B 对齐 | 尾安全写回：对齐主体加末 32B 窗口 |
| DataCopyPad 只出现在非 310P 的 #else 分支 | 保留原样，不算漏移植 |

**GM 到 UB 的兼容封装。** 上游迁移样例（moe_finalize_routing 的 DataCopyPadCustom）的语义：逻辑元素数 = blockLen / sizeof(T)；UB 行宽 = AlignUp(elem, 32B/sizeof(T))；GM 指针按逻辑元素数推进，UB 指针按对齐行宽推进。封装不把 pad 值写进 UB 尾部，后续计算要读 pad 区时先显式清零或填充，配 MTE2_S、V_S、S_MTE3 一串栅栏。带 DataCopyExtParams 的调用点用对应的 Ext 封装，不要塞进普通 DataCopyParams。

**UB 到 GM 的尾安全写回。** 对齐时普通 DataCopy。非对齐且 blockCount==1：先写 32B 对齐下取整的主体；把尾巴元素在 UB 内部拷到窗口起点并补满一个 32B 块（配 MTE2_S、V_S、S_MTE3 栅栏），再从窗口起点 dstGm[elem-elemPerBlock] 发一个整块的 DataCopy。元素不足 32B/sizeof(T) 时用标量 GetValue、SetValue 循环，栅栏同样要配。blockCount>1 时逐行走尾安全写法加 PipeBarrier<PIPE_MTE3>，或者证明每行 GM 行尾有合法填充空间；按对齐 stride 直接写会覆盖相邻逻辑输出。

**ragged 尾巴的核内配方。** 总元素数不是 256B 量子整数倍时，主体用构造上对齐的普通 DataCopy（无 pad 缓冲，无分支），尾巴放在 0 号核：标量 GM 读进 UB 暂存，FetchEventID(HardEvent::S_V) 配 SetFlag、WaitFlag 完成 S 到 V 交接，64 lane 补齐计算（pad lane 用饱和 cast、夹值的超越函数算出安全值，结果不落回 GM），最后标量 GetValue 写回。host 侧不做补齐加拷贝：多一次 GM 拷贝，且与裸 launch 的 ACLRT_LAUNCH_KERNEL 不保序。

**别继承上游的 AlignUp 拷贝长度。** 上游 vendor kernel（例如 add_310p.h）默认总量 32B 对齐，拷贝长度做 AlignUp，对 ragged numel 是 GM 越界读写。逐处审计上游拷贝长度后再移植。

**尾巴的三个失效边界。** 标量写尾巴只在起点落在 256B 量子边界（按字节余 64 为 0）时安全，否则按下面三种情形出问题：

| 场景 | 表现 | 出路 |
| --- | --- | --- |
| 标量 GM 写与另一核的 MTE3 窗口共享同一 32B GM 块（元素不相交也算） | 间歇性撕裂 | 末尾锚定的重叠 32B 拷贝 |
| 同核：标量写的 64B 行里有 MTE3 写过的字节 | 2 字节的 SetValue 把前面 32B 块清掉，两种发射顺序都发生 | 同上 |
| 多核并发发标量 GM 写，即使各核独占 32B 块 | 写被丢弃 | 整个 kernel 只允许一个核发标量写，或全部改对齐 DataCopy |

**终极替代：末尾锚定的重叠 32B 拷贝。** 目的区取 [base+cnt-ALIGN, base+cnt)，长度恰好一个对齐块。它永不越过有效范围，重写的头部 lane 与已有字节完全相同，幂等。多核时 host 收紧 nblk，保证没有哪个核的末片小于 ALIGN。ragged 尾巴要写回时优先用它。

**小数据别发 DMA。** 1 元素的 min/max 标量用 GlobalTensor 的 GetValue 读，发固定 32 元素的 DataCopy 会对 4 字节张量多读 128B。

## 验证与边界

- 核内配方在 310P、CANN 9.0.0 上逐算子实测：celu 5/5（MERE=0）、add 39/39（其中 15 个 ragged 用例全过）、is_finite 42/42、pows 34/34、histogram_v2 164/164、scatter 47/47、group_norm_silu 68/68、swi_glu 41/41，均按位一致且确定性通过。
- 撕裂与清块是实测反例：lin_space 的确定性计数 39/41 暴露跨核 32B 块撕裂，scatter 暴露 64B 行清块；两者换成重叠拷贝后按位一致，lin_space 通过 30 倍压力复跑。
- 32B 块撕裂与 64B 行清块没有官方文档，边界从行为实验归纳，换 CANN 版本先复验。
- GM 到 UB 的兼容封装来自上游迁移样例（moe_finalize_routing 的 310p 移植），本项目设备上未复测，合并到自己的算子前逐个上板验证。
- 起点非对齐的 UB 到 GM DataCopy 在 m200 runtime 单跑观测可用，SDK 未保证，多核并发下丢过数据，不要依赖。
- 标量读方向可靠（reduce_sum 观测），标量写方向不可靠，出错算子的输出全部改走 MTE3。

## 来源与关联

- 来源：ol_692_dav_m200_310p_datacopypad_replacement_decision_t.md（`ops/ascendc/runbooks/performance/`），支持四分支决策树、GM 到 UB 兼容封装与 UB 到 GM 尾安全写回。p_p201_in_kernel_ragged_tail_on_datacopypad_less_socs.md（同目录），支持核内 ragged 尾巴配方、三个失效边界与末尾锚定的重叠 32B 拷贝。
- 普通 DataCopy 的对齐陷阱与直传写法见 [DataCopy 与 DataCopyPad 的对齐陷阱](datacopy-32b-alignment-traps.md)。
- 标量读 GM 之前的栅栏规则见 [标量读 GM 的同步规则](../sync-and-pipeline/scalar-read-dma-sync.md)。
- DataCopyPad 在 32B 粒度上的读越界见 [DataCopyPad CopyIn 小输入时 32B DMA 越界](../../debugging/runtime-faults/err-507035-datacopypad-overrun.md)。
