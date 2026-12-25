# broadcast 范式 standard 模板


> 本范式主模板的完整 kernel 实现，含骨架、偏移计算、CopyIn、Compute、CopyOut。

依赖输入：broadcast-template-overview.md、broadcast-standard-dag-buffers.md、broadcast-standard-tiling-preprocess.md

**范式 kernel 约束**:
- 统一使用预留 UB 区域，不使用显式缓冲槽位，显式缓冲槽位隐藏的同步操作增加模型理解复杂度
按缓冲实际 RAW/WAR 显式规划事件；不继承旧 C++ 互斥封装的自动 ID 分配或隐含保序承诺。
- VF 入口用 `__simd_vf__` 定义，Kernel 侧使用 `asc_vf_call` 调用

## 1 kernel 概述

### 1.1 数据流图

Broadcast 场景数据流：`CopyInBrc → Compute(VF) → CopyOut` 严格串行，预留 UB 区域 单缓冲。

多输入并行搬运：MTE2 分别写入各输入的独立 UB 槽位，所有被本轮 VF 消费的输入完成后才进入计算；复制和计算是否重叠由双缓冲容量与事件生命周期决定，不能仅凭多个输入就省略 MTE2→V 等待。

### 1.2 kernel IR 描述

以二元算子 `out = f(x, y)` 为例（CPU 伪码）：

```cpp
for (flat = start; flat < end; flat++) {
    ubBlockLength = GetUBSplitRange(flat, split);
    FlatToEffectiveCoord(flat, maxBroShape, split.ubSplitIdx, coord);
    for (i = 0; i < ubBlockLength; i++) {
        out[i] = f(x[CalcOffset(coord, inputStrides[0]) + i],
                   y[CalcOffset(coord, inputStrides[1]) + i]);
    }
    CopyOutOne(coord, OUT0, B2, ubBlockLength);
}
```

## 2 Kernel 骨架代码

### 2.1 kernel骨架代码


Kernel 初始化与执行至少满足以下要求：


**参考案例**: [数据流与缓冲规划](broadcast-standard-dag-buffers.md)（Init — 建立流水线）

**Init 详细要求**：
- GM 绑定（保留 `__gm__` 地址空间的输入/输出指针）
- 预留 UB 区域 初始化（`规划缓冲地址与容量`，perBufBytes 32B 对齐）
- NDDMA 参数预计算（5 字段：`loopSize` / `loopSrcStride` / `loopDstStride` / `loopLpSize=0` / `loopRpSize=0`，五字段全初始化含 `loopLpSize=0` / `loopRpSize=0`，否则随机值进硬件）

**参考案例**: [数据流与缓冲规划](broadcast-standard-dag-buffers.md)（Process — 主循环）

**Process 三态注释规范**：

基于 §1.2 P trace（VF融合后），写 Kernel 代码。每行代码上方标注执行前/中/后持有，buffer 用 B0/B1 命名。任意执行中持有数 ≤ P，峰值处标注 `← P_{dtype}=N 峰值`。禁止把融合链拆成多个操作——一条 asc_vf_call 吃掉一组 VF 链。

```cpp
// 执行前: 持有=[]
// 执行中: 持有=[B0]                   ← MTE2 正在写 B0
// 执行后: 持有=[B0]
CopyInBrc(coord, IN0, B0, ubBlockLength);
// 执行前: 持有=[B0]
// 执行中: 持有=[B0, B2]              ← V 读 B0, 写 B2
// 执行后: 持有=[B0, B2]
asc_vf_call<MyVF<T>>(buf_[B2], buf_[B0], buf_[B1], count, ...);
```

**多输出处理**：若算子有 >1 个输出，Process 中每个输出需独立 CopyOutOne 调用，按 P trace 中写明的 buffer 和顺序执行。多个 CopyOut 可连续排列（MTE3 顺序执行），所有计算完成后、第一个 CopyOut 前需 V_MTE3 sync。输出 buffer 在 CopyOut 前不可被覆写。

