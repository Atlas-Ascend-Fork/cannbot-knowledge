---
title: 变长任务改 GM 任务表驱动调度：host 排序填表，kernel 轮询领取
summary: kernel 用均匀切分加除法反解 (b,h,s) 坐标时，变长 kvSeqlen 无法一次 launch，KV 循环上界只能取最大值。改成 host 生成 GM 任务表（表项含 batch、token、kvSeqlen），kernel 按 process 步进轮询领取，任务按 kvSeqlen 降序排列，kvSeqlen 为 0 跳过，循环上界改 ceil(kvSeqlen/blockSize)。字段偏移两侧必须同源，表容量要校验。
use_when:
  - kernel 里有 blkLen = (totalQ + numBlocks - 1) / numBlocks 这类均匀切分，再用除法和取模反解 batch、head、seq 坐标
  - decode 类算子的 kvSeqlen 逐 batch 不同，KV 循环上界固定取最大 Skv
  - 改完后出现输出串台、部分 batch 丢失、尾核拖尾或变长 batch 结果错
platforms: [a2]
exec_model: []
scope: [host, kernel]
tags: [domain/tiling, domain/kernel-launch, symptom/wrong-result, symptom/perf-regression, mechanism/core-imbalance, mechanism/tiling-data-layout, technique/balance-tail, api/GetValue]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/runbooks/performance/p126_gm_tiling_table_task_schedule.md
---

# 变长任务改 GM 任务表驱动调度：host 排序填表，kernel 轮询领取

## 适用条件

- kernel 采用均匀切分（`totalQ/coreNum`）加除法/取模反解坐标的调度，任务长度随输入变化（典型是变长 kvSeqlen 的 decode attention），想合并成一次 launch 并消除尾核拖尾。
- 方法在 a2 平台的变长 kvSeqlen decode 工程上产出。调度结构本身在 host 与 kernel 代码层面，不绑定特定指令集，但来源未在其他平台记录，跨平台使用时自行确认。
- 不覆盖任务数依赖运行期数据以外的动态变化、kernel 间有先后依赖、或需要跨核同步累计结果的场景。

## 要点

**先识别要替换的两段代码。** kernel 里的均匀切分和坐标反解、host 里的 tiling 结构与入口。`GetBlockIdx`、除法取模反解（`qi/(Nq*S)` 一类）和 GM 偏移变量名是检索入口。

**host 侧生成任务表。** 每个任务一个表项，含 batch、token 下标、kvSeqlen 三个字段；按 kvSeqlen 降序排序让长任务先被领取；表项写入 GM 上的 tiling 缓冲，并把任务总数写给 kernel：

```cpp
uint32_t taskNum = 0;
for (b, s in batch × sq) { tasks[taskNum++] = {b, s, seqLens[b]}; }
sort(tasks, by kvSeqlen DESC);                    // 长任务先领
tilingBuf[HEAD + PARA_SIZE*i + {0,1,2}] = tasks[i];
tilingBuf[TILING_TASKNUM] = taskNum;
```

**kernel 侧轮询领取。** 删除均匀切分与坐标反解，改为按核步进遍历任务表；表项直读坐标，KV 循环上界按本任务的 kvSeqlen 算，空任务跳过：

```cpp
uint32_t taskNum = gTiling.GetValue(TILING_TASKNUM);
for (uint32_t process = coreIdx; process < taskNum; process += coreNum) {
    uint32_t off = tilingHeadSize + tilingParaSize * process;
    uint32_t curBatch = gTiling.GetValue(off), curTokenIdx = gTiling.GetValue(off+1);
    uint32_t kvSeqlen = gTiling.GetValue(off+2);
    if (kvSeqlen == 0) continue;
    uint32_t nLoop = (kvSeqlen + blockSize - 1) / blockSize;
    // GM 偏移由表项直算；inputLayout(BSH/BNSD) 分支保留
}
```

**配套约束。**

- host 与 kernel 的 `tilingParaSize`、字段偏移常量必须同源（共享头文件），否则输出串台。
- 表容量按 `maxBatch × maxSq` 预留，taskNum 超容量时 host 侧报错，不许静默截断。
- workspace 寻址与任务表解耦：中间缓冲一律 `coreIdx * TMP_SIZE` 按核分配。
- 工程 host 没有独立 tiling 文件时（launch 直传标量），任务表通过新增的 GM tiling 缓冲传入，由 launch wrapper 填表；用 `uint32_t` 数组，字段偏移放两侧共享的常量头文件。

**改完后的失败模式对照。**

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| batch i 的结果写到 batch j | host 与 kernel 字段偏移不一致 | 偏移常量统一到共享头文件 |
| 尾核拖尾依旧 | 任务表没有排序 | host 侧确认按 kvSeqlen 降序 |
| 部分 batch 丢失 | 表容量不足被静默截断 | host 加容量断言 |
| 变长 batch 结果错 | KV 循环上界仍用固定 Skv | 改 `ceil(kvSeqlen/blockSize)` |
| 调度正确但精度回归 | 删除反解时把输出偏移的 inputLayout 分支一并删了 | 恢复 BSH/BNSD 分支 |

## 验证与边界

- 改造后逐项自查：任务表寻址代码存在、轮询循环存在、除法取模反解已删净、空任务保护存在、变长循环界存在。反解残留（`/ (Nq`、`blkLen` 一类）用 grep 核对。
- 降序排序消除尾核拖尾、空任务跳过、按 kvSeqlen 算循环上界，是来源固化的约束组合；来源未给出单点性能数字，改造前后用同一用例集 A/B 对比。
- 表寻址只覆盖一维任务表；任务间有依赖或需要二维网格时本方法不适用。
- 变长输入本身走非连续 stride 的场景见[非连续输入的 stride 处理](../../debugging/host-and-tiling/err-561000-noncontiguous-stride.md)。

## 来源与关联

- 来源：p126_gm_tiling_table_task_schedule.md（`contrib/ascendc/runbooks/performance/`），支持 host 填表、kernel 轮询领取的完整配方、共享头文件约束与五种失败模式对照。
- 任务数少于核数时的越界与路由分界问题见[核数与任务分派不匹配](../../debugging/runtime-faults/err-507035-core-dispatch-mismatch.md)。
- 分核切分与余数均衡的通用原则见[激活全部核的切分](activate-all-cores-partitioning.md)。
