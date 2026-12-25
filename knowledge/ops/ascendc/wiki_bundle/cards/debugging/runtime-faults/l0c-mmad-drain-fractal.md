---
title: 手写 Cube 读 L0C：先排空 Mmad 再读，读出按 16x16 分形解码
summary: Mmad 之后立刻用 fixpipe 批量读 L0C 只会得到部分快照，缺尾部列且随 M 队列积压加重，bulk 前要加 PipeBarrier<PIPE_ALL>。读出内容按 16x16 分形块排列，直接按行主序 reshape 产生 0.2 级的确定性假误差，按块解码后与模拟逐位一致。
use_when:
  - L0C 读出的精确列区间随 M 队列积压缩短，列方向尾部是 NaN 或垃圾
  - HardEvent::M_MTE3 编译报 no member named 'M_MTE3'，换 M_S 后误差逐位不变
  - 同一份探针数据按块解码误差 3.11e-05、直 reshape 误差 0.201265
  - GM 输出区与读出块直 reshape 逐位一致，但与 golden 整体对不上
platforms: [310p]
exec_model: [cube]
scope: [kernel]
tags: [domain/compute-cube, domain/data-movement, symptom/wrong-result, mechanism/pipe-dependency, mechanism/uninitialized-memory, technique/probe, api/Mmad, api/DataCopy, api/PipeBarrier, api/HardEvent]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/fixpipe_reads_l0c_before_mmad_drain_partial.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/fixpipe_l0c_output_is_fractal_permuted.md
---

# 手写 Cube 读 L0C：先排空 Mmad 再读，读出按 16x16 分形解码

## 适用条件

- 手写 Cube 数据流的 kernel：`Mmad` 写 L0C，随后用 fixpipe 或 `DataCopy(L0C 视图, UB, ...)` 读出到 UB 再处理。高阶 Matmul API 自己负责读出与重排，不适用本卡。
- 两个问题都在 Ascend 310P3（dav_m200）、CANN 9.1.0 上实测，来自同一个 64x64 f32 读出面的 attention 类反向算子迁移。其他代际的 Mmad 完成度语义与 fixpipe 读出布局未验证。

## 要点

**先分清是完成度问题还是布局问题。** 两类症状都会表现为"读出的数据与 golden 对不上"，判据不同：

| 观测 | 结论 |
| --- | --- |
| 精确列区间随 M 队列积压缩短，坏区固定在列方向尾部 | Mmad 未排空，读到部分快照 |
| 误差 0.1 到 1 级、确定复现，行/列都非空非 NaN | 分形布局被当行主序解释 |
| 坏块固定出现在第二次读出、与源偏移无关 | UB 暂存的 WAR 覆写，另一类故障 |

**Mmad 未排空只得部分快照。** Mmad 的分形写入由 M 队列完成，L0C 到 UB 的 bulk 读出由 fixpipe/MTE3 侧发起，两者之间没有可用的定点事件对：`HardEvent::M_MTE3` 在本工具链枚举里不存在，写出来直接编译失败；`HardEvent::M_S` 能编译但实测是 no-op（插入后误差逐位不变）；裸 `set_flag(PIPE_M, PIPE_MTE3, id)` 只在内建 intrinsic 层存在，C++ API 侧没有封装。判别用按列统计的探针（dump 每块 Mmad 结果与 golden 逐列对拍，记录 firstbad 列号）：实测 M 队列空时精确列 0 到 47（列 48 到 63 是从未被写的 NaN），上一次 Mmad 仍在队列时精确列只剩 0 到 31。队列越忙，读出剩下的列越少。

修法是 bulk 前加全局排空：

```cpp
Mmad(l0c, l0a, l0b, ...);
PipeBarrier<PIPE_ALL>();      // 同时排空 M 与 MTE3，bulk 才拿到完整分形
DataCopy(tX, src, DataCopyParams(4, 8, 0, 0), epM);
```

