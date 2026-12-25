# Scalar Bound / 小 case 诊断页

> 通用诊断适用于 arch22 / arch35，具体指标与卡片按目标能力选用；RegBase / Reg C API / VF / RVEC 相关内容仅适用于 arch35（A5），示例阈值不作为跨代默认值。


> 本页只做**诊断**；优化手段见技术卡片 [techniques/scalar-01-scalar-bound.md](index.md)。采集与指标口径见 `metrics.md`。

## 判定条件

- 总计算量极小（如 element count < 阈值）
- Scalar 指令占比高，Vector/Cube 单元空闲
- 指令发射率低，IPC 偏低
- **tile 数巨大、每 tile 计算量小**：每 tile 的固定开销（按方向选择补齐搬运 C API/Broadcast/生产者完成通知/launch 等）摊不开 → `scalar_ratio` 高、发射 bound，**甚至慢于更粗粒度的基线**（典型：小 shape 广播每 tile 只含一个小平面、`totalTiles` 上万）

## 仿真图分析要点

- 定位 Scalar 指令占比较大的时间窗口
- 识别 Scalar 与 Vector 间不必要的同步等待

## 优化手段（详见技术卡片库 `techniques/`）

| 诊断特征 | 首选卡片 |
| --- | --- |
| 冗余 scalar / 小循环 / 减循环轴 / 去封装开销 | [scalar-01-scalar-bound](index.md) |
| 标量 round-trip（标量读写、V_S/S_V 同步） | [vec-04-scalar-roundtrip-vectorize](../../../cards/optimization/compute-efficiency/scalar-roundtrip-batch-vectorize.md) |
| 外层 for 在 VF 外反复启停 / setup 重复 | [vec-09-loop-sink-into-vf](../../../cards/optimization/pipeline/loop-sink-inside-vf.md) |
| 小定长循环 | [vec-10-small-loop-unroll](../../../cards/optimization/compute-efficiency/small-const-loop-full-unroll.md) |
| **Cube 分块参数预计算**（C API kernel 重复解析分块描述或计算不变量，导致 aic_scalar 开销偏高） | 见下方「Cube 分块参数预计算」 |

### Cube 分块参数预计算（Scalar Bound 专项）

**适用条件**：
1. Kernel 使用 Cube C API，存在重复的分块参数解析、地址偏移或循环边界计算；
2. Scalar 开销值得优化，例如 `aic_scalar_ratio ≥ 0.15` 时可作为候选方向；该阈值不单独证明总耗时由 Scalar 主导，也不要求 Scalar 占比高于 MTE2；
3. 能确认参数的有效范围：固定 shape 或分桶内恒定的参数可编译期计算，动态 shape 的循环不变量可在 Host 或循环外预计算。

**手段**：预计算分块次数、固定 stride 和可复用地址偏移，合并重复的 tiling 字段读取。仅对确实恒定的参数做 `constexpr` 或静态特化；实际 `M/N/K`、尾块长度、mask、累加首尾轮及访问范围仍按当前输入计算。取上界时分别保存容量上界与有效尺寸，不能按上界执行越界搬运或计算。

**实施参考**：`asc-harness-query-find-wikis` 的 matmul 族优化指南；接口与类型约束见 [C API 参考](../c-api-reference.md)。

**验证**：按完整调用的 msprof Task Duration 与 Scalar 分段核验收益，覆盖动态尺寸、尾块和精度；shape 能否固化未明确时，先给条件式建议。

## Tiling 修正建议

- 适当增大单次处理粒度，减少循环次数
- 考虑与其他 kernel 融合以减少 launch 开销
- **每 tile 打包多 batch**：小 tile 过多致固定开销 bound 时，一个 tile 装多个 batch（`batchPerTile = elemNum/plane`）、整块一次计算/搬运，把 `totalTiles` 降一个量级（准入 `plane % 对齐 == 0`，非对齐回落）。
