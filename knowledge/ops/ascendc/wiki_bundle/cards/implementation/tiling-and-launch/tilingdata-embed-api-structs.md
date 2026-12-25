---
title: 融合算子的 TilingData 直接内嵌 SoftMaxTiling、TopkTiling plain struct
summary: 高阶 API 融合算子的 tiling 参数不必用宏逐字段登记。自定义 TilingData 用标准 C++ struct，直接内嵌 AscendC::tiling::SoftMaxTiling、TopkTiling 这类 POD；host 侧用 SoftMaxTilingFunc、TopKTilingFunc 填充后整体赋值，kernel 用 GET_TILING_DATA_WITH_STRUCT 一次读出，两侧按同一内存布局解释。
use_when:
  - 同一 kernel 里要同时跑 SoftMax 与 TopK 两类高阶 API
  - 用 BEGIN_TILING_DATA_DEF 逐字段登记高阶 API 的 tiling 字段，字段多还怕与内部结构失配
  - 想知道 kernel 侧能不能自己重算高阶 API 的 tiling，省掉传递
  - CANN 升级后 SoftMaxTiling 或 TopkTiling 字段变化，担心 TilingData 失配
platforms: [950]
exec_model: []
scope: [host, kernel]
tags: [domain/tiling-data, mechanism/tiling-data-layout, api/GET_TILING_DATA_WITH_STRUCT, api/REGISTER_TILING_DEFAULT, api/SoftMaxTilingFunc, api/TopKTilingFunc, api/GetTilingData, api/SoftMaxTiling, api/TopkTiling]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/tilingdata_embed_highlevel_api_struct.md
---

# 融合算子的 TilingData 直接内嵌 SoftMaxTiling、TopkTiling plain struct

## 适用条件

- 融合多个高阶 API 的自定义算子，host 与 kernel 在同一工程内编译、共享同一份头文件。SoftMax、TopK 以及其他在 asc/include/tiling 下提供 tiling 头的 API 都适用；纯基础 API 手写 kernel 没有可内嵌的 tiling 结构，用不上这张卡。
- 实测环境为 Ascend 950（Ascend950PR）加 CANN 9.1.0，验证深度是编译与打包：完整构建通过，3 个 kernel 二进制覆盖 6 个 tiling key（3 dtype 乘 2 hasFinished）。上板运行与精度不在该轮验证范围。
- 两个前置坑要先处理：host 侧引用高阶 API tiling 头需要补 adv_api include 路径；host tiling 文件（namespace optiling）里用 AscendC 类型需要 using namespace AscendC。

## 要点

**能不能内嵌，看结构是不是 POD。** `AscendC::tiling::SoftMaxTiling` 与 `AscendC::tiling::TopkTiling` 是无宏、无虚成员的 plain struct，直接作为自定义 TilingData 的成员时，host 与 kernel 按同一内存布局解释，二进制兼容由 struct 定义本身保证。对照做法是把 API 字段逐个抄进 `BEGIN_TILING_DATA_DEF`：字段多、易漏，API 内部字段一变就失配。

**三段配方**，定义、host 填充、kernel 消费各一段：

定义（op_kernel/arch35/&lt;op&gt;_tiling_data.h，host 与 kernel 共享同一份）：

```cpp
#include "kernel_tiling/kernel_tiling.h"

struct MoeGatingTopKSoftmaxTilingData {
    int64_t M = 0;            // 非尾轴长度乘积（2D 是 N，3D 是 B*N）
    int64_t E = 0;            // 尾轴长度（专家数）
    int64_t k = 0;            // topK 数量
    int64_t blockFactor = 0;  // 每核处理的行数
    int64_t batchRows = 0;    // 单次 UB 处理的行数
    int64_t EAlign = 0;       // E 向上对齐 32B 的元素数
    AscendC::tiling::SoftMaxTiling softmaxTilingData;
    AscendC::tiling::TopkTiling topkTilingData;
    uint32_t softmaxTmpSize = 0;
    uint32_t topkTmpSize = 0;
};
```

