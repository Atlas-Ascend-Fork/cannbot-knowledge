---
type: Runbook
title: m300 每行 V_S×MTE3 死锁 507014
description: dav-m300 上每行一次 set/wait<V_S> 标量交接与 VECOUT/MTE3 存储流交错，连续约 4 行后互锁，aicore
  看门狗以 507014 超时；用两阶段行调度并把每 block 行数压到 ≤4 规避。
tags:
- task.debugging
- task.migration
- topic.architecture
- topic.data_movement
status: stable
sources: []
created_at: '2026-12-11T00:00:00Z'
updated_at: '2026-12-14T07:04:05Z'
platforms:
- 310b
---

# m300 每行 V_S×MTE3 死锁 507014

## 现象

18_FusedAddRmsnorm 的 dav-m300（DAV_3002 / Ascend310B1）MemBase kernel 采用“每行 LoadRow → ReduceRow → ScaleStoreRow”的逐行循环。设备侧 pytest 在某个多行用例上不再前进：后台进程约 10 分钟后进程消失，运行时报

```
EE9999: rtDeviceSynchronizeWithTimeout execution failed, reason=aicore timeout
       wait for compute device to finish failed, runtime result = 507014
```

即 aicore 看门狗判定 kernel 永不结束并终止它。用 `timeout 240` 包住单用例复现时，命令以 `rc=124` 被杀，说明是 kernel hang 而非慢。随后在干净设备上做 blockDim 扫描：同一形状 `blockDim=16`（每 block 1 行）、`blockDim=8`（每 block 2 行）都能跑完，而 `blockDim=4`（每 block 4 行）确定性挂死。

进一步用 kernel 内 dbg 位做结构二分（同一挂死配置）：只跑装载+写出（跳过归约）PASS；只跑装载+归约（跳过写出）PASS；全量 HANG。更细的位：跳过 `ReduceSum` 本身、但保留手写的 `SetFlag/WaitFlag<HardEvent::V_S>` + `GetValue` 与写出同时在场 → HANG；改成只保留 `ReduceSum` 内部的 V_S 交接 + 写出 → 仍 HANG；全部跳过 → PASS。结论是“每行一次的 V_S 标量交接”与“每行一次的 VECOUT/MTE3 存储”同时在场即会互锁，与 H 大小无固定关系，而与 single block 连续处理的行数相关。

按“两阶段行调度”改写后，普通多行形状通过，但一个较小的 bf16 多行形状仍可复现 hang（`rc=124`，连续 3 次）。最终把每个 block 的行数硬性压到 ≤4（blockDim = max(4, ceil(B/4))，再 cap 到 B）后，全部用例恢复，最终全量 79 passed / 0 failed。

## 适用场景

- 工程形态：torch 扩展 raw-launch（`aclrtlaunch_<sym>` + `TORCH_LIBRARY_FRAGMENT`），kernel 内为 AscendC MemBase（TQue/TBuf）。
- API 路径：行级归约 `ReduceSum`（Level-2 count 形式）+ `GetValue` 标量交接 + `Cast/Add/Mul/Muls/Sqrt/Div` 逐元素；每行一次 VECOUT `DataCopy` 写回。
- 已验证平台：310B（Ascend310B1 / DAV_3002 / dav-m300）+ CANN 8.5.1；torch 2.9.0 / torch_npu 2.9.0。
- 粒度：kernel 内“每个 block 连续处理多行”的循环结构。
- 路线优先级：`safety_fallback`（两阶段调度 + 每 block 行数 ≤4 是可靠落地方案；它不是零成本，见 [性能代价卡](../performance/two_phase_errata_avoidance_midscale_regression.md)）。
- 不适用：A2/A3（DAV_2201）、310P（DAV_2002）不得平移本结论；纯单行 kernel（每 block 恰好 1 行）不受影响。

## 根因

在 3002 上，每行执行一次 `set/wait<HardEvent::V_S>` 标量交接（无论是 `ReduceSum` 内部实现还是手写）会与每行 VECOUT/MTE3 存储流水交错，同一 block 连续处理约 4 行后两条流水互锁，aicore 看门狗以 507014 超时终止 kernel。

