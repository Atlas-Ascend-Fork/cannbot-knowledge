# reduction 范式 empty 模板


> 本范式主模板的完整 kernel 实现，含骨架、偏移计算、CopyIn、Compute、CopyOut。

依赖输入：[reduction-template-overview.md](../reduction-template-overview.md)、[reduction-empty-dag-buffers.md](reduction-empty-dag-buffers.md)、[reduction-tiling-preprocess.md](../reduction-tiling-preprocess.md)、[common/vf-programming-rules.md](../../../common/vf-programming-rules.md)、[common/cast-rules.md](../../../common/cast-rules.md)、[common/sync-and-consistency.md](../../../common/sync-and-consistency.md)、[common/datacopypad-rules.md](../../../common/datacopypad-rules.md)

> Empty 模板与二分树无关（EMPTY_A 早退、EMPTY_R asc_duplicate_scalar 固化值）。本文档同时覆盖 EMPTY_A 和 EMPTY_R 两个子模板。

**范式 kernel 约束**:
- 统一使用 预留 UB 区域，不使用 显式缓冲槽位，显式缓冲槽位 隐藏的同步操作增加模型理解复杂度
按缓冲实际 RAW/WAR 显式规划事件；不继承旧 C++ 互斥封装的自动 ID 分配或隐含保序承诺。
- VF 入口用 `__simd_vf__` 定义，Kernel 侧使用 `asc_vf_call` 调用

**Kernel 代码规则**：
1. **连续 vector 计算 ≥ 2 个必须合入一个 VF**：减少 UB↔register 来回
2. **VF 函数硬约束**：详见 [common/vf-programming-rules.md](../../../common/vf-programming-rules.md) §9
3. **基础计算使用公开 C API**，不要求 C++ 命名空间前缀
4. **`按位宽更新掩码` 引用传递**：详见 [common/vf-programming-rules.md](../../../common/vf-programming-rules.md) §3
5. **b16↔fp32 必须配对使用 dist 模式**：详见 [common/cast-rules.md](../../../common/cast-rules.md) §4
6. **dtype 走 `DTYPE_X` 编译期实例化**：不需要手动 `if constexpr (dtype == ...)` 分支

## 1 kernel 概述

### 1.1 数据流图

**EMPTY_A**：output 空 tensor（0 元素）→ kernel 零计算、零 IO。所有核进入即早退。

```
EMPTY_A:
  if (blockIdx >= usedCoreNum) {             // usedCoreNum=0 → 所有核早退
      return;
  }
```

**EMPTY_R**：R 轴有 0 → reduce 沿空集合 → 每个 output entry 取算子常量 `kEmptyROutputValue`。

```
EMPTY_R:
  # Duplicate 一次（常数，与 aOff 无关）
  if (has_post_elewise):
    DuplicateEmptyROutputVf(tmpBuf_reduce_output, aUbFactor)   // fp32 tmpBuf
  else:
    DuplicateEmptyROutputVf(outBuf, aUbFactor)                  // D_T outBuf 直接

  for aOff in [aStart, aEnd):
    aLen = min(aUbFactor, aEnd - aOff)
    if (has_post_elewise):
      if (has_post_reduce_input): CopyIn_post(aOff, aLen)
      PostElewise(outBuf, tmpBuf_reduce_output, postInBuf, aLen)  // elewise + cast_down
    CopyOut(aOff, outBuf, aLen)                              // GM 上 A 轴 dense
```

### 1.2 kernel IR 描述

本节以IR的形式描述 Empty 模板的算法逻辑。

**注意**：以下只是IR简述，未考虑`UB内对齐/Lock-Unlock段式同步`等等，细节会在后续展开讨论。

```pseudocode
# EMPTY_A: usedCoreNum=0 → 所有核早退
if (blockIdx >= usedCoreNum) return

# 以下仅 EMPTY_R 执行
# blockIdx → [aStart, aEnd)（按 a 元素数 = chunk 数 × aUbFactor 切）
aStart, aEnd = UnravelBlockLoop(blockIdx)
aEnd = min(aEnd, aTotal)
if (aStart >= aEnd) return

# Duplicate 一次：empty_r_output_value 是标量常数，与 aOff 无关
if (has_post_elewise):
    tmpBuf = Duplicate(empty_r_output_value, aUbFactor)     # fp32 tmpBuf
else:
    outBuf = Duplicate(empty_r_output_value, aUbFactor)     # D_T outBuf 直接

# for 循环：变量部分（postIn 每个 aOff 不同）
for aOff in [aStart, aEnd):
    aLen = min(aUbFactor, aEnd - aOff)

    if (has_post_elewise):
        if (has_post_reduce_input):
            postInBuf = CopyIn(GM_x2[aOff])
        # PostElewise: 算子 elewise + cast_down（同一 VF）
        outBuf = PostElewise(tmpBuf, postInBuf)

    CopyOut(outBuf) → GM_y[aOff]    # GM 上 A 轴 dense
```