**Buffer 复用推导**：从 P trace 的持有法则分析中识别每个 buffer 的角色变化点（何时释放、何时重新分配）。Process 代码中 buffer 角色变更须标注 `// UBx 释放` / `// UBx 重新分配为{新角色}`。

## 3 地址偏移计算


### 3.1 核间偏移计算

> 对应 UnravelBlockLoop(), blockIdx -> 多维索引解码

核间切分以 flat tile 为单元，`GetCoreRange(blockIdx, multicore, start, end)` 解码出本核负责的 tile 区间 `[start, end)`。

```cpp
void GetCoreRange(int64_t blockIdx, const MultiCoreResult& mc,
                  int64_t& start, int64_t& end) {
    int64_t mainTiles = mc.mainTiles;
    int64_t mainCoreNum = mc.mainCoreNum;
    if (blockIdx < mainCoreNum) {
        start = blockIdx * mainTiles;
        end = start + mainTiles;
    } else {
        int64_t mainIdx = blockIdx - mainCoreNum;
        start = mainCoreNum * mainTiles + mainIdx * (mainTiles - 1);
        end = start + mainTiles - 1;
    }
}
```

### 3.2 核内循环间偏移计算

> 对应 UnravelUbLoop(), loop循环 -> 多维索引解码

`FlatToEffectiveCoord(flat, maxBroShape, split.ubSplitIdx, coord)` 将 flat 索引解码为 effective_shape 坐标。

`CalcOffset(coord, inputStrides[i], RANK)` 将坐标映射为输入 i 的 GM 偏移。broadcast 轴 stride=0，实现随路广播。

```cpp
int64_t CalcOffset(const int64_t *coord, const int64_t *strides, int64_t rank) {
    int64_t off = 0;
    for (int64_t d = 0; d < rank; d++) {
        off += coord[d] * strides[d];
    }
    return off;
}
```

> **API 入参单位约束**：`__gm__ T*::operator[]` 取**元素索引**（非字节偏移）。`CalcOffset` 返回元素数。若函数内部做了 `* sizeof(T)` 返回字节，则 `gmIn_[bytes]` 会被误当元素索引，地址错位 ×4。必须确保 CalcOffset 返回元素数。

## 4 CopyIn MTE2 逻辑


### 4.1 MTE2 指令选型


GM 输入的广播使用 asc_ndim_copy_gm2ub，在 Kernel-side 完成；完整参数及示例见 [NDDMA 规则](../../../common/nddma-rules.md) §2、§4.1。

1. 用 asc_set_ndim_loop0_stride 至 asc_set_ndim_loop4_stride 配置每维目的、源 stride，单位为元素；loop0 对应最内维。
2. 广播轴源 stride=0，目的 stride 按展开后的 UB 物理布局递推。当前 split 轴 loop size 使用 ubBlockLength，未使用的 loop size=1、stride=0。
3. 初始化 asc_ndim_pad_count_config 并调用 asc_set_ndim_pad_count；需要常数填充时另设 asc_set_ndim_pad_value，不能继承上一次调用的状态。
4. 调用 asc_ndim_copy_gm2ub，传入目的 UB 指针、源 GM 指针、五维 loop size、loop0 左右 padding、填充模式与 L2 cache mode。
5. 最多 5 维；外层剩余轴由 Kernel 循环解码，每次重新计算源/目的元素偏移。Flat loop、Outer loop 和 NDDMA 三层覆盖区间不得重叠。
6. MTE2 完成后建立消费者依赖，再调用 VF。输入 dtype 只使用 NDDMA 源文档支持的集合。

### 4.2 UB内数据排布格式

> MTE2 搬运UB后，UB内的数据排布格式

UB 内数据按 effective_shape 的 UB 内轴排布：`ubFactor × ∏_{j>k} d_j` 个连续元素。NDDMA 随路 broadcast 已在搬运时展开，UB 内无需额外广播操作。