机制推导：`V_S` 只表达“V 侧数据对 S 侧可见”，并不建立与 MTE3 存储队列之间的顺序；逐行 `SetFlag/WaitFlag` 与 `out_q_` 的 `DataCopy` 跨行持续在飞，循环里没有任何跨行屏障把二者排空。行数累积到一定深度后，S 侧等待的 V_S 标志其生产指令被已占满的 VECOUT 队列阻塞，形成等待环。把归约相位与写出相位拆成两个互不混流的循环（相位 1 无任何 MTE3 流量）能显著缩小窗口，但仍是“程序序分离、流水动态交错”，残留时窗对短小行（小 H）更敏感；因此还要把每 block 行数压到 ≤4 作为边界护栏。锁死的确切微架构等待环未追到 ISA 层，见“失效边界”。

## 解决配方

修复前（逐行三步，每行都跨 V→S→V 并立即写出）：

```cpp
__aicore__ inline void Process() {
    if (my_rows_ == 0) return;
    for (uint32_t row = 0; row < my_rows_; ++row) {
        LoadRow(row);        // pass 1: xrow = f32(h) + f32(r)
        ReduceRow();         // rstd_ = 1 / sqrt(mean(xrow^2) + eps)
        ScaleStoreRow(row);  // pass 2: y = downcast((xrow * rstd_) * f32(w))
    }
}

// ReduceRow 内（修复前）：
event_t evVS = static_cast<event_t>(GetTPipePtr()->FetchEventID(HardEvent::V_S));
SetFlag<HardEvent::V_S>(evVS);
WaitFlag<HardEvent::V_S>(evVS);
rstd_ = rs.GetValue(0);
event_t evSV = static_cast<event_t>(GetTPipePtr()->FetchEventID(HardEvent::S_V));
SetFlag<HardEvent::S_V>(evSV);
WaitFlag<HardEvent::S_V>(evSV);
```

修复一：两阶段行调度（归约相位不混 MTE3；标量经 UB 数组交接，写出相位无事件对）：

```cpp
__aicore__ inline void Process() {
    if (my_rows_ == 0) return;
    LocalTensor<float> rstdArr = rstd_arr_buf_.Get<float>();
    for (uint32_t row = 0; row < my_rows_; ++row) {
        LoadRow(row);                 // xrow = f32(h) + f32(r)
        ReduceRow();                  // rstd_ = 1 / sqrt(mean(xrow^2)+eps)
        rstdArr.SetValue(row, rstd_);
    }
    for (uint32_t row = 0; row < my_rows_; ++row) {
        LoadRow(row);                 // reload the row (2nd GM read)
        ScaleStoreRow(row, rstdArr.GetValue(row));
    }
}

// ReduceRow 内：ReduceSum 内部已做 set/wait<V_S>+GetValue，dst[0] 返回时对 S 可见；
// 去掉手写 V_S/S_V 事件对，只保留标量读取。
rstd_ = rs.GetValue(0);
```

修复二（关键边界护栏）：在 host binding 里把每 block 行数压到 ≤4，用增大 blockDim 代替“大 rows_per”：

```cpp
uint32_t block_dim = ResolveBlockDim();          // 默认 4，可被 env 覆盖
const uint32_t min_bd = (rows + 3) / 4;          // ceil(B/4) -> rows_per <= 4
if (block_dim < min_bd) block_dim = min_bd;
if (block_dim > rows) block_dim = rows;          // 不产生空 block
```

效果：小 B（≤4）时每 block 1 行；随 B 增大每 block 行数升到 4 后固定为 4。行分片在 host 侧完成，正确性与 blockDim 无关，空闲 block 提前返回。

## 设计决策

- 采用“两阶段 + 每 block 行数 ≤4”的组合，而不是继续在逐行循环里调事件 id 或加 PipeBarrier：前者是结构性的（从源头让事件相位与 MTE3 相位不共存），后者无法证明能覆盖时序窗口。
- 行分片坚持 host 侧连续行切分（`rows_per = ceil(B/blockDim)`），kernel 只读 `GetBlockIdx()/GetBlockNum()`，空闲 block 立即返回；这样 blockDim 的取值只影响吞吐不影响对错。
- 代价明确：相位 1/2 各读一次 h/r（GM 读两次），且每行重复搬 weight；这在 launch 开销主导的小 shape 上可接受，但在中间规模多行 shape 上造成相对 ref 链的回归（见 [性能代价卡](../performance/two_phase_errata_avoidance_midscale_regression.md)）。

## 系统信息