**实现要点**：
- **`has_post_elewise` / `has_post_reduce_input` 是算子级编译期常量**，由算子公式决定，不同算子取值不同。产出代码前必须先判定本算子的取值，只产出对应路径的代码
- **只分配 postReducePhase buffer**（`P_post` 份），不分配其他 buffer
- **reduce 输出由 `DuplicateEmptyROutputVf` 写算子常量 `kEmptyROutputValue`（取值见 §5.1 表）**
- **asc_duplicate_scalar 一次**：`empty_r_output_value` 是标量常数，asc_duplicate_scalar 填满 buffer 只需做一次。`post_reduce_input` 的 shape 与输出 y 相同（A 轴，size = aTotal），必须每轮 CopyIn
- **asc_duplicate_scalar 目标由 `has_post_elewise` 决定**：有 PostElewise → fp32 tmpBuf；无 → D_T outBuf
- **`if constexpr` 分发** `has_post_reduce_input / has_post_elewise`：纯 sum/max/min/prod 等无 postIn 无 PostElewise 算子直接走 asc_duplicate_scalar + CopyOut，无 CopyIn、无 tmpBuf 分配
- **blockIdx→[aStart, aEnd) 按元素数切分**：非 aLoop 多维解码，EMPTY_R 下 aTotal 是合所有 A 轴后的线性元素数

## 2 Kernel 骨架代码

### 2.1 kernel骨架代码


**Empty 模板特有**：
- 文件组织：`<op>_empty.h`（与 `<op>_base.h` 物理分文件）

## 3 地址偏移计算

### 3.1 核间偏移计算

**EMPTY_A**：无偏移计算（所有核早退）。

**EMPTY_R**：blockIdx → [aStart, aEnd)（按 a 元素数切，非 aLoop）：

```cpp
if (blockIdx < aBigCoreCnt_) {
    aStart = blockIdx * aBigCoreLoopCnt_ * aUbFactor_;
    aEnd   = aStart + aBigCoreLoopCnt_ * aUbFactor_;
} else {
    aStart = aBigCoreCnt_ * aBigCoreLoopCnt_ * aUbFactor_ +
             (blockIdx - aBigCoreCnt_) * aSmallCoreLoopCnt_ * aUbFactor_;
    aEnd   = aStart + aSmallCoreLoopCnt_ * aUbFactor_;
}
aEnd = min(aEnd, aTotal_);                   // 防越界
```

### 3.2 核内循环间偏移计算

**EMPTY_R** 核内循环：`for (int64_t aOff = aStart; aOff < aEnd; aOff += aUbFactor_)`，每次循环处理 `aLen = min(aUbFactor_, aEnd - aOff)` 个元素。

**GM 偏移**：
- 输出偏移 = `aOff`（GM 上 A 轴 dense，无 stride）
- postReduceInput 偏移 = `aOff`（与输出对齐）

## 4 CopyIn MTE2 逻辑

### 4.1 MTE2 指令选型

**EMPTY_A**：无 CopyIn（零计算、零 IO）。

**EMPTY_R**：仅 `CopyIn_post`（有 post_reduce_input 时），从 GM 搬入 postReduceInput：

> **post_reduce_input 搬运约束**：直接按 aOff dense 搬入，UB 内排布与 asc_duplicate_scalar 输出的 dense 排布一致。


> postIn 的 pad（aLen 非 32B 对齐时 HW 补的首元素值）不影响正确性：PostElewise 按 aLen valid 处理、CopyOut 只拷 aLen，无需清零。

### 4.2 UB内数据排布格式

**EMPTY_R**：postInBuf 按 `[aLen]` dense 排列（D_T 域）。

## 5 Compute 计算逻辑

- **二分/累加计算方法描述**：不涉及（empty 只 asc_duplicate_scalar 固化值）
- **按源/目的选择转换 C API 知识**：详见 [common/cast-rules.md](../../../common/cast-rules.md)
- **VF 编程范式**：详见 [common/vf-programming-rules.md](../../../common/vf-programming-rules.md)

