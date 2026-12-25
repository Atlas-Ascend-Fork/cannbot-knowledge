# Softmax 设计路径使用指南

> 适用架构：arch35（A5 / DAV_3510）。

## 设计选型

| 路径 | 适用数据流 | 设计说明 |
|---|---|---|
| AR-SmallR | R 很小，转置后沿伴生轴向量化 | [AR-SmallR](softmax_v2_ar_small_r.md) |
| AR-FullLoad | 一行统计量与输入可全量驻留 UB | [AR-FullLoad](softmax_v2_ar_full_load.md) |
| AR-Recompute | R 超 UB，分阶段重读 | [AR-Recompute](softmax_v2_ar_recompute.md) |
| ARA-FullLoad | 三维布局，R 全量驻留 | [ARA-FullLoad](softmax_v2_ara_full_load.md) |
| ARA-Recompute | 三维布局，R 分块重读 | [ARA-Recompute](softmax_v2_ara_recompute.md) |
| ARA-Online | 跨块维护 running max/sum | [ARA-Online](softmax_v2_ara_online.md) |

AR/ARA 表示算法布局和切分方式，设备实现以 C API 完成统计、指数、归约和归一化，不调用高阶整算子接口。

## 设备接口与依赖

使用 `c_api/asc_simd.h`、Host/Device 共用的 TilingData 和工程内的算法辅助函数。输入输出以 `__gm__` 指针传入，UB 以独占的 `__ubuf__` 区间承载；入口根据实际构建契约组织。算法对象若采用类封装，只保存指针、偏移、shape 和事件，不要求管线或张量对象。

1. Host 按 shape、dtype 和可用 UB 预算选路径，写入行数、行距、tile 长度及尾块。
2. 入口执行 `asc_init()`，按核划分处理范围；空范围直接结束。
3. 用 `asc_copy_gm2ub_align` 搬入，按各区间的实际消费者设置 `asc_sync_notify` / `asc_sync_wait`。
4. VF 内以 `asc_loadalign*`、`asc_update_mask_b*`、`asc_reduce_max`、`asc_exp`、`asc_reduce_sum`、除法及 `asc_storealign*` 实现稳定归一化；全行统计量完成后再输出。
5. 用 `asc_copy_ub2gm_align` 写回真实字节数，写回完成后才允许复用存储，结束前排空事件。

上述 API 为导航，具体重载、mask 和转换方式以目标 SDK 为准。FP16/BF16 在 FP32 域累积，输出转换核对舍入、饱和及 Pack/Unpack 布局。在线路径更新 max 时必须同步缩放历史 sum。

## 构建与验证

按 [C API 实施契约](../../common/c_api_implementation.md) 和 [构建契约](../../common/template_usage.md) 核对 VF 可见域、入口与真实 flags。C API 转换按目标重载配置，不引入旧命名空间或 trait。Host 使用 aclrt 运行时申请 GM、上传输入、launch、同步并下载输出。

逐路径验证多个 dtype、全行/分块临界容量、非对齐行距、尾行、极值和特殊值；容差来自目标规格或指定验证工具。历史路径收益不能替代当前目标实现的精度和性能实测。