- SoC：Ascend310B1（单设备 npu:0），NpuArch DAV_3002 / dav-m300，可用核数经 coreinfo 探针按 blockDim 1/2/4/8 验证为与 blockDim 一致。
- 工具链：CANN 8.5.1（pinned），bisheng 位于 `tools/bisheng_compiler/bin/`；`--cce-aicore-lang --cce-aicore-arch=dav-m300 -std=c++17`。
- 运行时：torch 2.9.0+cpu / torch_npu 2.9.0；远程编译机=设备机。
- 采集：msprof `--quick`（唯一性能脚本 `msprof_profile_run.sh`）。

## 验证信号

> 来源：2026-12-10~11 于 Ascend310B1（DAV_3002 / CANN 8.5.1）进行的算子跨代下移植开发会话的轨迹快照（证据等级沿用下文各条）；以下为本次会话中实测到的信号。

- `rtDeviceSynchronizeWithTimeout ... reason=aicore timeout ... runtime result = 507014`，进程随后消失。来源平台：310b；证据等级：tool_observed。
- `timeout 240` 包裹单用例复现时 `PROBE_EXIT=124`（只打印了通过用例，挂死用例无输出）。来源平台：310b；证据等级：tool_observed。
- blockDim 扫描：同形状 `blockDim=8`、`blockDim=16` 均打印 `OK ... max≈5e-7`，`blockDim=4` 挂死（`MATRIX_EXIT=124`）。来源平台：310b；证据等级：tool_observed。
- 结构二分：mode=2（装载+写出）`DONE in 0.04s`、mode=1（装载+归约）`DONE in 0.04s`、mode=3（全量）hang、mode=7（跳过 ReduceSum、保留手写 V_S）hang、mode=11（只保留 ReduceSum 内部 V_S）hang、mode=15（全跳过）PASS。来源平台：310b；证据等级：tool_observed。
- 仅两阶段修复后，小 H 多行 bf16 形状仍 `rc=124` 连续复现（3 次）。来源平台：310b；证据等级：tool_observed。
- 加“每 block ≤4 行”后，同一挂死形状在 `blockDim=5` 与 `blockDim=9` 均 `OK max=0.000e+00`。来源平台：310b；证据等级：tool_observed。
- 最终全量精度：`79 passed`、FAILED 计数为 0；`LOAD_AND_REGISTER_PASS verify_max_abs_err=0.000e+00`。来源平台：310b；证据等级：tool_observed。
- 最终源码核对：kernel 中已无 `FetchEventID/SetFlag/WaitFlag`；binding 中有 `min_bd = (rows + 3) / 4` 与 `if (block_dim < min_bd) block_dim = min_bd;`。来源平台：310b；证据等级：tool_observed。

## 失效边界

- 未决项（第一项即待追问题）：互锁的确切微架构等待环未追到 ISA/队列计数器层，当前结论是“每行 V_S 交接 × MTE3 存储 ≥约 4 行互锁”的行为级根因，需在 3002 上当机理层复现并定位到具体 pipe/queue。
- “每 block ≤4 行”是经验边界，不是从硬件规格推导出的硬上限：H 很小或很大、dtype 不同时时窗可能移动；本会话只验证了 4 行安全、5 行（两阶段后）可复现 hang。
- 两阶段调度把 h/r 从 GM 读两次，属于用带宽换正确性；对带宽敏感的规模会持续吃亏。
- 未在 Ascend310B2~B4 上复验；未在 310P/2201 上验证，禁止跨架构平移。
- 本结论基于 CANN 8.5.1 的 `ReduceSum` 内部实现分支；换 CANN 版本后内部是否仍带 V_S 交接需重新确认。

## 坏实践

- 把 in-tree `SetValue`（UB 写 → vector 读）场景的 `S_V` 事件对照抄到“标量寄存器直接作为 Muls 操作数”的路径上：冗余，且与 MTE3 存储流交错后死锁。
- 认为“两阶段分离”就足以彻底修复：实测两阶段后仍有可复现 hang，真正的护栏是每 block 行数上限。
- 只看 H/内存规模猜触发条件，忽略“每 block 连续行数”这个与 H 无关的变量；应先做 rows_per 维度的 blockDim 扫描。
- 把 `tee` 管道的退出码当成构建成功（曾出现编译失败但 `EXIT=0`），构建结论必须看真实 `BUILD_EXIT`。

## 误诊

- 初次挂死时设备 Health 显示 `memory over limit` 告警，且同机有并行的 foreign msprof 任务，一度把 hang 归因于“设备内存/并发争抢”。在设备恢复干净后于单进程、单用例上确定复现（且 blockDim=8/16 能过、blockDim=4 挂），才确认是自身 kernel 的确定性死锁，而非环境 collateral。

