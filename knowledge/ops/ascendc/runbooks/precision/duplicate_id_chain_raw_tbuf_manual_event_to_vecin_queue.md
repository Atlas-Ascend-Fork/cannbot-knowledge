---
type: Runbook
title: 重复id链累加错：共享TBuf手工同步→专用VECIN队列
description: 同一 id 多 token 的组内累加用 raw TBuf + 固定 HardEvent ID 手工同步时结果错；改为专用 depth-1
  VECIN TQue 后逐位一致。
tags:
- task.debugging
- topic.precision
- topic.data_movement
- topic.architecture
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-12T01:50:39Z'
platforms:
- 310b
---

# 重复id链累加错：共享TBuf手工同步→专用VECIN队列

## 现象

算子 EmbeddingWithInitialLayernormBackward 的 kernel 按 id 分组：每个组由组代表 token 写出该 id 的 bf16 行，组内其余 token 按升序逐个从 GM 重载 `grad_output` 行、转 fp32、乘 `norm_weight`/`rstd` 后累加。修复前该链路把"重载"写在一块与主循环共用的 raw `TBuf` 上，用手写事件同步：

```cpp
SetFlag<HardEvent::V_MTE2>(1);
WaitFlag<HardEvent::V_MTE2>(1);
DataCopy(cgo, goG_[static_cast<uint64_t>(j) * H_ + off_], cnt_);
SetFlag<HardEvent::MTE2_V>(1);
WaitFlag<HardEvent::MTE2_V>(1);
Cast(cf, cgo, RoundMode::CAST_NONE, cnt_);
```

设备预校验的结果是**只有重复 id 用例错**：

```
T1:        rows_bit_equal=True  max_abs=0.000e+00  norm_bit_equal=True zero_rows=4096==4096
T21_unique: rows_bit_equal=True max_abs=0.000e+00  norm_bit_equal=True zero_rows=86016==86016
T8_dup:    rows_bit_equal=False max_abs=1.584e+01 norm_bit_equal=True zero_rows=12288==12288
T64_dupheavy: rows_bit_equal=False max_abs=1.225e+01 norm_bit_equal=True zero_rows=4096==4096
PREVALIDATE FAIL
```

也就是说：唯一 id 与 T=1 逐位一致，`grad_norm` 全程逐位一致，非零行数与 golden 一致（没有串行写），错的只是"重复 id 组的整行值"——误差量级相当于漏掉/多算了一个组内成员。CPU golden 的重复 id 累加顺序已单独验证为升序顺序累加（见语义卡）。

## 适用场景

- 工程形态：AscendC MemBase kernel，主循环用 `TQue` 双缓冲流水，但某段"额外重载"用裸 `TBuf` + 手工 `SetFlag/WaitFlag`。
- 平台：310B（Ascend310B1，dav-m300 / DAV_3002），CANN 8.5.1。
- 粒度：kernel 内单条重载链路的同步/缓冲管理；适用于 gather/scatter/index_add 类"组内多行累加"、"同一行被多次读"的循环体。
- 路线优先级：`recommended_fastpath` = 专用 depth-1 `TQue<QuePosition::VECIN,1>`（框架负责 MTE2↔V 与缓冲复用）；`safety_fallback` = 裸 `TBuf` + 明确且不与框架冲突的事件 ID + 每次复用前屏障；`banned` = 与框架托管队列共用同一块 TBuf 同时手工发事件。
- 不适用：链内只重载一次（depth-1 足够）；若一次要并行多个重载，需要更大 depth 并重新评估 UB 预算。

## 根因

组内成员重载与主循环共用了一块手工同步的 raw `TBuf`（固定 HardEvent ID），在同一个 kernel 里又存在 TQue 托管缓冲时，这条手工 MTE2→V 依赖不可靠，重复 id 组因此把"尚未就绪/已被复用"的缓冲当成组员数据累加；改为专用 depth-1 VECIN 队列、让框架负责排序与复用后，同一批用例逐位一致。

推导：`Cast(cf, cgo, ...)` 读 `cgo` 依赖 MTE2 搬运完成；唯一 id 与 T=1 时该循环体不执行（无重载），所以全对；一旦组内成员 >1，链路执行，误差恰好是"成员项错/漏"的量级。改用 `q_cgo_.AllocTensor/EnQue/DeQue/FreeTensor` 后，MTE2→V 的依赖与缓冲复用由 TQue 维护，且 depth=1 保证 `DeQue` 一定返回刚压入的那块（不存在与其它队列的 FIFO 混淆），`Add` 之后才 `FreeTensor`，WAR 也成立。

## 解决配方

修复前（raw TBuf + 固定事件 ID）：

```cpp
int32_t j = nxtL.GetValue(t);
while (j >= 0) {
    const float rstd_j = rstdL.GetValue(j);
    SetFlag<HardEvent::V_MTE2>(1);
    WaitFlag<HardEvent::V_MTE2>(1);
    DataCopy(cgo, goG_[static_cast<uint64_t>(j) * H_ + off_], cnt_);
    SetFlag<HardEvent::MTE2_V>(1);
    WaitFlag<HardEvent::MTE2_V>(1);
    Cast(cf, cgo, RoundMode::CAST_NONE, cnt_);
    PipeBarrier<PIPE_V>();
    Mul(cf, cf, nwL, cnt_);
    PipeBarrier<PIPE_V>();
    Muls(cf, cf, rstd_j, cnt_);
    PipeBarrier<PIPE_V>();
    Add(gh, gh, cf, cnt_);
    PipeBarrier<PIPE_V>();
    j = nxtL.GetValue(j);
}
```