## 5 Compute 计算逻辑

**内容**:
- 算式：element-wise 计算（asc_mul/asc_add/asc_sub/asc_div/asc_sqrt/asc_exp 等）
- 按源/目的选择转换 C API 知识：FP16/BF16 ↔ FP32 转换
- VF 编程范式（`__simd_vf__` + `asc_vf_call`）

### 5.1 算法描述

> 选填，如果用到了具体的算法，就增加描述

以 Adam 的 asc_madd 融合为例：`dst = src0 * src1 + dst`（asc_mul + asc_add 硬件融合，dst 就地覆写省一个中间 buffer）。

### 5.2 按源/目的选择转换 C API知识


half/bfloat16_t 输入若需 fp32 计算，在 VF 内用具体的 half2float / bfloat162float 转换原型扩位，并明确 ASC_POSITION_EVEN/ODD。fp32 输出使用实际存在的 float2half / float2bfloat16 舍入后缀原型缩位。

转换可与前后寄存器计算融合；是否需要额外 UB 中转取决于跨 VF 的活跃期，不是所有转换都固定增加一个 buffer。完整调用、类型矩阵及位置配对见 [cast-rules.md](../../../common/cast-rules.md) §2、§4。

检查：输入/输出 packed 布局一致；mask 粒度与转换原型一致；舍入按算子精度契约选择；GM 输出长度按实际输出 dtype 换算为字节。

### 5.3 VF 编程规则


使用 `__simd_vf__` 定义入口，由 Kernel 通过 `asc_vf_call` 调用；完整 float 循环及调用示例见 [VF 编程规则](../../../common/vf-programming-rules.md) §7–§10。

| 项目 | 要求 |
|------|------|
| 数据寄存器 | 按 dtype 选择 vector_float、vector_half、vector_bfloat16_t 等实际类型 |
| 掩码 | vector_bool；8/16/32 位元素分别使用 asc_update_mask_b8/b16/b32，并独立维护 remaining |
| 广播 | UB 标量使用 asc_loadalign_brc_elem；寄存器 lane 0 使用 asc_duplicate |
| 融合乘加 | asc_fma 返回 src0×src1+src2；asc_madd 更新 dst+=src0×src1 |
| 循环与地址 | float 一寄存器为 64 个元素；完整 load 容量与尾块有效写回分别验证 |
| buffer 份数 | 由输入/输出和跨阶段存活值推导，不为每条 Reg 指令固定分配独立 UB buffer |
| 搬运 | asc_copy_gm2ub_align / asc_copy_ub2gm_align 的 size 为字节；对齐要求按目标原型核实 |

