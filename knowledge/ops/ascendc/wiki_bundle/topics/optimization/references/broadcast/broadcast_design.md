# AscendC Broadcast 性能优化与实现选型指导（总览）

> 广播算子的性能关键在于**按场景选对实现**（前置 OneDim 快路径 + tile 内 NDDMA / 连续 C API 搬运 两类）——选错直接慢甚至 nan，选对才快。本文即该选型的最佳实践。

> 纯 **C API** 指导，不依赖任何模板调度框架。提炼自 atvoss broadcast 的设计经验，只保留两块可直接迁移的内容：**Tiling 选型/切分逻辑** 与 **OneDim 快路径 + 两类 Kernel 广播写法**。
> 适用：DAV_3510（A5 / Ascend950，C310）。广播 = 某输入在某些轴上 shape=1 / stride=0，需铺开到输出 shape。

## 文档结构

| 文件 | 内容 |
|------|------|
| **broadcast_design.md**（本文） | 总览、实现速查、Tiling 选型与切分逻辑、决策树、约束 |
| [onedim_design.md](onedim_design.md) | 实现④ OneDim 合轴塌一维快路径（标量广播）★前置优先 |
| [nddma_design.md](nddma_design.md) | 实现① NDDMA 搬入即广播 |
| [datacopypad_design.md](datacopypad_design.md) | 实现② 连续 C API 搬运 紧凑搬入 + 复用 |
| [advanced_tiling.md](advanced_tiling.md) | 进阶：通用切分（任意 ubSplitAxis / 大 shape / 尾块非对齐 / cann-bench case） || [设计说明](broadcast_design.md) | 常量 / TilingData / `ComputeTiling` / 切分 helper / 三类广播原语（含 OneDim） |
| [设计说明](advanced_tiling.md) | 端到端样例（①② 多维选型）：Host（选型 + 切分） |
| [设计说明](broadcast_design.md) | 端到端样例（①② 多维选型）：Kernel + 算子入口 |
| [设计说明](onedim_design.md) | 端到端样例（④ OneDim 标量广播）：Host（`TryOneDim` + 极简切分） |
| [设计说明](onedim_design.md) | 端到端样例（④ OneDim 标量广播）：Kernel + 算子入口 |

## 0. 实现速查（一个前置快路径 + tile 内两类）

| # | 实现 | 广播在哪发生 | 核心 C API | 占用单元 | 典型适用 |
|---|------|------------|-----------------|---------|---------|
| ④ | [**OneDim 合轴塌一维**](onedim_design.md) ★前置 | 标量首块 FillUb / 满输入直搬 | `asc_duplicate_scalar` + `asc_storealign` + `asc_copy_gm2ub_align` | Vector(标量铺) / MTE2 | **合轴后塌一维**：每输入要么满 shape 要么纯标量（标量广播、同 shape elementwise） |
| ① | [**NDDMA 搬入即广播**](nddma_design.md) | GM→UB 搬运中 | `asc_ndim_copy_gm2ub`，广播轴 `loopSrcStride=0` | MTE2（DMA），不占 Vector | 大 dtype（FP32/INT32）等、或 B8/B16 尾轴非对齐；**切分轴本身是广播轴** |
| ② | [**连续 C API 搬运（外层广播，offset 寻址）**](datacopypad_design.md) | 不在搬运中，靠 GM offset（外层广播轴 stride=0） | `asc_copy_gm2ub_align` 每轮搬一段连续数据 | MTE2，不占 Vector | 广播轴**全在切分轴之上（外层）**、切分轴连续 |

**判断口诀（按优先级）**：**先试 ④**——合轴后能塌一维（每个输入要么满 shape、要么纯标量）就走 OneDim（标量首块 FillUb、tiling 退化 1D、固定成本最低），命中即用。

## 1. Tiling 逻辑（Host）

### 1.1 统一的切分模型

无论哪类实现，切分都是两层（与普通 elementwise 一致），对象始终是**输出 shape**：

```
多核切分：blockNum 个核，每核处理 blockFormer 个「UB 外循环单元」，尾核 blockTail
UB 切分：选 ubSplitAxis 轴，每次处理 ubFormer 行（尾块 ubTail），共 ubOuter 次外循环
```

TilingData 字段见 [设计说明](broadcast_design.md) 的 `BroadcastTilingData`，可直接照搬。关键字段：`inputStrides`（广播轴=0）、`outputDims/Strides`、`ubSplitAxis/ubFormer/ubOuter`、`blockNum/blockFormer`、`dimProductBeforeUbInner`（UB tile 总数）、`elemNum`。

> **`ubSplitAxis` 不要写死成 0**。尾轴常超 UB 容量（如 8192 fp32），必须按输出 shape 动态选切分轴、必要时切到尾轴内部。通用选轴 + 完整公式（含 `dimProductBeforeUbInner` 通用式、大 shape、尾块非对齐）见 [advanced_tiling.md](advanced_tiling.md) 与 `ComputeTiling`。下文 §1.2–1.4 给要点。

### 1.2 广播轴识别

**广播轴 = 该输入 `inputStrides[i][axis]==0` 且 `outputStrides[axis]!=0`。** 这是所有判断的基础（不是只看 dim==1）。**必须扫描所有轴**得到三个标志，不能只取第一个广播轴（否则同时有外层广播轴和 tile 内广播轴时会误判）：