修复后（专用 depth-1 VECIN 队列）：

```cpp
// 声明与初始化
TQue<QuePosition::VECIN, 1> q_cgo_;
...
pipe_.InitBuffer(q_cgo_, 1, ELB_H_MAX * static_cast<uint32_t>(sizeof(bfloat16_t)));
...
int32_t j = nxtL.GetValue(t);
while (j >= 0) {
    const float rstd_j = rstdL.GetValue(j);
    // chain member reload through a dedicated depth-1 VECIN
    // queue (unambiguous FIFO; framework handles MTE2<->V)
    LocalTensor<bfloat16_t> cl = q_cgo_.AllocTensor<bfloat16_t>();
    DataCopy(cl, goG_[static_cast<uint64_t>(j) * H_ + off_], cnt_);
    q_cgo_.EnQue(cl);
    LocalTensor<bfloat16_t> cg = q_cgo_.DeQue<bfloat16_t>();
    Cast(cf, cg, RoundMode::CAST_NONE, cnt_);
    PipeBarrier<PIPE_V>();
    Mul(cf, cf, nwL, cnt_);
    PipeBarrier<PIPE_V>();
    Muls(cf, cf, rstd_j, cnt_);
    PipeBarrier<PIPE_V>();
    Add(gh, gh, cf, cnt_);
    PipeBarrier<PIPE_V>();
    q_cgo_.FreeTensor(cg);   // 必须在 Add 之后
    j = nxtL.GetValue(j);
}
```

## 设计决策

- 不把链重载塞进主 `q_go_`（depth 2）：主队列里还有下一个 token 的预取 tensor，`DeQue` 是 FIFO，会先返回预取那块而不是刚入队的链拷贝（见误诊）。
- 专用队列 depth 取 1：链是串行的（一个成员算完再取下一个），depth>1 只多占 UB。
- `FreeTensor` 放在 `Add` 之后而不是 `Cast` 之后：`Cast` 之后 `cg` 已无用，但保守地等到本成员彻底消费完，避免复用窗口与后续 `Cast` 重叠。
- 保留 `PipeBarrier<PIPE_V>`：链内都是向量 op，依赖同流水顺序，但 `Cast/Mul/Muls/Add` 的目标重名，显式屏障更稳。

## 系统信息

- 平台 310B / Ascend310B1 / dav-m300，CANN 8.5.1；`TQue`/`TBuf` 来自 CANN 8.5.1 `tikcpp/tikcfw`。
- 编译：`ascendc_library` + `cmake --build -j4`；UB 预算按该平台可用量核算（链队列额外 16KB 级）。
- 运行：`dev_prevalidate.py` 在设备锁内跑小规模逐位对比（T1/T2/T3/T8/T21/T64 六组）。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- 修复前：T8_dup / T64_dupheavy `rows_bit_equal=False`，grad_embed 行最大绝对差 ~1e1 量级；同期 `norm_bit_equal=True`、非零行计数一致，把缺陷限定在组内链路。来源平台：310b；证据等级：tool_observed
- 修复后：T1/T2_dup/T3_dup/T8_dup/T21_unique/T64_dupheavy 全部 `rows_bit_equal=True`、`norm_bit_equal=True`、`zero_rows` 与 golden 相等，PREVALIDATE PASS。来源平台：310b；证据等级：tool_observed
- 同一二进制上全量回归 75/75 PASS（含 57 个 JSON 例与重复 id 边界例）。来源平台：310b；证据等级：tool_observed

## 失效边界

- 未决项：**把"手工 HardEvent ID 与 TQue 框架事件冲突"追到实现层**（`freeBufEvtID` 的分配策略在头文件中未完全展开，本卡只做到行为级闭环）。
- 若链内需要同时预取两个成员，depth=1 会退化为串行；性能敏感时应改 depth 并保持"DeQue 只对应本队列"的约束。
- 该修法依赖 `TQue` 的 depth-1 FIFO 语义；若上层封装另加队列复用，需要重新验证。
- 组内成员数很大时，链是串行重载，时延随组大小线性增长（正确性无影响）。

## 坏实践

- 在同一个 kernel 里混用"框架托管队列"和"裸 TBuf + 固定事件 ID 手工同步"，且没有为手工事件 ID 做冲突分析。
- 用"唯一 id 用例通过"来证明累加路径没问题——唯一 id 时链循环体根本不执行，这个用例对该路径没有覆盖力。

## 误诊

- 中间方案曾把链重载改走主 `q_go_`（depth 2）：按 FIFO 语义 `DeQue` 会先返回下一个 token 的预取 tensor，等于把别的 token 当成组员；该版本未等到预校验结果就被专用队列方案替换（构建一度因残留 `b_cgo_` 引用失败）。
- 一度怀疑 K1 的 rep/nxt 表算错、甚至怀疑 CPU `index_add_` 的重复索引顺序与"升序顺序累加"不同；单独验证（组内升序累加与 CPU 结果 bit-equal）后排除。