### 5.1 算法描述

#### DuplicateEmptyROutputVf

**用途**：EMPTY_R 模板下，将 `kEmptyROutputValue` asc_duplicate_scalar 到目标 buffer。

**取值表**（empty_r_output_value，OutT 域）：

| reducer | empty_r_output_value |
|---------|---------------------|
| sum | `0` |
| mean | **NaN** |
| max | `dtype::lowest()` |
| min | `dtype::highest()` |
| prod | `1` |
| any | `false` (0) |
| all | `true` (1) |

> 算子代码中的常量 `kEmptyROutputValue` 即上表的 empty_r_output_value。

**实现要点**：
- 多数 reducer 的 `empty_r_output_value` 为单位元，**mean = NaN**（与 numpy 一致：空 R 时 reduce 元素数 = 0，`mean = 0/0 = NaN`）
- mean 算子 `empty_r_output_value = NaN`，需用 bit 模式直构（bf16/fp16 的 −inf/+inf/NaN 不能依赖类型系统默认值）
- 有 PostElewise 时写 fp32 tmpBuf，无 PostElewise 时直接写 D_T outBuf

**伪码**：


**要点**：
- `kEmptyROutputValue` 作为参数传入 VF（常量经参数传入，VF 保持纯函数；dtype 转换在调用侧完成）
- asc_duplicate_scalar 目标 dtype 由 `has_post_elewise` 决定：有 → fp32 tmpBuf；无 → D_T outBuf

### 5.2 按源/目的选择转换 C API知识

引用公共知识 [common/cast-rules.md](../../../common/cast-rules.md)。

**EMPTY_R 缩位 按源/目的选择转换 C API**：PostElewise 内的 fp32 → D_T 缩位 按源/目的选择转换 C API（有 PostElewise 时），详见 [reduction-binary-base-kernel-template.md](../reduction-template-binary-base/reduction-binary-base-kernel-template.md) §5.1.5 PostElewise 伪码。

### 5.3 VF 编程规则

引用公共知识 [common/vf-programming-rules.md](../../../common/vf-programming-rules.md)。

**Empty 特有 VF**：DuplicateEmptyROutputVf（见 §5.1）。

## 6 CopyOut MTE3 逻辑

### 6.1 UB Buffer数据排布格式

**EMPTY_R**：outBuf（VECOUT, D_T），形状 `[aLen]`，dense。

### 6.2 CopyOut 指令

**EMPTY_A**：无 CopyOut（零计算、零 IO）。

**EMPTY_R**：


**约束**：
- CopyOut 全部用 `srcStride=0, dstStride=0`（UB 侧 gap=0 + GM 侧 dense）
- CopyOut 不需要 `旧补齐参数结构（不用于 C API）`（UB→GM 方向不支持也不需 padParams）
按缓冲实际 RAW/WAR 显式规划事件；不继承旧 C++ 互斥封装的自动 ID 分配或隐含保序承诺。

## 7 流水同步

### 7.1 Sync 知识

C API 路径采用显式事件管理流水：MTE2→V（输入就绪）、V→MTE3（输出就绪）、V→MTE2（输入槽可覆盖）及 MTE3→MTE2/V（输出槽可覆盖）。每条依赖对应预先规划的 eventId，以 `asc_sync_notify(srcPipe, dstPipe, eventId)` / `asc_sync_wait(srcPipe, dstPipe, eventId)` 配对，不在 VF 内调用。

C++ 互斥对象的运行时 ID 分配/释放无直接等价 C API，删除其模板、自动分配及“禁止事件对”要求。公开 `asc_lock/asc_unlock` 不代管 ID 分配，也不自动构成旧包装器的等价替代；若选择该低层机制，须按其流水、ID 与 execute-mode 文档重新证明协议。

来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/sync/intra_core_sync/`；通用规则见 [sync-and-consistency.md](../../../common/sync-and-consistency.md)。

### 7.2 范式特殊的同步

逐个缓冲枚举首次生产、最后消费、回绕复用的 RAW/WAR。单缓冲先完成完整依赖链，再扩展独立槽位的 double buffer；尾 chunk 与空任务必须保持成对事件。

多输出分别跟踪最后读者，不能因为共享某个同步 ID 就假定已经完成。跨核归约需独立规划参与者、到达条件、workspace 可见性和阶段完成协议；不把 `asc_sync()` 当全核屏障，也不假定自定义阶段辅助函数自带 fence。

## 8 kernel 产出校验

不涉及。