融合乘加来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_fused/asc_fma.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_fused/asc_madd.md`。其余原型逐项查 SDK 声明与限制（`skill:asc-harness-query-find-kernel-apis`） 与源文档，不能把中文占位名称当作可调用函数。

## 6 CopyOut MTE3 逻辑

> **通用 按方向选择补齐搬运 C API 规则见 [datacopypad-rules.md](../../../common/datacopypad-rules.md)**：`DataCopyExtParams`/`旧补齐参数结构（不用于 C API）` 字段、stride 的 gap vs advance 语义、UB(datablock)/GM(byte) 单位区别、32B 对齐规则、padding 首元素值陷阱、`rsv` 必填 0。本节只讲 Broadcast 范式的 CopyOut 调用，底层规则不再展开。


### 6.1 UB Buffer数据排布格式

> reduce后多根A轴在ub内，是如何排布的

UB 内输出数据按 effective_shape 的 UB 内轴排布，连续 `ubBlockLength × innerCount` 个元素。

### 6.2 CopyOut 指令

- **必须用 `按方向选择补齐搬运 C API`，不能用 `按方向选择 GM/UB 搬运 C API`**——`按方向选择 GM/UB 搬运 C API` 要求 `count % C0 == 0`（32B 对齐），标量或小 tensor 不满足
- `按方向选择补齐搬运 C API` 内部补齐到 32B，写入 GM 时自动丢弃假数据，保证只写 `blockLen` 字节到 GM，不越界
- `blockLen = count × sizeof(T)`


## 7 流水同步

按缓冲实际 RAW/WAR 显式规划事件；不继承旧 C++ 互斥封装的自动 ID 分配或隐含保序承诺。

**参考案例**: [数据流与缓冲规划](broadcast-standard-dag-buffers.md)（持有法则→同步点推导方法）
按缓冲实际 RAW/WAR 显式规划事件；不继承旧 C++ 互斥封装的自动 ID 分配或隐含保序承诺。

### 7.1 Sync 知识

C API 路径采用显式事件管理流水：MTE2→V（输入就绪）、V→MTE3（输出就绪）、V→MTE2（输入槽可覆盖）及 MTE3→MTE2/V（输出槽可覆盖）。每条依赖对应预先规划的 eventId，以 `asc_sync_notify(srcPipe, dstPipe, eventId)` / `asc_sync_wait(srcPipe, dstPipe, eventId)` 配对，不在 VF 内调用。

C++ 互斥对象的运行时 ID 分配/释放无直接等价 C API，删除其模板、自动分配及“禁止事件对”要求。公开 `asc_lock/asc_unlock` 不代管 ID 分配，也不自动构成旧包装器的等价替代；若选择该低层机制，须按其流水、ID 与 execute-mode 文档重新证明协议。

来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/sync/intra_core_sync/`；通用规则见 [sync-and-consistency.md](../../../common/sync-and-consistency.md)。

### 7.2 范式特殊的同步

逐个缓冲枚举首次生产、最后消费、回绕复用的 RAW/WAR。单缓冲先完成完整依赖链，再扩展独立槽位的 double buffer；尾 chunk 与空任务必须保持成对事件。

多输出分别跟踪最后读者，不能因为共享某个同步 ID 就假定已经完成。跨核归约需独立规划参与者、到达条件、workspace 可见性和阶段完成协议；不把 `asc_sync()` 当全核屏障，也不假定自定义阶段辅助函数自带 fence。

## 8 kernel 产出校验

