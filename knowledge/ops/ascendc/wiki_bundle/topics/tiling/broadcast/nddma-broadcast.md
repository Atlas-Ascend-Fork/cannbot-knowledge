# Broadcast - NDDMA Broadcast 分支（DAV_3510）

> 基础接口按 C API 与类型来源（`skill:asc-harness-query-find-kernel-apis`） 选择。DAV_2201 的 UB Vector C API 与 DAV_3510 的 VF Reg C API 不可混用；已删除无等价 C 接口的高阶/队列调用片段，保留分块算法。下文的索引、预算、调度辅助函数不是新增 C API。

> **适用场景**: 合轴后多维，DAV_3510 芯片。**仅用于 GM→UB 搬入阶段**，通过 NDDMA 硬件 stride=0 配置自动广播，数据到达 UB 时已是广播后的完整 tile。不适用于 UB 内部广播（UB 内部请使用 [动态 UB Broadcast](dynamic-ub-broadcast.md)）。
>
> **DAV_2201 不支持 NDDMA**，请使用 [UB Broadcast 静态接口](ub-broadcast.md)。

---

## 一、分支特征

| 特征 | 说明 |
|------|------|
| **芯片要求** | DAV_3510（Ascend 950） |
| **合轴后维度** | > 1 维 |
| **广播方式** | GM→UB 搬运时，NDDMA 硬件根据 stride=0 自动复制数据 |
| **与 UB BRC 的区别** | 不需要 UB 内 `显式广播索引与搬运()` API 调用，搬入即完成广播 |
| **NDDMA 最大维度** | 5 维。超过 5 维需要外层循环 + 多次 NDDMA 调用 |

---

## 二、核心 API：NDDMA 多维搬运

多维搬运使用具名 C API，不沿用旧 C++ 参数结构。来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_ndim_copy_gm2ub.md`；声明：`asc-devkit: include/c_api/vector_datamove/vector_datamove.h`。

### 2.1 循环与 stride 配置

`asc_set_ndim_loop0_stride` 至 `asc_set_ndim_loop4_stride` 均先传目的 stride，再传源 stride，单位元素。loop0 是最内层；未使用的外层 loop 大小设 1。源 stride=0 实现对应轴重复读取。

### 2.2 调用方式

[1,3,8] → [4,3,8] 的 float 示例（dst 至少 96 个元素且符合 NDDMA 对齐/容量约束，src 至少 24 个元素），不启用额外 padding：

```cpp
asc_ndim_pad_count_config padCount{};
asc_set_ndim_pad_count(padCount);
asc_set_ndim_pad_value(0.0f);
asc_set_ndim_loop0_stride(1, 1);
asc_set_ndim_loop1_stride(8, 8);
asc_set_ndim_loop2_stride(24, 0);
asc_set_ndim_loop3_stride(0, 0);
asc_set_ndim_loop4_stride(0, 0);
asc_ndim_copy_gm2ub(dst, src, 8, 3, 4, 1, 1, 0, 0, true,
    asc_load_l2_cache_mode::NORMAL_FIRST_VICTIM);
```

`asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_ndim_copy_gm2ub.md` 的 supported_dtypes 为 `int8_t, uint8_t, fp4x2_e2m1_t, fp4x2_e1m2_t, fp8_e8m0_t, fp8_e5m2_t, fp8_e4m3fn_t, int16_t, uint16_t, half, bfloat16_t, int32_t, uint32_t, float`；不包含 bool、complex、double、int64_t、uint64_t。

### 2.3 stride=0 的广播效果

```
示例: x=[1,3,8] 广播到 out=[4,3,8]
  inputStrides  = [0, 8, 1]    ← 轴 0 stride=0，需要广播
  outputStrides = [24, 8, 1]

NDDMA 配置:
  loopSize      = [4, 3, 8]
  loopSrcStride = [0, 8, 1]    ← srcStride[0]=0，硬件在轴 0 重复读同一块数据
  loopDstStride = [24, 8, 1]

效果: 硬件自动将 [1,3,8] 的数据复制 4 次填满 [4,3,8]
```

---

## 三、两种模式


### 3.1 WithoutLoop（schMode=1）：UB 切分后剩余轴 ≤ 5

将剩余轴由内到外映射到 loop0~loop4。尾块改变相应 loop size；每次切换形状时更新 stride。padding 是额外配置，不由广播自动推导。

```cpp
asc_ndim_pad_count_config padCount{};
asc_set_ndim_pad_count(padCount);
asc_set_ndim_pad_value(0.0f);
asc_set_ndim_loop0_stride(1, 1);
asc_set_ndim_loop1_stride(8, 8);
asc_set_ndim_loop2_stride(24, 0);
asc_set_ndim_loop3_stride(0, 0);
asc_set_ndim_loop4_stride(0, 0);
asc_ndim_copy_gm2ub(dst, src, 8, 3, 4, 1, 1, 0, 0, true,
    asc_load_l2_cache_mode::NORMAL_FIRST_VICTIM);
```

### 3.2 WithLoop（schMode=2）：UB 切分后剩余轴 > 5

最内五维交给 NDDMA，外层由算子遍历并计算 GM/UB 起点。每个外层子块更新指针偏移，保持 loop0~loop4 配置匹配；不是传入六维以上的 C API。需要读取其它核更新的 GM 内容时，按 `asc_ndim_copy_dci` 文档刷新缓存，不无条件每次调用。

### 3.3 FuseAxis 优化（WithLoop + CopyBrcSize ≤ 4）

当 CopyBrc 节点数 ≤ 4 且 ≥ 3 时，尝试将广播模式相同的相邻轴合并，减少 NDDMA 调用次数：

```cpp
// 从最内轴向外扫描，相邻轴广播模式相同（都 stride=0 或都 stride>0）则合并
while (count > ubSplitAxis) {
    curFlag = inputStrides[count] == 0 ? 0 : 1;
    if (curFlag != oriFlag) {
        // 不同模式 → 新维度
        outputDims2[newCount] = outputDims[count];
    } else {
        // 相同模式 → 合并
        outputDims2[newCount] *= outputDims[count];
    }
}
```

---

## 四、Tiling 参数计算

与 UB Broadcast 分支完全相同（共用 `DoBrodcastTiling`），仅 schMode 不同：

```cpp
// 判定
int64_t axisInsideUB = shapeLen - ubSplitAxis;
if (axisInsideUB <= 5) {
    schMode = 1;   // WithoutLoop
} else {
    schMode = 2;   // WithLoop
}
```

---

## 五、Kernel 执行流程

---

## 六、与 UB Broadcast 的对比

| 对比 | UB 广播组合 | NDDMA |
|---|---|---|
| 时机 | 搬入后按坐标显式复制/收集 | GM→UB 搬入时源 stride=0 重复读取 |
| 缓冲 | 源、目的和索引的存活区域 | 目的 tile，另计计算中间区 |
| API | 基础搬运 / VF 广播与 gather | `asc_set_ndim_loop0_stride` 至 loop4 + `asc_ndim_copy_gm2ub` |
| 维度 | 算子管理外层索引 | 每次最多五维，超出部分外层遍历 |
| dtype | 各原语交集 | 以本页 supported_dtypes 为准 |

## 七、约束

| 约束 | 说明 |
|------|------|
| **芯片** | 仅 DAV_3510（Ascend 950），DAV_2201 不支持 |
| **NDDMA 最大维度** | 5。超过 5 维需外层循环 |
| **stride=0 含义** | inputStrides 中 stride=0 的轴，硬件重复读取不推进地址 |
| **无广播退化** | inputStrides == outputStrides 时退化为 按方向选择补齐搬运 C API |
