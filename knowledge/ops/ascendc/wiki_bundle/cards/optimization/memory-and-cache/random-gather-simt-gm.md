---
title: 随机 gather 逐元素 DMA 被提交开销主导：改 SIMT 直访 GM，受控 A/B 约 15 倍
summary: 每个输出只读一个随机源元素时，逐元素 DataCopyPad 要经历 GM 到 32B 槽再到 GM、方向事件同步与槽复用保护，DMA 提交与同步成为主导开销。改成一元素一线程的 SIMT grid-stride 直访 GM，地址语义不变；950 上同轮受控 A/B 实测约为逐元素 DMA 路线的 14.97 倍，逐元素 DMA 保留为回退。
use_when:
  - 每个输出位置只读一个随机源元素、写一个唯一输出位置，索引无法合并成连续块
  - 精度全部通过但性能差，耗时里 DMA 提交与 SetFlag/WaitFlag 同步占比远高于计算
  - 索引已批量预取进 UB，逐个 payload 仍各自提交 GM 到 UB 再到 GM，没有变快
  - 随机索引 kernel 报 507035 级联故障，怀疑越界索引算出了非法的 GM 地址
platforms: [950]
exec_model: [simt, simd]
scope: [kernel]
tags: [domain/data-movement, domain/compute-simt, symptom/perf-regression, mechanism/sync-overhead, mechanism/dma-alignment, technique/ab-compare, technique/probe, api/DataCopyPad, api/DataCopyExtParams, api/VF_CALL, error/507035]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/performance/random_gather_per_element_dma_should_switch_to_simt_direct_gm.md
---

# 随机 gather 逐元素 DMA 被提交开销主导：改 SIMT 直访 GM，受控 A/B 约 15 倍

## 适用条件

- 访问模式同时满足：每个输出位置只读一个随机源元素并写一个唯一输出位置；线程间没有共享值、归约、重复目标写或顺序依赖；输出坐标能独立还原，源地址由逐轴 stride 与索引值决定。覆盖纯随机 indexed-read 与 gather 类搬运。
- 实测平台为 Ascend950PR（dav-3510）、CANN 9.0.1，单文件直调 kernel；数据类型覆盖 fp16、fp32、bf16、int8、int32、int64，索引类型 int8、int32、int64。
- 不覆盖：scatter 或含重复目标写、原子与确定顺序的路径；连续段或可合并成大段的搬运（批量 DMA 更合适）；以 SIMT 替代所有 DataCopy 的主张。

## 要点

**判别：每元素固定开销是否主导。** 逐元素 DataCopyPad 路线能过精度，但每个随机元素都要设置 DMA 描述、写入 32B 对齐槽、等 MTE2 到 MTE3、从槽写回 GM、再等 MTE3 到 MTE2 释放槽。即使索引批量预取，这些固定开销仍按输出元素发生，实际计算只剩一次地址解码和一次值拷贝。画像特征是 DMA 提交与方向事件同步占比远高于计算。同轮、同 device、同正确性门槛的受控 A/B 里，两条路线精度都完整通过，SIMT 直访 GM 的平均性能约为逐元素 DMA 的 14.97 倍；该倍数只证明此访问模式下路线选择的方向，不外推到连续段 gather、其他算子或其他平台。

**处理：一元素一线程 grid-stride 直访 GM。** 输出所有权天然唯一，无需队列、UB 槽和方向事件。保留逐轴 outShape、outStride、xStride 地址公式，只替换传输机制：

```cpp
__simt_vf__ __aicore__ void GatherSimtVf(uint64_t totalOutput, int64_t n, int64_t dim,
    __gm__ T *xPtr, __gm__ IT *indexPtr, __gm__ T *yPtr) {
    uint64_t index0 = Simt::GetBlockIdx() * Simt::GetThreadNum() + Simt::GetThreadIdx();
    uint64_t stride = Simt::GetThreadNum() * Simt::GetBlockNum();
    for (uint64_t o = index0; o < totalOutput; o += stride) {
        int64_t idxVal = indexPtr[o];
        if (idxVal < 0 || idxVal >= midSrc) { idxVal = 0; }  // 越界防御，语义随目标算子契约
        int64_t off = idxVal * xStrideDim;
        for (int64_t d = 0; d < n; ++d) {
            if (d == dim) { continue; }
            off += (o / outStride[d]) % outShape[d] * xStride[d];
        }
        yPtr[o] = xPtr[off];
    }
}
```

wrapper 里用 `Simt::VF_CALL` 发射线程函数，`LAUNCH_BOUND` 与 `Dim3` 复用同一线程数常量，避免声明与调用配置漂移。host 侧生成地址 LUT 时先衡量 LUT 生产与传输成本，SIMT 在线逆序解码坐标通常更适合做快路。

**回退路线一并保留。** 逐元素 32B 槽 DMA 路线（索引经 TQue 的 EnQue/DeQue 同步批量搬入，payload 用单元素 `DataCopyExtParams` 描述符分小批发射 GM 到 UB 再到 GM，双向 SetFlag/WaitFlag 保护槽复用）作为回退，用于 SIMT 编译失败、目标 dtype 的标量 GM 访问异常或稳定性探针失败时。索引读取必须走 TQue 交接同步，S 管不遵守裸的 MTE2 PipeBarrier，直接 GetValue 会与索引 DMA 竞争。

**越界索引先钳制。** 垃圾索引会算出超过 48 位的 GM 地址，引发级联的 ACL 507035 设备故障；两条路线都在取数前把越界索引钳到 0。钳制语义属于目标算子契约，示例中的钳到 0 不可直接迁移到有别的错误处理约定的算子。

## 验证与边界

- 14.97 倍来自同一轮受控 A/B（Ascend950PR、dav-3510、CANN 9.0.1），before 与 after 都完整通过同一精度门槛，比较的是传输路线本身；A2、A3 与其他 CANN 版本未验证，950 的标量 GM 访问行为不能视为跨平台事实。
- 曾把低性能归因到 tile 大小与槽批量数而保留逐元素 DMA，被同轮 A/B 证伪：索引已批量预取时主要差异仍来自 payload 传输机制。
- 线程间共享源值、需要缓存复用，或地址解码成本远高于访问本身时，先比较 UB 缓存、LUT 与分块路线再选型。
- 从 GatherV2 生产实现迁移连续 inner-segment 语义到 torch.gather 类算子时，索引依赖全部输出坐标，只能迁移 SIMT 机制与地址拆解思路，不能迁移连续段假设。

## 来源与关联

- 来源：random_gather_per_element_dma_should_switch_to_simt_direct_gm.md（`ops/ascendc/runbooks/performance/`），支持判别信号、14.97 倍受控 A/B、grid-stride 模板与失效边界。
- 固定步长、可合并的跨步选择是另一端，见 [跨步取数先读超集窗口再用向量 Gather 压实](strided-gather-read-superset-window.md)。
- SIMD 与 SIMT 的整体选型见 [SIMD 与 SIMT 选型](../../implementation/compute/simd-vs-simt-selection.md)。
- SetFlag/WaitFlag 跨迭代配平与事件 id 约束见 [SetFlag/WaitFlag 逐轮配平](../../debugging/runtime-faults/err-507014-setflag-waitflag-pair.md)。