**计算流伪码规范**: [broadcast-standard-compute-flow.md](broadcast-standard-compute-flow.md)（定义、格式、示例）
**参考材料**：[数据流与缓冲规划](broadcast-standard-dag-buffers.md)、[物理计算流验证](broadcast-standard-tiling.md#7-物理计算流验证-harness)、[Kernel 主循环要求](#21-kernel骨架代码)。

> 重要！为了校验agent是否真正理解了模板逻辑，需要产出完整的使用C语言表达的for循环代码，或 Halide IR描述。"人"来校验。

**对范式开发者的要求**：
- 1. 枚举本模板所有的for循环表达，作为 golden。可以人工枚举，可以人与agent交互产生，不管怎样，需要"人"保证正确性。
- 2. 删除 golden, agent读取本文档可以产出同样的for循环表达，如果产出不了，需要不断改进范式，直到agent能产出与golden一致的结果
- 3. golden 随本章节上库

**golden 样例（Adam Process for 循环, RANK=4, P=5）**：

```cpp
// 外层：核间 tile 循环
for (int64_t flat = start; flat < end; flat++) {
    ubBlockLength = GetUBSplitRange(flat % split.ubOuter, split.ubOuter, split.ubFactor, split.ubTail);
    count = ubBlockLength * innerCount;
    FlatToEffectiveCoord(flat, maxBroShape, RANK, split.ubSplitIdx, split.ubFactor, split.ubOuter, coord);

    // S1: CopyIn(IN0→UB0) → Mul(UB2=UB0*UB0)
    // S2: CopyIn(MUL1→UB1) → Mul(UB3=UB0*UB1)
    // S3: CopyIn(IN2→UB0, MUL→UB1) → MulAddDst(UB3=UB1*UB0+UB3)  [asc_vf_call]
    // S4: CopyIn(MUL3→UB4) → Mul(UB4=UB2*UB4)
    // S5: CopyIn(IN1→UB0, MUL2→UB2) → MulAddDst(UB4=UB0*UB2+UB4)  [asc_vf_call]
    // S6: Sqrt(UB0=sqrt(UB4))
    // S7: CopyIn(ADD2→UB2) → Add(UB1=UB0+UB2)                     ← 峰值 P=5
    // S8: Div(UB2=UB3/UB1)
    // S9: CopyIn(IN4→UB0) → Mul(UB1=UB2*UB0)                     ← 峰值 P=5
    // S10: CopyIn(IN3→UB0) → Sub(UB2=UB0-UB1)                     ← 峰值 P=5
    // CopyOut(OUT0←UB4, OUT1←UB3, OUT2←UB2)
}
```

关键特征：5 个 buffer 动态复用（UB0-UB4 角色在 CopyIn/中间结果/CopyOut 间轮转），峰值 P=5 出现在 S7b/S9b/S10b（同时持有 5 个 buffer），asc_madd 硬件融合省 1 个中间 buffer（S3c/S5c 用 `asc_vf_call` 而非 asc_mul+asc_add 两步）。

**API 验证流程**：从 Sync 代码（§7）中提取每步操作对应的 AscendC API，逐项查白名单。表格：Sync 步骤 | API | 白名单 | dtype 支持 | 约束 | 结论。

**结论判定规则**：API 在白名单中且平台支持且约束已处理 → "通过"；不在白名单或平台不支持 → "不通过"。

**若任一 API 不通过 → 退回 §1.2 P trace，换 API 重新推导 P 值 → 重走 Process → 重走 Sync → 重查本节**，直到全部通过。

**错题集（实战案例）**：

| 案例 | 症状 | 根因 | 修复 |
|------|------|------|------|
| count=0 | [256,128,64] 全同形，device 结果全错 | RANK=4 但实际 rank=3，`maxBroShape[3]=0`（后补 0）乘进 innerCount | TilingData 改前补 1（padding 进 NDDMA 最外维无害） |
| NDDMA UB 溢出 | [17,7,13,24,29,6] 6 维，RANK=8 | NDDMA 维数写死 5，NDDMA 覆盖范围与 flat loop / outer loop 三层重叠 | `nddmaDims = min(RANK-k, NDDMA_DIMS)`，三层不重叠 |
| CalcOffset bytes vs elements | Tiling 正确，device 仍错 | `CalcOffset` 末尾 `* sizeof(T)` 返回 bytes，`gmIn_[bytes]` 当元素索引用 | CalcOffset 返回元素数 |
| loopLpSize/loopRpSize 未初始化 | device 结果随机错误，同输入多次跑结果不同 | `NdDmaLoopInfo` 的 `loopLpSize`/`loopRpSize` 是随机值 | Init 循环内加 `loopLpSize[nd]=0; loopRpSize[nd]=0` |
按缓冲实际 RAW/WAR 显式规划事件；不继承旧 C++ 互斥封装的自动 ID 分配或隐含保序承诺。

**问题定位 4 步法**：
1. **Tiling 日志 × 设计文档**：逐字段对照设计文档预期值，从 `tiling->` struct 数组打印（R 维全量含 padding），禁止从中间 vector 打印
2. **Python 交叉验证**：计算流序列 / 循环 count / 地址偏移 / NDDMA 参数，4 块纯逻辑各出 Python 对比，随机 case 100 次
3. **API 接口契约检查**：每个 `按方向选择 GM/UB 搬运 C API`/`按方向选择补齐搬运 C API`/NDDMA 调用点，逐项对照约束速查表（方向、count 约束、入参单位、结构体字段）
按缓冲实际 RAW/WAR 显式规划事件；不继承旧 C++ 互斥封装的自动 ID 分配或隐含保序承诺。
