---
title: 向量 API 基址与切片须 32B 对齐：errcode 340 与整向量读越界
summary: 向量算术与转换 API 的源、目的张量起始地址都要 32B 对齐，operator[] 的非零偏移切片最常踩中，报 507035 且 plog 给 errcode 340；mask 与 calCount 不放宽约束。整向量读还会越界读到行块之外，错误异步浮到下一个算子。
use_when:
  - plog 命中 errcode:(340) The instruction access UB address is not aligned，单测报 507035
  - 消除 GetValue 的向量化改写里用 operator[] 加下标 1 取相邻元素，Sub 的 calCount 已按有效个数传入
  - n=64 单块通过、n>=128 从第二块崩，或只有窄 dtype 逐元素大 N 的用例崩
  - 507035 落在下一个算子上，且部分输入偶发通过
platforms: [950]
exec_model: [simd]
scope: [kernel]
tags: [domain/compute-vector, symptom/device-error, symptom/oob, mechanism/dma-alignment, mechanism/async-fault-surfacing, technique/align-tile, api/Sub, api/Cast, api/Select, tool/plog, error/340, error/507035]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/arch35_select_32b_507035.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/vector_sub_ub_32b_340.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/vector_api_unaligned_overread.md
---

# 向量 API 基址与切片须 32B 对齐：errcode 340 与整向量读越界

## 适用条件

- 用 SIMD 基础 API 写的 kernel 里，向量算术或转换调用（Sub、Subs、Add、Mul、Muls、Cast、Select 等）的源或目的张量来自 UB 子视图、非整行尾块、可变下标地址或按偏移切块时适用。编译总能通过，问题只在运行时爆发。
- 在 950 上经三个独立算子上实测：Ascend950PR（arch35）CANN 9.0.0-beta.2、dav-3510 CANN 9.2.0、arch35 CANN 9.1.0。a2/a3 未上板，推断可迁移（向量 32B 对齐是 Ascend 系列共性约束），具体错误码可能不同。
- 不覆盖 GM 侧 DataCopy 搬运的对齐与尾块问题，也不覆盖 Cube 管线的对齐约束。

## 要点

**先取 plog 的 errcode。** 507035 只是 AICore 异常的外层错误码，plog 里的 errcode 340 给出精确方向：

```
errcode:(340) errorStr: The instruction access UB address is not aligned. subErrType: 0x4.
```

grep 方式（另一次实验的报文措辞为 `The address for VEC to access UB is not aligned`，同一错误）：

```bash
grep -iE "errcode|errorStr|507035" ~/ascend/log/debug/plog/plog-*.log
```

**算对齐，别靠猜。** TBuf、TQue 分配的基址天然 32B 对齐，问题几乎都出在 `operator[]` 的非零偏移切片：对每个切片算 `offset × sizeof(T) mod 32`，非零就是不满足。按 dtype 换算成元素数更好记：fp32 与 int32 每 8 个元素、fp16 与 bf16 每 16 个、int64 每 4 个才落在 32B 边界上。

**夹逼确认。** 把可疑调用临时注释（比如只留 Subs 去掉 Sub，或反向）重跑，错误消失即锁定该调用的非对齐源或目的。

**按场景改写。**

| 场景 | 修法 |
| --- | --- |
| 相邻元素差分（`Sub(dst, rpLocal[1], rpLocal[0], n)`） | 两次 DataCopyPad 从 GM 分别搬进两个对齐 buffer 再 Sub |
| 行内半区偏移（rotate_half 类 `Muls(x[i*D+H], ...)`） | planar 分解：半区代数消解或拆到两个连续平面缓冲，向量 API 全部从 TBuf 基址出发 |
| 树归约折半（`Max(data, data, data[half], n)`） | 尾轮 half=1 必然非对齐，整段改标量 GetValue 循环，每行归约只消费一次时代价可忽略 |
| 逐元素 Cast 到可变下标目的 | FP32 累积缓冲满批再 Cast，批大小 `32/sizeof(T)`（FP16 为 16），src 与 dst 都落在缓冲位置 0 |
| 分块 Select 的掩码偏移 | 对齐与 cmpmask 宽度互斥，无分块粒度可用，改纯算术掩码构造 |