host 填充（TilingFunc 内，先用高阶 API 自己的 TilingFunc 生成 plain struct，再整体赋值）：

```cpp
AscendC::tiling::SoftMaxTiling softmaxTiling;
SoftMaxTilingFunc(srcShape, computeDtypeSize, softmaxMinTmp, softmaxTiling);

GetTopKMaxMinTmpSize(ascendcPlatform, EAlign, batchRows, false, false,
                     TopKMode::TOPK_NORMAL, true, computeDtypeSize,
                     topkMaxTmp, topkMinTmp);
AscendC::tiling::TopkTiling topkTiling;
TopKTilingFunc(ascendcPlatform, EAlign, batchRows, k, computeDtypeSize,
               false, TopKMode::TOPK_NORMAL, true, topkTiling);

auto* tiling = context->GetTilingData<MoeGatingTopKSoftmaxTilingData>();
memset_s(tiling, sizeof(MoeGatingTopKSoftmaxTilingData), 0,
         sizeof(MoeGatingTopKSoftmaxTilingData));
tiling->softmaxTilingData = softmaxTiling;   // 整体赋值，不拆字段
tiling->topkTilingData = topkTiling;
tiling->softmaxTmpSize = softmaxMaxTmp;
tiling->topkTmpSize = topkMaxTmp;
```

kernel 消费（入口处一次读出，类内直接用嵌套成员）：

```cpp
REGISTER_TILING_DEFAULT(MoeGatingTopKSoftmaxTilingData);
GET_TILING_DATA_WITH_STRUCT(MoeGatingTopKSoftmaxTilingData, tilingData, tiling);
// op.Init(..., &tilingData); 之后用 tilingData->softmaxTilingData 等成员
```

**不要在 kernel 里重算。** 高阶 API 的 TilingFunc 需要 platform 上下文（ascendcPlatform），kernel 侧拿不到，此路不通。入口签名不含属性，topK 的 k 这类属性也经 tiling 字段传递。

**tmp 空间可以共享。** 两套 API 的 tmpSize 分别存进 tiling，kernel 里取较大值 `pipe.InitBuffer(sharedTmpBuf_, sharedTmpSize)`，取值为 0 时兜底填 1。

## 验证与边界

- 编译级实测（Ascend 950PR，CANN 9.1.0，x86_64 交叉编译）：完整编译打包通过，生成 3 个 kernel 二进制覆盖 6 个 tiling key（3 dtype 乘 2 hasFinished）。上板运行、SoftMax 与 TopK 的数值、finished 语义均未验证，上板失败时先回溯这里列的前提。
- 二进制兼容的前提是 host 与 kernel 包含同一版本的 kernel_tiling/kernel_tiling.h 和同一份 tiling_data.h；CANN 升级改了 SoftMaxTiling 或 TopkTiling 字段时，两侧要一起重编。host 与 kernel 同仓同版本时天然满足。
- kernel 侧拿不到 platform 上下文、无法重算 tiling 的结论来自这一工程形态，其他接入方式未验证。

## 来源与关联

- 来源：tilingdata_embed_highlevel_api_struct.md（ops/ascendc/runbooks/compilation/），支持内嵌 plain struct 的完整配方、放弃的备选与验证深度。
- host 与 kernel 共享 TilingData 头的 include 路径坑见 [host 编译找不到 op_kernel 下的 TilingData 头：三个 host 编译目标都要补 include 路径](../../debugging/compile-errors/host-tiling-struct-include-path.md)。
- TilingData 定义与注册宏自身的编译错误见 [TilingData 定义与注册的编译错误判别表：从报错文本到修复](../../debugging/compile-errors/tiling-data-macro-compile.md)。
- TilingData 传到 kernel 被截断的另一种失配见 [TilingData 传到 kernel 被截断：host 缺 SetDataSize 或 default 档过小](../../debugging/host-and-tiling/err-561002-missing-setdatasize.md)。
