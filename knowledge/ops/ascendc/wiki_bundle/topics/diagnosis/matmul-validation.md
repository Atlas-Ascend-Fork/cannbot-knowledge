# MatMul 路线证据与验证

## 独立 MatMul 与融合算子内嵌 MatMul

独立 MatMul 与融合算子中由源码、伪代码或 profiling 确认的 `mm`/`matmul`/`mmad` 单元，均独立完成 Tiling 基线，记录 `mm_route`、`mm_shape`、`mm_layout`、`M/N/K`、dtype、流水与证据路径。arch35 的模型、基本块约束与参考实现见 优化范式查询（`skill:asc-harness-query-find-wikis`） 返回的 MatMul 实现指南。

候选路线按以下顺序评估：

1. 评估基于 C API 的 Cube 流水：显式规划 L1、L0A/L0B/L0C 地址与容量，分别标注 `__ca__/__cb__/__cc__` 等地址空间。核对 `asc_copy_l12l0a`/`asc_copy_l12l0b`、`asc_mmad` 的维度、累加与 `unitflag`，以及 `asc_copy_l0c2gm` 的布局和同步要求。
2. 根据瓶颈调整 L1/L0 分块、ping-pong、`k-tail` 和事件配对。核对搬运、Cube、Fixpipe 的生产者/消费者依赖及 `MTE1/MTE2/MTE3` 事件配对，记录容量、对齐或指令能力导致的不可行条件。接口选择见 [C API 参考](c-api-reference.md)。
3. 对每个单元交付同 case 的功能与性能验证，或按 shape、dtype、布局、资源及同步约束记录不可行证据。单个模板或 launch 模型的失败仅适用于对应路径。证据不足时安排有界探针并报告缺口。按低阶 C API 路线完成核验。
4. AIV 替换是独立的计算引擎替换路线；进入候选前，需要 Cube C API 与 AIV C API 在同 case、同环境、同协议下的实测对照。低 MAC 利用率、较小 `K` 或“外层是融合 backward”不是充分证据。实测仍遵循本技能的用户授权门禁。

“Cube C API 流水”与“把 MM 改成 AIV 小算子组合”必须使用不同的 `route_id` 和收益假设；`register-resident-vector-chain` 只用于已确认的向量计算链，不得用来证明 MM 应迁移到 AIV。