```cpp
bool anyBrc = false, brcInTile = false, nonLastBrc = false, lastAxisBrc = false;
for (int j = 0; j < shapeLen; j++) {
    if (inputStrides[i][j] == 0 && outputStrides[j] != 0) {
        anyBrc = true;
        if (j >= ubSplitAxis) brcInTile = true;     // 广播轴落在 UB tile 内（含尾轴）
        if (j < shapeLen - 1)  nonLastBrc = true;   // 存在非尾轴广播
        else                   lastAxisBrc = true;  // 尾轴本身是广播轴
    }
}
```

### 1.4 切分大小与选轴（`ComputeTiling`）

```cpp
elemNum = AlignDown( ubSize / (aliveBufferNum * maxDtypeBytes * DB_LOOP), alignEle );
// 从尾轴向外累乘选切分轴：能整轴塞进 elemNum 就继续向外；放不下则切该轴；
// 连尾轴一行都放不下 → 切尾轴本身（ubFormer = elemNum）
// ubFormer/ubOuter/ubTail 沿 ubSplitAxis 算；ubTail 可非对齐（连续 C API 搬运 兜底）
dimProductBeforeUbInner = (∏ outputDims[0 .. ubSplitAxis-1]) × ubOuter   // UB tile 总数，通用公式
```

完整实现 `ComputeTiling` 见 [设计说明](broadcast_design.md)，推导与 cann-bench case 对照见 [advanced_tiling.md](advanced_tiling.md)。


## 2. 各实现

各实现的适用、Kernel 写法、注意见分册：[④ OneDim（前置）](onedim_design.md)、[① NDDMA](nddma_design.md)、[② 连续 C API 搬运](datacopypad_design.md)。原语统一在 [设计说明](broadcast_design.md)：① ② 为 `BroadcastNddma` / `CopyInContiguous`（通用切分 `ComputeTiling`，helper `GetAxesIndices`/`UpdateAxesIndices`/`GetGmOffset`）；④ 为 `TryOneDim` / `ComputeOneDimTiling` / `OneDimCalcCore` / `OneDimLoadInput`。

端到端串接见样例 [Host](advanced_tiling.md) + [Kernel](broadcast_design.md)。

## 4. 自检清单

- [ ] ④ OneDim 前置：`TryOneDim` 命中（每输入满 shape 或纯标量）即走快路径，标量使用单块独占 UB 区域 首块 `FillUb`、不进双缓冲队列；`ComputeOneDimTiling` 只给 `dimLen/tileNum/blockNum`，切分由 kernel `OneDimCalcCore` 运行期推
- [ ] 广播轴判定基于 `inputStrides[i][axis]==0 && outputStrides[axis]!=0`，不是只看 dim==1
- [ ] `brcMode` 逐输入计算并写入 TilingData/tilingKey，kernel 分支与之一一对应
- [ ] ① NDDMA：广播轴 `loopSrcStride=0`、非广播轴填真实 stride；维数 ≤ 5（否则套循环）
- [ ] ② 连续 C API 搬运：广播靠 `GetGmOffset`（外层广播轴 stride=0），每轮连续搬即可；复用为可选优化且判据用 offset 比较（非切分轴 stride，后者是死路径）
- [ ] 切分：用 `ComputeTiling` 动态选 ubSplitAxis，`dimProductBeforeUbInner=∏outputDims[0..split-1]×ubOuter`；尾轴超 UB 时切到尾轴；尾块非对齐由 连续 C API 搬运 兜底
- [ ] DoubleBuffer：`elemNum` 已按 `aliveBufferNum * dtypeBytes * 2` 反推
- [ ] 精度：与 naive 全展开实现对比，FP32 < 1e-5、FP16 < 1e-3

## 5. 约束与适用范围

- 平台：DAV_3510（C310）。NDDMA 多维 DMA 由该架构 C API 提供。
- 维度上限：建议 `BROADCAST_MAX_DIMS = 8`；单次 NDDMA `NDDMA_DIM = 5`；rank 超过 5 时需外层循环，本示例不覆盖该实现。
- `BLOCK_LENGTH = 32`（字节），对齐元素数 = `32 / sizeof(dtype)`。
- 只覆盖**连续布局**广播；转置/非连续布局需搬运前做 layout 处理，不在本文范围。
- **距离/归约类算子（cdist/pdist 等）在归约维 shape=1 时退化为纯广播**（`Σ` 单元素 → `|d|`，任意 p 范数在标量上恒等），按本文选型处理；其 golden 若参考实现（如 `torch.cdist`）CPU 分支不支持 half，须把 fp16/bf16 升 fp32 计算再 cast 回、不改阈值。
- ④ OneDim 是**整算子级**的前置分流（合轴塌一维则全算子走它）；①② 是塌不成一维时**逐输入混用**（不同输入走不同 brcMode），均由 tiling 决定。
- 对标 atvoss 连续布局调度模式：① ↔ NDDMA without/with-loop（schMode 1/2）、④ ↔ ONE_DIM_ADVANCE/ONE_DIM（202/201）；非连续布局族（transpose 等）不在本文范围。
- 代码为**范式级**：`AlignDown/CeilDiv/GET_TILING_DATA/DTYPE_X` 等按工程宏/惯例占位，落地需接 op proto / REGISTER / tiling 注册 / 对齐校验等工程件。
