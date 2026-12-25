# broadcast 模板总览


> 描述本范式 kernel 模板划分、 TilingKey 划分、TilingData 划分及三者之间的联系

## 1 范式术语

### 1.1 术语表

| 术语 | 含义 |
|------|------|
| **effective_shape** | 去 1 补 1 后的归一化 shape，所有输入/输出的统一坐标系 |
| **maximumBroShape** | broadcast 上界 shape，作为 UB/多核切分的坐标系 |
| **PadAndSqueeze** | 输入预处理：补 1 拉 rank、去 1 消废维、标量归一 |
| **split ubSplitIdx** | UB 单切分轴，将 effective_shape 分为 UB 内轴和 UB 外轴 |
| **perBufElems** | 单个 UB buffer 可容纳的元素数 = UB / P |
| **P (物理存活节点)** | UB buffer 层面的峰值同时驻留数，决定 预留 UB 区域 槽位数 |
| **L (逻辑存活节点)** | 计算图 tensor 层面的峰值同时驻留数 |
| **RANK** | effective_shape 的维度数，TilingKey 的唯一参数 |
| **NDDMA** | `asc_set_ndim_loop0_stride` 至 loop4 配合 `asc_ndim_copy_gm2ub`，源 stride=0 表达广播 |
| **预留 UB 区域** | 单缓冲 UB 管理模型，禁止 显式缓冲槽位 |
| **RegBase** | 寄存器级编程，中间结果在 VF 寄存器链传递，不落 UB |

## 2 kernel 模板分类

按广播计算的输入输出关系选择 Standard 模板，编译期 rank 分档只影响坐标数组和循环展开。

### 2.1 kernel 模板分类

> Broadcast 范式只有一个场景模板（standard），内部按 RANK 分两档编译期实例化。

| 序号 | 模板 | 使用场景 | 准入条件 |
| ---- | ---- | ------- | ------ |
| 1 | Standard | 输入输出 shape 不一致需广播对齐的 element-wise 算子 | 计算公式不含 Reduce，多输入间存在 broadcast |

## 3 TilingKey

### 3.1 TilingKey 定义


> Broadcast 范式的 TilingKey 只与 RANK 有关，与数据类型无关。
> dtype 由 CANN 框架 `DTYPE_IN0` 注入，Kernel 侧编译期 `is_same_v<T, float>` 判定路径，不在 TilingKey 中编码。

**范式开发者约束**：
- 严禁使用 `TILING_KEY_IS` 定义 TilingKey，必须使用 `ASCENDC_TPL_ARGS_DECL` 模板编程方式
- 严禁 TilingKey 包含 dtype
- 必须有完整的注释，明确 TilingKey 各字段的含义
- 产出完整的 `ASCENDC_TPL_SEL` 结构
- 其他

TilingKey 只有一个参数 `RANK`，两个穷举值：

```cpp
#include "ascendc/host_api/tiling/template_argument.h"

#define BROADCAST_RANK_4 4
#define BROADCAST_RANK_8 8

ASCENDC_TPL_ARGS_DECL(Broadcast,
    ASCENDC_TPL_UINT_DECL(RANK, 8, ASCENDC_TPL_UI_LIST,
        BROADCAST_RANK_4, BROADCAST_RANK_8)
);

ASCENDC_TPL_SEL(
    ASCENDC_TPL_ARGS_SEL(ASCENDC_TPL_UINT_SEL(RANK, ASCENDC_TPL_UI_LIST, BROADCAST_RANK_4)),
    ASCENDC_TPL_ARGS_SEL(ASCENDC_TPL_UINT_SEL(RANK, ASCENDC_TPL_UI_LIST, BROADCAST_RANK_8))
);
```

RANK ≤ 4 走 RANK_4，RANK ≥ 5 走 RANK_8。建议 Rank=4 是常态，Rank=8 是保底。

### 3.2 TilingKey与kernel模板对应关系

| TilingKey | 模板 | 说明 |
|---|---|---|
| RANK_4 (4) | Standard | effective_shape 维度 ≤ 4 |
| RANK_8 (8) | Standard | effective_shape 维度 5-8 |

**约束**:
- 一个模板包含两个 TilingKey（RANK_4 / RANK_8）
- dtype 不进 TilingKey（统一通过 `DTYPE_IN0` 编译宏实例化）

