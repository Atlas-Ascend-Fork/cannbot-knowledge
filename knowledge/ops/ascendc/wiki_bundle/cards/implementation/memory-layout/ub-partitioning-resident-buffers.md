---
title: UB 分区按占用比例选收缩动作，多轮迭代的中间量做成常驻缓冲
summary: 多个 tensor 分 UB 时，单份 buffer 按 32B 上取整算字节数，总占用控制在容量八成以内。超过八成或编译报 UB overflow 时按次序收缩：合并生命周期不重叠的缓冲、缩 tileSize、降 BUFFER_NUM、大中间结果搬 GM。迭代次数不少于 3 的循环把转置或中间结果做成常驻 TBuf，迭代期零 DMA。
use_when:
  - InitBuffer 的总字节数加起来接近 UB 容量，或编译直接报 UB overflow
  - 迭代循环里每轮都对同一块矩阵做 GM 搬运或重复转置
  - buffer 尺寸没做 32B 对齐，或合并复用的两段偏移区间有交叠
  - 已经开了 BUFFER_NUM=2，UB 仍然放不下，考虑往哪儿收缩
platforms: [agnostic]
exec_model: [simd]
scope: [kernel, host]
tags: [domain/memory-layout, mechanism/ub-capacity, mechanism/buffer-reuse, mechanism/bank-conflict, technique/keep-resident, technique/reuse-buffer, api/InitBuffer, api/DataCopy, api/TBuf]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p44_transpose_buffer_resident.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p8_ub_memory_mgmt.md
---

# UB 分区按占用比例选收缩动作，多轮迭代的中间量做成常驻缓冲

## 适用条件

- 用 TPipe::InitBuffer 划分 UB 的 SIMD kernel：多个 tensor 抢 UB 空间、编译报 UB overflow，或要决定哪些中间量留在片上时看这张卡。
- 对齐公式、占用分档和常驻配方属于写法约定，与平台无关；两份来源是策略卡，平台字段标注 a2，未附可核对的实测数字。UB 总容量随平台不同，算占用前先取本平台的容量值。
- 不覆盖 L1 的切分配方，不覆盖队列深度与双缓冲是否真的生效，也不覆盖 host 侧 UB 预算的反解过程，这些各有单独的卡。

## 要点

**先算占用，再按比例选动作。** 单份 buffer 字节数按 32B 上取整：`((tileSize × sizeof(dtype)) + 31) & ~31`，等价写法 `AlignCeil(size, 32)`。总占用等于各 buffer 字节数乘 BUFFER_NUM 之和，控制在 UB 总量的八成以内，余下两成留给栈与编译器临时变量。按占用比例分三档处理：

| 占用 | 动作 |
| --- | --- |
| 一半以下 | 只保证 32B 对齐，消除 bank conflict |
| 一半到八成 | 缩 tileSize，或把生命周期不重叠的 buffer 合并成一块分时复用 |
| 超过八成，或编译已报 UB overflow | 必须改分区方案：减半 tileSize、降 BUFFER_NUM、大中间结果搬 GM workspace、分时复用 |

tileSize 缩到 128B 以下时 DataCopy 粒度太小，继续缩没有意义，改走分时复用。已经开了双缓冲（BUFFER_NUM=2）时占用翻倍，优先用分时复用替代独立 buffer，仍溢出再考虑放弃双缓冲。

**分区数字放 host tiling。** tileSize、BUFFER_NUM 从 tiling 传入，kernel 里不硬编码裸数字；`InitBuffer(q, 1, 8192)` 这类写法是反模式。

**多轮迭代的中间量做成常驻缓冲。** 判别信号：一个迭代循环里同一块数据被反复读写，每轮都伴随 GM 搬运或重复转置。处理：用 `TBuf<TPosition::VECCALC>` 声明常驻缓冲，循环前一次转入（含转置），循环体内原地读写，循环结束后一次转置并搬出：

```cpp
TBuf<TPosition::VECCALC> gradTransposeBuf_;
void Process() {
    TransposeXIn();                    // 转置并放入常驻缓冲，仅一次
    for (int j = numIters_ - 1; j > 0; --j) {
        colNormGrad();                 // 原地读写，迭代期零 DMA
        rowNormGrad();
    }
    TransposeXOut();
    CopyOut(offset);                   // 仅结尾一次 GM 搬运
}
```

代价跟着收益来：这块缓冲整个生命周期占着 UB，按转置后布局计字节数（样例为 `tAlign_×n_×n_×4`），n 变大时它自己成为 tiling 瓶颈；转置进出各有开销，迭代次数不少于 3 收益才明显。

**合并复用时区间不得相交。** 两块 buffer 合并复用时，各子区间的 `[offset, offset+size)` 必须互不重叠；交叠的后果是运行期数据错乱，编译不报错。

## 验证与边界

- 三档动作、对齐公式、常驻配方来自策略卡（evolution_strategies 系列），平台字段标注 a2，未附单次实测记录；属写法约定级结论，各平台应成立，上板前按平台核对 UB 容量与对齐要求。
- 占用阈值（一半、八成）与 128B 下限是来源给的经验值，没有独立实测依据；换 dtype 或增减驻留份数后阈值要重算。
- 瓶颈不在 UB 占用时这些收缩动作没有收益：UB 利用率已经低时先做瓶颈判定，再动分区。
- 常驻缓冲的划算门槛（迭代次数不少于 3）是来源给的判断，转置开销随 shape 变化，采用前用成对实测确认。

## 来源与关联

- 来源：p8_ub_memory_mgmt.md（`contrib/ascendc/optimizations/evolution_strategies/cards/`），支持占用分档、32B 对齐公式与溢出收缩次序；p44_transpose_buffer_resident.md（同目录），支持常驻 TBuf 配方、字节数代价与迭代次数门槛。
- host 侧怎么反解 tile 尺寸并留余量见 [host 侧 UB 预算怎么求](host-ub-budget-derivation.md)。
- InitBuffer 池化、TQueBind 与高阶 API 临时空间共享见 [UB 复用：池化、TQueBind 与临时空间共享](ub-tquebind-shared-scratch.md)。
- L1 的常驻加轮转切分见 [L1 七缓冲常驻切分](l1-seven-buffer-resident-partition.md)。
- 数据超过 UB 容量时的分趟流式处理见 [数据超过 UB 容量：经 GM 分趟流式](exceed-ub-gm-streaming.md)。
