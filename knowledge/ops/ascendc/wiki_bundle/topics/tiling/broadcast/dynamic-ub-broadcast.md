# Broadcast - 动态 UB Broadcast（DAV_3510）

> **适用场景**：DAV_3510 上中间结果的 UB 内广播。动态 rank Broadcast 无直接等价 C API，原调用、自动临时区和无对齐限制的承诺已删除；保留 shape/stride 规划，由基础原语组合实现。

## 一、与静态接口的对比

| 维度 | DAV_2201 | DAV_3510 |
|---|---|---|
| UB 内广播 | 规划重复源地址与 UB 搬运/标量读写 | VF 中标量广播或按索引收集 |
| 多维 shape | 由算子做合轴、坐标和 stride 计算 | 同左，不存在保留的 rank 1~9 一调用 C Broadcast |
| dtype / 对齐 | 按具体搬运原型核实 | 按具体 load/gather/store 原型核实 |

## 二、API

单元素到寄存器广播使用 `asc_loadalign_brc_elem`；任意轴广播先计算源元素索引，再按 `asc_gather` 的源/目的/索引类型组合收集，并用 `asc_storealign` 写到 UB。两者是构建广播的基础原语，不是动态 shape Broadcast 的一调用等价物。

来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/load/asc_loadalign_brc_elem.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/ub_gather/asc_gather.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/store/asc_storealign.md`

float 标量广播，`srcScalar` 为合法、按 dtype 对齐的 UB 指针，`dst` 为预留完整寄存器容量的 UB 指针，`mask` 对应有效输出通道：

```cpp
vector_float value;
asc_loadalign_brc_elem(value, srcScalar);
asc_storealign(dst, value, mask);
```

示例 supported_dtypes: `float`。其它类型见来源中的准确组合；不继承旧高阶 Broadcast 的 int64/uint64 支持列表。

## 三、约束

| 约束 | 说明 |
|---|---|
| 广播条件 | srcShape[i]=1 且 dstShape[i]>1，坐标映射由算子实现 |
| 存储容量 | 每步 load/store 符合其地址、对齐、通道和容量要求 |
| 地址重叠 | 先证明源数据不会被覆盖，再允许复用 |
| rank | 是算子索引循环的输入，不沿用旧高阶接口的固定上限 |
| 类型 | 分别核对 load/gather/store，不能按一个接口的并集推导 |

## 四、数据流

```
GM → 按方向的搬运 C API → UB [srcShape]
  ↓
源坐标 / stride 映射 → VF 广播或索引收集 → UB [dstShape]
  ↓
Compute → UB → 搬运 C API → GM
```

保留 [ub-broadcast.md](ub-broadcast.md) 的多核和 UB 切分方法；同时把索引向量、输出和临时寄存器的存活区间纳入预算。
