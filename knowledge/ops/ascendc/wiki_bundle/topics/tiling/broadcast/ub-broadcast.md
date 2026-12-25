# Broadcast - UB Broadcast 静态接口（DAV_2201）

> **适用场景**：DAV_2201 的 UB 广播分块规划。数学广播保留，旧高阶 Broadcast 调用不作为 C API；DAV_3510 见 [VF 广播](dynamic-ub-broadcast.md)。

## 一、分支特征

| 特征 | 说明 |
|---|---|
| 架构 | DAV_2201；DAV_3510 的 VF 路线另见动态广播页 |
| shape | 合轴后仍有广播轴，由算子计算源/目的坐标 |
| 接口边界 | 没有与高阶静态 Broadcast 一调用等价的 C API |
| 缓冲 | 输入、输出、索引和临时区由算子显式预留 |

## 二、广播方式决策

先选择能在 GM→UB 读入阶段重复源行的搬运方案；否则在 UB 内按源索引构造输出。不能仅因尺寸小就假定高阶 Broadcast 的 dtype/对齐限制适用于 C 原语。

## 三、搬运指令广播优化

连续搬入的 dummy padding 不具有重复值语义，不能把它当成广播。重复读取源行需按目标平台高维搬运原型逐项证明 stride、长度与目标容量。

### 3.1 axis=-1 广播：显式标量扩展

尾轴标量扩展必须显式写入正确重复值，不从 dummy 字节推导数学结果。可按行搬入有效标量，再按目标宽度构造 UB 内容。

### 3.2 axis=-2 广播：显式行复制

源行只搬入一次后，在 UB 内按正确索引复制；也可按 GM→UB 高维原型配置重复读源行。参数单位、起点对齐和循环上限逐项核实。

### 涉及 API

按方向选择 `asc_copy_gm2ub_align` / `asc_copy_ub2gm_align`，有效长度用字节。实际可用原型、对齐及 supported_dtypes 见 Kernel API 查询（`skill:asc-harness-query-find-kernel-apis`） 返回的接口声明和限制。

### 优势

可减少重复 GM 读取；必须把复制/索引开销和 UB 存活容量纳入成本，收益通过实测决定。

## 四、显式广播实现

删除无直接等价 C API 的静态 Broadcast 调用；下文保留 UB 分块、多核切分、坐标映射和 buffer 规划算法。

### 约束

每个基础搬运/计算原型分别核对 dtype 和对齐，不保留原高阶接口的 dtype 或 rank 承诺。

### tmpBuffer 大小

按实际实现统计索引、重复行、输出与中间区；没有等价 C 临时区自动查询函数，不虚构查询结果。

## 五、Tiling 参数计算


### 5.1 UB 容量计算

```cpp
// bufferNum = 所有存活节点数
// maxDtypeBits = 最大 dtype 位宽
maxElemNum = (ubSize - extraSize) * 8 / (bufferNum * maxDtypeBits);
maxElemNum = floor_align(maxElemNum, 256 * 8 / minDtypeBits);  // 256B repeat 对齐
```

### 5.2 UB 切分

```cpp
// 从最内轴向外累乘输出 dims，找到放不下的轴
uint64_t curProduct = 1;
for (i = shapeLen - 1; i >= 0; i--) {
    curProduct *= outputDims[i];
    if (curProduct > maxElemNum) {
        ubSplitAxis = i;
        curProduct /= outputDims[i];
        break;
    }
}
ubFormer = maxElemNum / curProduct;
ubOuter = ceil(outputDims[ubSplitAxis] / ubFormer);
ubTail = outputDims[ubSplitAxis] - (ubOuter - 1) * ubFormer;
```

### 5.3 多核切分

```cpp
fusedProduct = ubOuter;
for (i = 0; i < ubSplitAxis; i++) {
    fusedProduct *= outputDims[i];
}
blockFormer = ceil(fusedProduct / coreNum);
blockNum = ceil(fusedProduct / blockFormer);
blockTail = fusedProduct - (blockNum - 1) * blockFormer;
```