**Select 分块是特例，此路不通。** `Select(VSEL_CMPMASK_SPR)` 经 set_cmpmask 从 UB 加载比较掩码，要求掩码源地址 32B 对齐。64 个 fp32 元素的 packed bitmask 只有 8 字节，而 32B 对齐要求掩码块为 256 个元素，又超出 cmpmask 64 到 128 元素的单次宽度。两个约束不可同时满足，n=64 单块通过、n>=128 从第二块 `bMask[8]`（byte 8）起崩。出路是完全绕开 Select，例如用算术构造 `ratio = (mask_f + exp) / (1 + exp)`。

**mask 与 calCount 不放宽对齐。** Level 2 接口的 calCount 只控制有效元素个数（用 mask 屏蔽），底层向量指令仍要求起始地址 32B 对齐。Level 0（mask/repeatParams）形式同样不豁免，约束针对访问地址本身；把行 pad 到 32B 只解决行起点，解决不了行内半区起点。

**整向量读会越界，报错还会漂移。** LoadAlign 之类按完整向量长度（256B）读取的形式，从行块尾部读会越过有效元素甚至越过缓冲，偶发 507035；由于是异步上报，错误常浮到下一个算子上，且部分输入因邻接内存恰好可读而偶发通过。尾块要么用明确支持的掩码加载只读 32B 行块，要么保证 slot 尾部 guard 足够，禁止从短行直接整向量读。

## 验证与边界

- errcode 340 主实例：Ascend950、CANN 9.0.0-beta.2。`Sub(nnzLocal, rpLocal[1], rpLocal[0], count)` 触发 507035，同函数的 `Subs(startLocal, rpLocal, ...)` 不触发（源 offset=0）；改两次 DataCopyPad 后 55/55 通过。
- 行内半区：dav-3510、CANN 9.2.0。通过与崩溃按 `H × sizeof(T)` 是否 32B 倍数精确分界，D=128 fp16（H=64，128B）通过，D=4/2/6 全崩；planar 分解后同套件不再出现 340，修完后续 MTE3 对齐问题后 12/12 通过。
- 树归约：arch35、CANN 9.1.0。plog 566 处同码同 PC 多核同报；int32 用例全崩、float 用例不崩（float 走 ReduceMax Level 2，不经 Max 树）；标量归约替换后全量 101/101。
- 逐元素 Cast：仅"FP16/BF16 + none 模式 + 大 N"组合崩（如 (1024,2048) FP16 none），同 shape 的 FP32、mean、sum 全过；小 N 不崩是概率性暴露，写位置可能恰好全落在对齐下标内。改批量 Cast 后 105/105 通过。
- set_cmpmask 要求 32B 对齐是经验推断，未从内在实现层确认；若某架构的 set_cmpmask 只要求更小对齐，分块 64 元素可能可行，需独立验证。
- fp16、int16 等窄 dtype 偏移 1 个元素只有 2 字节，同样触发；对齐要求本身与 dtype 无关，换算门槛按 `32/sizeof(T)` 变。

## 来源与关联

- 来源：vector_sub_ub_32b_340.md（`ops/ascendc/runbooks/compilation/`），支持 errcode 340 的判别、算对齐方法与三个扩展实例。
- 来源：arch35_select_32b_507035.md（`ops/ascendc/runbooks/compilation/`），支持 Select 分块与 cmpmask 对齐互斥的结论。
- 来源：vector_api_unaligned_overread.md（`ops/ascendc/optimizations/ascendc_performance_strategy/vec_950/`），支持整向量读越界与异步浮出。
- 507035 的整体排查流程见 [507035 向量核异常排查](err-507035-plog-triage.md)。
- Gather 按 256B 读 offset 张量的同类越界见 [Gather offset 缓冲 256B 越界](err-507035-gather-256b-overread.md)。
- GM 侧搬运的 32B 对齐陷阱见 [DataCopy 对齐陷阱](../../implementation/data-movement/datacopy-32b-alignment-traps.md)。
- 950 上 DMA 最小粒度造成的静默失败见 [950 DMA 32B 最小粒度](../../implementation/data-movement/dma-32b-minimum-granularity.md)。
