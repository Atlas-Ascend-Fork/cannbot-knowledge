---
title: TilingData 结构要小：GET_TILING_DATA 的拷贝是 us 级，字段排布少补 8 字节
summary: host 算完的 TilingData 存放在 GM 上，调用 GET_TILING_DATA 时拷贝到 AI 处理器的栈空间，拷贝耗时为 us 级，小 shape 场景收益更明显。缩小办法有四个：删掉能从 GetBlockNum 取到的冗余字段，按数据范围选最小的变量类型，把小宽度字段排在一起减少 8 字节补齐，整体保持 8 字节补齐。示例结构从补 10 字节降到补 2 字节。
use_when:
  - 小 shape 算子耗时里取 tiling 数据这一段占比高，想压缩入口开销
  - TilingData 里每个字段都是 uint64_t，或者还带着 numBlocks 这类 kernel 里能自己取到的字段
  - TILING_DATA_FIELD_DEF 里 uint8_t 和 uint32_t 字段交错排列
  - 想知道 TilingData 结构为什么要 8 字节补齐
platforms: [agnostic]
exec_model: []
scope: [host, kernel]
tags: [domain/tiling-data, mechanism/tiling-data-layout, mechanism/launch-overhead, api/GET_TILING_DATA, api/TILING_DATA_FIELD_DEF, api/GetBlockNum, api/SetSimdNumBlocks, api/BEGIN_TILING_DATA_DEF]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/operator_practice/simd_operator_optimization/overhead_optimization/limit_tiling_data_size.md
---

# TilingData 结构要小：GET_TILING_DATA 的拷贝是 us 级，字段排布少补 8 字节

## 适用条件

- 算子用 TilingData 结构承载 Tiling 切分信息：host 侧在 TilingFunc 里算出 Tiling，以入参方式把 Tiling 信息从 Host 传到 Device，Tiling 信息存放在 GM 上；kernel 里调用 `GET_TILING_DATA` 把 Tiling 信息从 GM 拷贝到 AI 处理器的栈空间。
- 小 shape 场景收益更明显；耗时由稳态计算主导的大 shape 先看别处。
- 指南没有标注产品型号和 CANN 版本。示例是 SIMD 算子工程里用 `SetSimdNumBlocks` 设置核数的写法。

## 要点

**先看结构里有什么。** TilingData 结构是 Tiling 切分信息的载体。调用 `GET_TILING_DATA` 宏后，Tiling 信息从 GM 拷贝到栈空间，期间有拷贝开销；GM 访问效率较低，栈空间也有限，拷贝耗时为 us 级，所以 TilingData 结构要限制大小。

**四个缩小办法。** 删掉不必要的 TilingData 结构变量；按 Tiling 的数据范围选合适的变量类型；合理排布 TilingData 结构；整体结构满足 8 字节补齐。

**删冗余字段。** 核数已经通过 `SetSimdNumBlocks` 设置，kernel 里调用 `GetBlockNum` 就能拿到，不必再经 TilingData 传递。示例里 host 用 `NUM_BLOCKS = 8` 分核，`formerNum` 和 `tailNum` 分别是计算整块数据和尾块数据的核数，不会超过 `NUM_BLOCKS`，用 `uint8_t` 即可；`formerLength` 等变量按计算逻辑不会超出 `uint32_t` 的范围：

```cpp
// 反例：numBlocks 冗余，类型全是 uint64_t
BEGIN_TILING_DATA_DEF(TilingDataUnalign)
  TILING_DATA_FIELD_DEF(uint64_t, numBlocks);
  TILING_DATA_FIELD_DEF(uint64_t, formerNum);
  TILING_DATA_FIELD_DEF(uint64_t, tailNum);
  TILING_DATA_FIELD_DEF(uint64_t, formerLength);
  TILING_DATA_FIELD_DEF(uint64_t, tailLength);
  TILING_DATA_FIELD_DEF(uint64_t, alignNum);
END_TILING_DATA_DEF;

// 正例：无冗余字段，类型最小化
BEGIN_TILING_DATA_DEF(TilingDataUnalign)
  TILING_DATA_FIELD_DEF(uint8_t, formerNum);
  TILING_DATA_FIELD_DEF(uint8_t, tailNum);
  TILING_DATA_FIELD_DEF(uint32_t, formerLength);
  TILING_DATA_FIELD_DEF(uint32_t, tailLength);
  TILING_DATA_FIELD_DEF(uint32_t, alignNum);
END_TILING_DATA_DEF;
```

