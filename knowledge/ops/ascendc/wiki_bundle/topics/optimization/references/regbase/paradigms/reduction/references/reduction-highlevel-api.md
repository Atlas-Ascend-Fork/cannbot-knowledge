# 归约计算规则

## 1 API 原型

DAV_3510 的局部归约接收寄存器和 vector_bool，在 AIV 的 SIMD VF 内执行。float 原型如下：

```cpp
__simd_callee__ inline void asc_reduce_sum(vector_float& dst,
    vector_float src, vector_bool mask);
__simd_callee__ inline void asc_reduce_max(vector_float& dst,
    vector_float src, vector_bool mask);
__simd_callee__ inline void asc_reduce_min(vector_float& dst,
    vector_float src, vector_bool mask);
```

| C API | supported_dtypes：源→目的 |
|-------|-------------------------|
| asc_reduce_sum | int16_t→int32_t、uint16_t→uint32_t、half→half、int32_t→int32_t、uint32_t→uint32_t、float→float |
| asc_reduce_max / asc_reduce_min | int16_t、uint16_t、half、int32_t、uint32_t、float；源与目的同类型 |

求和结果位于 lane 0，其余 lane 置 0。最大/最小值归约的值位于 lane 0，lane 1 为文档定义的索引信息；不能把两个原型的输出布局混用。bf16、int8、complex、double 不属于上述直接原型的类型集合。

来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_reduce/asc_reduce_sum.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_reduce/asc_reduce_max.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_reduce/asc_reduce_min.md`。声明：`asc-devkit: include/c_api/reg_compute/compute/reg_reduce.h`。

## 2 硬约束

| 约束 | 规则 |
|------|------|
| 归约范围 | 一次局部调用只处理当前寄存器中被 mask 选中的元素 |
| 访问范围 | UB load/store 单独遵守地址对齐和容量要求；归约 mask 不保护先前的完整 load |
| 尾块 | mask 标明有效元素；求和的无效 lane 等效为 0，max/min 分别按其类型最小/最大值处理 |
| 全空 mask | sum 输出 +0；max/min 的默认结果、索引和异常值语义逐原型核实 |
| 累加精度 | int16/uint16 求和扩位到 int32/uint32；half 求和不自动扩为 float |
| 转换 | bf16/int8 等需根据算子精度要求先选择已核实的转换链，不能直接调用不存在的重载 |
| NaN 与零符号 | max/min 的 NaN、首个索引和 ±0 规则按源文档实现，不能用任意比较顺序替代 |
| 跨 tile/跨核 | partial 合并、workspace 与同步由外层算法显式组织 |

均值、乘积、any/all 需要独立分解与验证，不从上述三种原型推导其存在同名高阶 C 调用。

## 3 Pattern 选择

| tail 类型 | UB 逻辑布局 | 计算方式 |
|-----------|-------------|----------|
| tail-R | [aBundle, rBundle] | 按 A 行逐块装载连续 R，局部归约后合并该行 partial |
| tail-A | [rBundle, aBundle] | 每次读取连续 A，跨 R 对相同 A 位置逐元素累加/比较 |

其中 aBundle = aUbFactor × innerAProdAlign，rBundle = rUbFactorAlign × innerRProdAlign。它们描述布局，不是传给 asc_reduce_sum 的 Pattern 或 shape 参数。tail-A 不能对整寄存器直接归约而丢失独立的 A 输出。

## 4 srcShape 计算

区分有效 shape 与物理 padded shape：tail-R 的物理布局为 [aUbFactor × innerAProdAlign, rUbFactorAlign × innerRProdAlign]；tail-A 顺序相反。地址步长按物理布局计算，mask 和输出计数按有效元素数计算。

不能仅依赖 padding 值完成 max/min/乘积等归约。有效掩码或填充值必须与当前 reducer 的单位元、NaN 行为及后续逐元素计算一致。

## 5 缓冲复用与 buffer 份数

| 活跃值 | 规划依据 |
|--------|----------|
| preReduceResult | 输入 tile，持续到最后一次局部 load 完成 |
| preReduceResultTail | 二分主尾配对时的额外输入，配对完成后才能复用 |
| 局部 accumulator / result | 尽量留在寄存器；跨 VF 或跨 tile 保存时才计入 UB |
| cacheBuf | 保存跨 tile 二分 partial，按层 stride 和有效输出数分配 |

局部 Reg 归约没有 sharedTmpBuffer、srcInnerPad、isReuseSource 参数。是否覆写 UB 输入由实际 load/store 和最后消费者决定，而不是一个隐式开关。buffer 份数由 [DAG 与缓冲规划](reduction-template-binary-base/reduction-binary-base-dag-buffers.md) 的 trace 确定，不能从某个高阶重载固定推导为 3 份。

## 6 局部归约与跨 tile 累加方式

### 6.1 关键参数

- float 每寄存器 64 个元素，按 256B 容量规划完整 load。
- rValid 是当前有效 R 元素数，rStride 是物理 UB 行 stride，两者不能混用。
- rLoopCntTotal 是跨 tile 的循环数；二分缓存层数由 [二分累加规则](reduction-binary-sum.md) 确定。
- count=0 的算子结果由 Empty 分支契约决定，不因局部 sum 的空 mask 输出 0 而忽略其他 reducer。

### 6.2 四步算法

1. 按逻辑坐标和 padded stride 定位当前有效 R/A tile。
2. tail-R 按块局部归约并合并 partial；tail-A 按相同 A 位置跨 R 累计。带尾块的跨迭代累加要保留之前的有效累计值，不能被新一轮 mask 零化。
3. 跨 tile partial 按缓存树层级与规定顺序合并；主尾配对、padding 清理和每层有效范围单独处理。
4. 最终 partial 执行 PostElewise，再仅写出有效 A 元素。多个核参与时先完成 workspace 合并与跨核协议。

### 6.3 示例

单行 float、R=65、tail-R：第一块包含 64 个有效元素，第二块仅 1 个有效元素；分别用相应 mask 归约，再把两个 lane 0 结果合并。第二块的 UB 仍为完整寄存器 load 预留容量。R=64 时只有一块；R=0 交给 Empty 分支。

### 6.4 与范式二分缓存树的关系

asc_reduce_sum 的局部累加采用源文档规定的二叉树顺序；跨 tile 的缓存树是另一层算法。两层的输入规模、索引和缓冲不同。改变 tile 大小、局部合并或缓存吸收顺序都可能改变浮点误差，须按算子精度标准验证。