## 4 TilingData

### 4.1 TilingData 定义


**产出**：
- 完整 TilingData struct 定义（含注释）
- 字段分类：公共字段 vs 扩充字段
- 如果需要有多个 tilingdata，全部列出，并注明每个 tilingdata 使用场景

Broadcast 范式按 RANK 模板化 TilingData，RANK=4 和 RANK=8 各一个 struct。至少记录 maximumBroShape、各输入输出的归一化 shape/stride、UB 切分字段和多核分配字段；具体字段及写入顺序见 [TilingData 设置](broadcast-template-standard/broadcast-standard-tiling.md#54-tilingdata-设置)。


RANK=4 和 RANK=8 的 struct 结构相同，仅 `RANK` 模板参数不同，导致 `maxBroShape` / `inputShapes` / `outputShapes` 等数组维度不同。

### 4.2 TilingData与kernel模板对应关系

| TilingData | 模板 | 使用场景 |
|---|---|---|
| BroadcastTilingData\<4\> | Standard | effective_shape 维度 ≤ 4 |
| BroadcastTilingData\<8\> | Standard | effective_shape 维度 5-8 |

**约束**:
- 不同TilingData一定是不同模板
- 不同模板不一定是不同TilingData

## 5 总结

| 模板名 | 准入条件 | TilingKey 字段值 | TilingData 名 |
|---|---|---|---|
| Standard | 计算公式不含 Reduce，多输入间存在 broadcast | RANK_4 (4) / RANK_8 (8) | BroadcastTilingData\<4\> / BroadcastTilingData\<8\> |

**实现参考**：

| 层级 | 路径 | 内容 |
|------|------|------|
| Kernel | [Kernel 调度与搬运](broadcast-template-standard/broadcast-standard-kernel-template.md) | 完整 Process/Init/CopyInBrc/CopyOut |
| Tiling | [UB 与多核切分](broadcast-template-standard/broadcast-standard-tiling.md) | PadAndSqueeze/FindSplitAxis/MultiCoreSplit |
| TilingData | [TilingData 定义](#41-tilingdata-定义) | 字段分类与 rank 维度 |
| TilingKey | [TilingKey 定义](#31-tilingkey-定义) | rank 分档与实例化 |
| 设计文档 | [数据流与缓冲规划](broadcast-template-standard/broadcast-standard-dag-buffers.md) | DAG trace、buffer 划分与产出校验 |

**代码模板**（占位符替换是代码生成的基础）：

TilingKey 模板（`op_struct.h.templ`，占位符：`{OP}` = 算子名 CamelCase，`{OP_UPPER}` = UPPER_SNAKE）：

```cpp
#ifndef {OP_UPPER}_STRUCT_H_
#define {OP_UPPER}_STRUCT_H_
#include "ascendc/host_api/tiling/template_argument.h"
#define {OP_UPPER}_RANK_4 4
#define {OP_UPPER}_RANK_8 8
ASCENDC_TPL_ARGS_DECL({OP},
    ASCENDC_TPL_UINT_DECL(RANK, 8, ASCENDC_TPL_UI_LIST,
        {OP_UPPER}_RANK_4, {OP_UPPER}_RANK_8)
);
ASCENDC_TPL_SEL(
    ASCENDC_TPL_ARGS_SEL(ASCENDC_TPL_UINT_SEL(RANK, ASCENDC_TPL_UI_LIST, {OP_UPPER}_RANK_4)),
    ASCENDC_TPL_ARGS_SEL(ASCENDC_TPL_UINT_SEL(RANK, ASCENDC_TPL_UI_LIST, {OP_UPPER}_RANK_8))
);
#endif
```

TilingData 模板（`tiling_data.h.templ`，占位符：`{OP}` / `{MAX_INPUTS}` / `{MAX_OUTPUTS}` / `{PHYS_NODES}`）：

```cpp
constexpr int64_t MAX_INPUT_SLOTS  = {MAX_INPUTS};
constexpr int64_t MAX_OUTPUT_SLOTS = {MAX_OUTPUTS};
constexpr int64_t PHYS_NODES      = {PHYS_NODES};
struct SplitResult { int64_t ubSplitIdx, ubFactor, ubOuter, ubTail; };
struct MultiCoreResult { int64_t usedCoreNum, totalTiles, mainTiles, mainCoreNum; };
template<int64_t RANK>
struct {OP}TilingData {
    SplitResult split; MultiCoreResult multicore;
    int64_t rank, perBufBytes, maxBroShape[RANK];
    int64_t numInputs, numOutputs;
    int64_t inputShapes[MAX_INPUT_SLOTS][RANK], inputStrides[MAX_INPUT_SLOTS][RANK];
    int64_t outputShapes[MAX_OUTPUT_SLOTS][RANK], outputStrides[MAX_OUTPUT_SLOTS][RANK];
};
```

Kernel 入口模板（原 `apt.cpp.templ`，已内联；入口文件命名为 `{OP_SNAKE}.cpp`，须与 def 注册的 `opFile.value` 一致。占位符：`{OP_SNAKE}` / `{OP}` / `{OP_UPPER}` / `{PRIMARY_INPUT_NAME}` / `{INPUT_GMADDRS}` / `{OUTPUT_GMADDRS}` / `{INPUT_ARRAY}` / `{OUTPUT_ARRAY}`。`RANK_4/RANK_8`、`MAX_INPUT_SLOTS/MAX_OUTPUT_SLOTS` 均为命名常量，定义在 struct.h / tiling_struct.h 中，禁止裸数字）：

```cpp
using TilingData4 = {OP}TilingData<{OP_UPPER}_RANK_4>;
using TilingData8 = {OP}TilingData<{OP_UPPER}_RANK_8>;
template<int RANK>
__global__ __aicore__ void {OP_SNAKE}(
    GM_ADDR {INPUT_GMADDRS}, GM_ADDR {OUTPUT_GMADDRS},
    GM_ADDR workspace, GM_ADDR tiling)
{
    GM_ADDR ins[MAX_INPUT_SLOTS] = {INPUT_ARRAY};
    GM_ADDR outs[MAX_OUTPUT_SLOTS] = {OUTPUT_ARRAY};
    REGISTER_NONE_TILING;
    KERNEL_TASK_TYPE_DEFAULT(KERNEL_TYPE_AIV_ONLY);
    if constexpr (RANK == {OP_UPPER}_RANK_4) {
        GET_TILING_DATA_WITH_STRUCT(TilingData4, td, tiling);
        {OP}Kernel<DTYPE_{PRIMARY_INPUT_NAME}, {OP_UPPER}_RANK_4> kernel;
        kernel.Init(ins, outs, &td); kernel.Process();
    } else {
        GET_TILING_DATA_WITH_STRUCT(TilingData8, td, tiling);
        {OP}Kernel<DTYPE_{PRIMARY_INPUT_NAME}, {OP_UPPER}_RANK_8> kernel;
        kernel.Init(ins, outs, &td); kernel.Process();
    }
}
```

Kernel 类职责与状态：

| 成员/方法 | 必需内容 |
|-----------|----------|
| Init | 绑定带地址空间的 GM/UB 指针，保存 TilingData，预计算 shape/stride 与 NDDMA 外层范围 |
| Process | 解码本核 flat tile 区间，按有效 UB 段执行搬入、计算、写回及槽位复用 |
| CopyInBrc | 计算源偏移与 loop size/stride，按最多 5 维配置 NDDMA |
| Compute | 按算子公式调用已定义 VF，处理 dtype 转换与尾块 |
| CopyOutOne | 计算输出有效元素数，换算成字节后选择输出搬运原型 |
| 状态 | 输入/输出指针、每槽容量、RANK、split/multicore 字段及每槽事件生命周期 |

坐标/偏移辅助函数见 [Kernel 辅助函数](broadcast-template-standard/broadcast-standard-kernel-helpers.md)。类的完整实现依赖实际算子公式与输入输出数，按 [Kernel 调度](broadcast-template-standard/broadcast-standard-kernel-template.md) 逐项展开。


## 6 能力边界

> 当前 Broadcast 范式的能力范围与不支持场景

### 6.1 不支持 UB 内 broadcast

本范式的 broadcast 发生在 **GM → UB 搬运阶段**，由 NDDMA 的 asc_ndim_copy_gm2ub 配合各维源 stride=0 完成。**不支持在 UB 内对已驻留的 buffer 做 broadcast**。