---

## 六、Kernel 实现要点


### 6.1 数据流

```
对每个 tile (由 ubSplitAxis 切分)：

  普通输入（无广播）:
    GM → 按方向选择补齐搬运 C API → UB [tileSize]

  广播输入（stride=0 的轴）:
    GM → 按方向选择补齐搬运 C API → UB [srcShape, 未广播]
      ↓
    显式广播索引与搬运(dst, src, dstShape, srcShape) → UB [dstShape, 已广播]

  计算:
    Add/Mul/asc_sub(output, input0, input1, eleNum)

  搬出:
    UB → 按方向选择补齐搬运 C API → GM
```

### 6.2 多维索引计算

Kernel 需要维护多维索引 `axesIndices[8]`，用于计算每个 tile 的 GM 偏移：

```cpp
// 初始化：将 blockFormer * blockIdx 展开为多维索引
void BroadcastGetAxesIndices(int64_t axesIndices[], int64_t flatIdx,
    const int64_t outputDims[], int64_t ubSplitAxis, int64_t dimProduct)
{
    for (int64_t i = 0; i < ubSplitAxis; i++) {
        dimProduct /= outputDims[i];
        axesIndices[i] = flatIdx / dimProduct;
        flatIdx %= dimProduct;
    }
    axesIndices[ubSplitAxis] = flatIdx;  // ubSplitAxis 内的索引
}

// 每次 ubLoop 后进位
void BroadcastUpdateAxesIndices(int64_t axesIndices[], const int64_t outputDims[],
    int64_t ubSplitAxis, int64_t ubOuter)
{
    axesIndices[ubSplitAxis]++;
    if (axesIndices[ubSplitAxis] >= ubOuter) {
        axesIndices[ubSplitAxis] = 0;
        // 向外进位
        for (int64_t i = ubSplitAxis - 1; i >= 0; i--) {
            axesIndices[i]++;
            if (axesIndices[i] < outputDims[i]) break;
            axesIndices[i] = 0;
        }
    }
}
```

### 6.3 GM 偏移计算

```cpp
// 普通输入的 GM 偏移
int64_t gmOffset = 0;
for (int64_t i = 0; i < ubSplitAxis; i++) {
    gmOffset += axesIndices[i] * inputStrides[i];
}
gmOffset += axesIndices[ubSplitAxis] * ubFormer * inputStrides[ubSplitAxis];

// 广播输入：stride=0 的轴不贡献偏移
// （在合轴阶段已将广播轴 stride 设为 0，上述公式自然跳过）
```

### 6.4 核心执行循环

---

## 七、Buffer 规划

| Buffer | 大小 | 用途 |
|--------|------|------|
| 普通输入 × N₁ | tileSize × sizeof(T) | 无需广播的输入 |
| 广播输入源 × N₂ | srcTileSize × sizeof(T) | 广播前原始数据 |
| 广播输入展开 × N₂ | tileSize × sizeof(T) | 广播后数据 |
| 输出 | tileSize × sizeof(T) | 计算结果 |
| tmpBuffer | 广播临时区预算 | 实际索引与复制临时区 |

总 UB ≈ (N₁ + 2×N₂ + 1) × tileSize × maxDtypeBytes + tmpBufferSize

---

## 八、常见问题

| 问题 | 原因 | 解决方案 |
|------|------|---------|
| Broadcast 结果错误 | dstShape/srcShape 传反 | dstShape 是输出 tile shape，srcShape 是输入原始 shape |
| dim=2, axis=0 报错 | srcShape[1] 未 32B 对齐 | 使用动态接口或 pad 到对齐 |
| 精度错误 | ubSplitAxis 处拆分导致广播范围不完整 | 确保广播轴不被 UB 切分拆断 |
| 多维索引越界 | axesIndices 进位逻辑错误 | 检查 UpdateAxesIndices 边界 |