把"Mmad 到 L0C bulk 读出"封装成单一函数、屏障写死在函数里，禁止调用点各自省略。同一纪律用在操作数装载上：`loadA`/`loadB` 里 `DataCopy` 到 L1 之后、`LoadData` 之前也加 `PipeBarrier<PIPE_ALL>()`，否则新一次 Mmad 的 B 操作数会覆盖仍被上一次 Mmad 读取的 L0 槽。

**读出按 16x16 分形排列。** fixpipe 搬到 UB 的内容按 16x16 分形块排列：大块序上列块优先、行块次之，块内才是行主序。直接 reshape 成行主序等于做了一个块级转置换，数值本身量级正常，于是表现为确定性的大误差而不是崩溃。64x64 f32 的实测解码式（mi 行块号、nj 列块号，均 0 到 3）：

```python
off = nj * 1024 + mi * 256
out[mi*16:(mi+1)*16, nj*16:(nj+1)*16] = t[off:off+256].reshape(16, 16)

# 等价的一行写法
out = t.view(4, 4, 16, 16).permute(1, 2, 0, 3).reshape(64, 64)
```

布局判别三步：先算量级，误差 0.1 到 1 级而参考噪声只有 1e-4 级即内容错位；再做两路解码差分，同一块数据一路按行主序、一路按块解码分别比对，按块解码落到噪声内即定案；最后验存储链，GM 输出区与读出块按行主序逐位一致说明搬运无辜。实测数字：按块解码误差 3.11e-05，直 reshape 误差 0.201265，相差四个数量级。最终路线优先让 MTE3 直接按目标行主序写出（2D 散射直存），从根上免掉重排；UB 到 UB 的散射重排在实测中反复出现部分块丢失，不可靠。

**两个问题会叠加，探针先解码再比对。** 完成度与布局是独立缺陷，先修屏障再验布局。探针一律按块解码后再与 golden 比对，否则所有后续实验都被同一个假误差污染；读 L0C 的 dump 若与其他缓冲共用 GM 区，会读到别的 unit 的数据，先确认 dump 源是本次 Mmad 的目标槽。

## 验证与边界

- 完成度：310P、CANN 9.1.0。bulk 前加 `PipeBarrier<PIPE_ALL>()` 后同一探针输出精确 64 列、maxdiff 1e-05；终版 kernel 50 例精度全 PASS。`M_S` 事件对无效果是该平台实测（同一算子误差逐位不变），换工具链或代际需重验。
- 布局：解码式只在 64x64 f32 tile 上逐位验证过；其他 tile 尺寸需要重新推导 nj、mi 跨距，本卡给出的跨距是 64 宽的实测值，非通用公式。
- 全屏障的代价是流水气泡：Mmad 密集的小 tile 循环性能可能受影响，本算子靠改用更省时的掩码路径拉回整体性能，屏障本身未做微基准拆分。
- 探针纪律：一块缓冲只给一个探针用。曾因多路探针共用 GM 偏移互相覆盖，得出"分数链行主序、输出链分形"的错误结论，后经同一解码式同时验证两条链推翻，两条都是分形。
- 高阶 Matmul API 的读出布局由 API 负责；`BLOCK_MODE_MATRIX` 之外的布局模式未系统核对。

## 来源与关联

- 来源：fixpipe_reads_l0c_before_mmad_drain_partial.md（`ops/ascendc/runbooks/runtime/`），支持部分快照的判别、事件对不可用的实测与全屏障修法。
- 来源：fixpipe_l0c_output_is_fractal_permuted.md（`ops/ascendc/runbooks/runtime/`），支持 16x16 分形解码式、判别三步与探针纪律。
- 手写 Mmad 的其他静默错误（LoadData3D、realM 覆写）见 [手写 Mmad 静默错误](manual-mmad-silent-corrupt.md)。
- A2 上 L0C 的出口限制见 [A2 L0C 输出路径](../../migration/platform-capabilities/a2-l0c-output-paths.md)。
- fixpipe 随路转换的量化边界见 [Fixpipe 随路转换与量化](../../optimization/compute-efficiency/fixpipe-inline-quant-cast.md)。
