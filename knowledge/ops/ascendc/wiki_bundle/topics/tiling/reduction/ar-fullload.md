# Reduce 类算子 - AR 全载分支

> 基础接口按 C API 与类型来源（`skill:asc-harness-query-find-kernel-apis`） 选择。DAV_2201 的 UB Vector C API 与 DAV_3510 的 VF Reg C API 不可混用；已删除无等价 C 接口的高阶/队列调用片段，保留分块算法。下文的索引、预算、调度辅助函数不是新增 C API。

> **适用场景**: A0=1（尾轴）, R ≤ threshold（全载模式）

---

## 目录

- [一、分支特征](#一分支特征)
- [二、Buffer 规划](#二buffer-规划)
- [三、Tiling 参数计算](#三tiling-参数计算)
- [四、Kernel 实现要点](#四kernel-实现要点)
- [五、常见问题](#五常见问题)
- [六、性能优化建议](#六性能精度优化建议)

---

## 一、分支特征

| 特征 | 说明 |
|------|------|
| **模板类型** | AR 模板（A 轴 + R 轴） |
| **Shape 抽象** | (A1, R) |
| **载入模式** | 全载（整行完整放入 UB） |
| **适用条件** | A0=1, R ≤ [全载阈值](#31-全载阈值) |
| **数据连续性** | 每行 R 个元素连续 |
| **Reduce 结果** | 标量（1 个值） |

---

## 二、Buffer 规划

### 2.1 FP32 场景（Kernel侧）


### 2.2 tmpBufSize 计算（Host侧）

```cpp
uint32_t ComputeReduceBufSize(uint32_t rLengthAlign, uint32_t typeSize) {
    uint32_t perRepeat = 256 / typeSize;  // 64 for FP32
    uint32_t perBlock = 32 / typeSize;     // 8 for FP32
    uint32_t repeats = (rLengthAlign + perRepeat - 1) / perRepeat;
    uint32_t tmpBufSize = ((repeats + perBlock - 1) / perBlock) * perBlock * typeSize;
    return std::max(tmpBufSize, 4096u);  // 最小 4KB
}
```

---

## 三、Tiling 参数计算

### 3.1 全载阈值

解释：在UB中完成1行数据计算时，支持的最大列数R_max。

### 3.2 多核切分参数（Host侧）

```cpp
// 按 A1（行）切分
uint32_t rowsPerCore = (A1 + blockDim - 1) / blockDim;
uint32_t usedCoreNum = (A1 + rowsPerCore - 1) / rowsPerCore;
uint32_t tailCoreRows = A1 % rowsPerCore;
if (tailCoreRows == 0 && A1 > 0) tailCoreRows = rowsPerCore;
```

### 3.3 对齐处理（Kernel侧）


---

## 四、Kernel 实现要点

### 4.1 数据流

```
GM (A1, R) → UB (R)
    ↓
[局部最大值与 partial 合并/局部求和与 partial 合并] → result (1)
    ↓
UB (1) → GM (A1)
```

### 4.1 核心 API 调用（Kernel侧）

> **推荐**：AR 全载使用 **Level 2 接口（逐行处理）**，更简单且无对齐要求


**关键要点**:
- `rowOffset` 计算：用 `rLengthAlign`（UB 中每行按 32 字节对齐存储）
- API `count` 参数：用 `rLength`（只处理有效数据，不包括 padding）
- Buffer 大小：用 `rLengthAlign`（需要容纳对齐后的数据）

### 4.2 流水线设计

**Double Buffer 模式** (`预留地址与容量(que, 2, size)`):
```
Tile N:   CopyIn(row0) → Compute(row0) → CopyOut(row0)
Tile N+1:              CopyIn(row1) → Compute(row1) → CopyOut(row1)
```

---

## 五、常见问题

| 问题 | 原因 | 解决方案 |
|-----|------|---------|
| 输出全 0 | Buffer 未正确初始化 | 检查 选择空闲槽位/确认槽位可复用 配对 |
| FP16 精度差 | 中间计算精度不足 | 使用 FP32 中间计算 |
| 非对齐场景精度错误 | count 用 rLengthAlign 而非 rLength | count 参数用 `rLength`（有效数据个数） |
| 多行数据错误 | rowOffset 计算错误 | rowOffset 用 `rLengthAlign`（UB 按对齐存储） |

---

## 六、性能/精度优化建议

1. **Double Buffer**: 使用 `预留地址与容量(que, 2, size)` 开启, CopyIn/Compute/CopyOut 并行
2. **FP16 混合精度**: Sum/Mean/Prod等计算归约场景下：BF16/FP16 输入，FP32 计算，BF16/FP16 输出