**小宽度字段排在一起。** AI 处理器访存需要 8 字节对齐。定义 TilingData 结构后，Ascend C 工程框架按 8 字节对齐的方式对字节补齐，并保证整体 TilingData 结构满足 8 字节对齐要求。`uint8_t` 字段夹在 `uint32_t` 字段之间时，每个 `uint8_t` 后面要补 3 字节，整体再补 4 字节，一共补 10 字节；把两个 `uint8_t` 字段挪到一起，只补 2 字节：

```cpp
// 反例：formerNum、tailNum 各补 3 字节，整体再补 4 字节，共补 10 字节
BEGIN_TILING_DATA_DEF(TilingDataUnalign)
  TILING_DATA_FIELD_DEF(uint8_t, formerNum);
  TILING_DATA_FIELD_DEF(uint32_t, formerLength);
  TILING_DATA_FIELD_DEF(uint8_t, tailNum);
  TILING_DATA_FIELD_DEF(uint32_t, tailLength);
  TILING_DATA_FIELD_DEF(uint32_t, alignNum);
END_TILING_DATA_DEF;

// 正例：调整排布后只补 2 字节
BEGIN_TILING_DATA_DEF(TilingDataUnalign)
  TILING_DATA_FIELD_DEF(uint8_t, formerNum);
  TILING_DATA_FIELD_DEF(uint8_t, tailNum);
  TILING_DATA_FIELD_DEF(uint32_t, formerLength);
  TILING_DATA_FIELD_DEF(uint32_t, tailLength);
  TILING_DATA_FIELD_DEF(uint32_t, alignNum);
END_TILING_DATA_DEF;
```

## 验证与边界

- 结构定义、补齐字节数和“拷贝耗时为 us 级”出自官方指南。指南没有附不同结构大小下的实测耗时，也没有标注产品型号，收益按算子成对测量。
- 改字段类型前按 host 侧的计算逻辑核对取值范围；示例只说明了 `formerNum`、`tailNum` 不超过 `NUM_BLOCKS`，`formerLength` 等不超出 `uint32_t` 范围。
- 核数能从 `GetBlockNum` 取到，前提是 host 侧已经用 `SetSimdNumBlocks` 设置；kernel 直调工程在 `<<<>>>` 里指定核数时同理。
- 改了字段或排布之后，host 侧和 kernel 都要重编，并清掉动态编译缓存，否则 kernel 按旧偏移读 tiling 数据，见[TilingData 改布局后 kernel 按旧偏移读](../../debugging/host-and-tiling/tiling-layout-stale-meta.md)。

## 来源与关联

- 来源：limit_tiling_data_size.md（`ops/ascendc/guides/operator_practice/simd_operator_optimization/overhead_optimization/`），支持拷贝开销的来源、四个办法和两组示例。
- 入口与收尾的其他固定开销见[小算子的入口与收尾开销](../../optimization/pipeline/kernel-entry-fixed-overhead.md)。
- 融合算子把高阶 API 的 tiling 结构直接内嵌进 TilingData 的做法见[融合算子的 TilingData 直接内嵌 SoftMaxTiling、TopkTiling plain struct](tilingdata-embed-api-structs.md)。
- tiling 数据在传递中被截断的报错形态见[TilingData 传到 kernel 被截断](../../debugging/host-and-tiling/err-561002-missing-setdatasize.md)。
