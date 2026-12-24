---
type: Runbook
title: "dav-m200: vector-Cast output MUST feed DataCopy through a VECOUT TQue"
description: "dav-m200 上 VEC Cast 的输出必须经 VECOUT TQue 喂给 DataCopy——裸 TBuf+S_MTE3 flag 不定序，首 tile 垃圾（~50% 稳定特征）。"
tags: [task.debugging, topic.data_movement.data_copy, topic.implementation.synchronization, topic.compute.elementwise.type_conversion, topic.programming_model.execution_unit.vector]
status: stable
sources: []
created_at: "2026-09-15T16:00:00Z"
updated_at: "2026-12-11T10:59:06Z"
platforms: ["310p", "310b"]
aliases: ["OL-674"]
---

# dav-m200: vector-Cast output MUST feed DataCopy through a VECOUT TQue

`applies_to: soc=Ascend310P3 (dav-m200); cann=9.1.0; op_class=any kernel path feeding VEC Cast output into MTE3 DataCopy`
**OL-674 — dav-m200: vector-Cast output MUST feed DataCopy through a VECOUT TQue** — bare TBuf + SetFlag/WaitFlag(S_MTE3) does NOT order VEC-pipe Cast writes before an MTE3 DataCopy (first-tile-per-window garbage, stable ~50% signature). Correct idiom: outQue TQue<VECOUT,2> Alloc→Cast→EnQue→DeQue→DataCopy→Free; add V_S before scalar reads / S_V before VEC reads of scalar-written UB. Extends PB-74's cast whitelist with the pipe-ordering requirement. 21_Scatter ko-1 (case-by-case A/B). backend=ascendc.

## 310B (dav-m300) 补充实证 — 3002 裸 TBuf 复用与在飞 MTE3 的 WAR 竞态

### 现象

算子 `19_FusedResidualRmsNormBackward`（torch-extension raw-launch 形态，新建 MemBase kernel）在 310B 上做迁移精度验收。kernel 分两个 kernel：主 kernel 做行归约 + 逐 block 的 `[H]` fp32 grad_weight 部分和，第二个 1-block kernel（`frrb::FrrbGwReduceKernel`，位于 `kernel/fused_residual_rmsnorm_backward_kernel.h`）把这些部分和按 block 序串行相加后写 `grad_weight`。第二 kernel 的 tile 宽度是 `FRRB_TILE = 2048`，因此 H 超过一个 tile 时循环会走两轮以上。

全量 pytest（`test_precision.py`，在 `with_devlock.sh` 持设备锁下运行）结果是 **64/66**：只有两个最大 hidden 维的 JSON 用例失败，且**只有 `grad_weight` 失败，`grad_x` 的 `gx_matched` 恒为 1.0**。精度报告 JSON 里的原值：

```json
"id": "json-33",
"gx_matched": 1.0, "gx_max_abs": 0.5,
"gw_matched": 0.500244140625,
"gw_max_abs": 1926.2392578125, "gw_max_gold": 1870.3341064453125,
"gw_limit_scaled": 0.01, "gw_pass": false
```

```json
"id": "json-14",
"gx_matched": 1.0,
"gw_matched": 0.984375,
"gw_max_abs": 3656077.5, "gw_max_gold": 4877085.5,
"gw_limit_scaled": 18.604604721069336, "gw_pass": false
```

损坏区是 **tile 对齐**的：H 恰为两个 tile 时 `gw_matched` 正好 0.5（一个 2048 元素 tile 的列整段错），H 为四个 tile 时只有其中一个 tile 里随时间窗浮动的 1.56% 元素超差（0.984375）。出错代码状态是：第二 kernel 的 tile 循环末尾先做 `SetFlag/WaitFlag(HardEvent::V_MTE3)`、紧接着 `DataCopy(out_global_[off], acc, cur)`，而 `acc` 是跨 tile 复用的裸 `TBuf`。

### 适用场景

- 工程形态：torch-extension raw-launch（`ascendc_library` 静态库 + host `.so`），MemBase 纯向量 kernel，无 cube、无跨核同步。
- API 路径：`TBuf<QuePosition::VECCALC>` 作累加器 + `SetFlag/WaitFlag` + `DataCopy` 写 GM；替代路径是 `TQue<QuePosition::VECOUT>`。
- 已验证平台：310B（Ascend310B1 / dav-m300 / DAV_3002），CANN 8.5.1，编译机 = 设备机。
- 粒度：kernel 内部单个循环（第二归约 kernel 的 tile 循环 / 任何"裸 UB 累加器 + 异步 GM 写"的循环）。
- 路线优先级：`recommended_fastpath` = 经 `TQue<VECOUT>` 输出；`safety_fallback` = 在循环顶部显式等一次 MTE3 完成事件（`HardEvent::MTE3_V`/等价完成事件）。
- 不适用：累加缓冲本身就是 VECOUT 队列 tensor；或循环体里只有一次 GM 写（无 tile 循环）；或 H 不超过一个 tile。

### 根因

累加器是跨 tile 复用的裸 `TBuf`，而循环里只有"向量写完才允许 MTE3 读"这一个方向的同步，缺少"MTE3 读完才允许下一次向量写"的反向依赖，于是下一轮 tile 的向量写覆盖了上一轮仍在 MTE3 拷贝中的源缓冲。

推导：`SetFlag/WaitFlag(HardEvent::V_MTE3)` 放在 `DataCopy` 之前，只保证本轮对 `acc` 的向量写已经 retire、MTE3 可以开始读；它不产生"拷贝完成"的回执。下一轮 tile 开头 `Adds(acc, l0, 0.0f, cur)` / `Add(acc, acc, lb, cur)` 是对**同一 UB 地址**的向量写，与上一轮尚未完成的 MTE3 读构成 WAR。tile 数为 2 时唯一的重叠对就是 tile0 的拷贝与 tile1 的首次向量写，所以 tile0 的整段列（50%）作废；tile 数为 4 时只有与拷贝时间窗真正重叠的那一段被踩，故只坏一部分、且比例随运行时抖动。同一份代码里主 kernel 也用同样的手工 `V_MTE3` flag 写自己的部分和，但那是 phase1 末尾的单次写、不在循环里，因此没有 WAR —— 这也是"`grad_x` 全对、只有 `grad_weight` 错"的结构性原因。

### 解决配方

修改前（`kernel/fused_residual_rmsnorm_backward_kernel.h`，`FrRbGwReduceKernel::Process` 的 tile 循环尾部；`acc_` 为 `TBuf<QuePosition::VECCALC>`）：

```cpp
            event_t ev = static_cast<event_t>(GetTPipePtr()->FetchEventID(HardEvent::V_MTE3));
            SetFlag<HardEvent::V_MTE3>(ev);
            WaitFlag<HardEvent::V_MTE3>(ev);
            DataCopy(out_global_[off], acc, cur);
        }
```

修改后（同一函数；`Init` 里新增 `pipe_.InitBuffer(outq_, FRRB_QD, tile_ * sizeof(float));`，成员新增 `TQue<QuePosition::VECOUT, FRRB_QD> outq_;`）：

```cpp
            // Store through a VECOUT queue: the queue owns the MTE3 completion
            // event, so the next tile's vector writes into `acc` cannot race
            // this tile's still-in-flight GM store (WAR hazard on a raw TBuf).
            LocalTensor<float> ol = outq_.AllocTensor<float>();
            Adds(ol, acc, 0.0f, cur);
            outq_.EnQue(ol);
            ol = outq_.DeQue<float>();
            DataCopy(out_global_[off], ol, cur);
            outq_.FreeTensor(ol);
```

要点不是"多抄一份到另一个 buffer"，而是**拷贝源改由队列拥有**：VECOUT 队列的释放事件携带 MTE3 完成，`FRRB_QD = 2` 的双缓冲保证下一 tile 的向量工作落在另一块上，即使拷贝仍未完成也不会改写正在被读的地址。

### 设计决策

- 选队列而不是手工补一个反向事件：队列已经携带完成事件并自带双缓冲；手工做法需要在循环顶部再 `FetchEventID` + `Wait`，而本 bug 恰恰就是手工单向 flag 写错的那一类。
- tile 宽度仍取 2048：它约束了 `inq_`（深度 2）的 UB 占用并与写粒度对齐；WAR 消失后 tile 宽度不再受"拷贝窗口"限制。
- 确定性不变：仍是单 block 合并、按 block 序串行加，无原子、无 `SyncAll`/CrossCore；修复后连续多次调用 `grad_x`/`grad_weight` 逐位一致。
- 数值没有变差：修复后最差 `gw_matched` 为 0.99951，原失败用例回到 1.0。

### 系统信息

- SoC：Ascend310B1（dav-m300 / DAV_3002）；CANN 8.5.1（pinned）；编译与运行同机。
- 工程：`ascendc_library` 静态库 + host `.so`，`TORCH_LIBRARY_FRAGMENT(npu, m)` 注册 `fused_residual_rmsnorm_backward_m300`。
- 证据文件（远端运行目录）：`pytest_final.log`、`19_FusedResidualRmsNormBackward_precision_report.json`、`build_stage3.log`。

### 验证信号

1. 修复前：两个最大 hidden 维用例失败，`gw_matched = 0.500244140625` / `0.984375`，同一批用例 `gx_matched = 1.0`（来源平台：310b；证据等级：tool_observed）。
2. 修复后：全量 66/66 PASS，最差 `gw_matched = 0.99951171875`；两个原失败用例 `gw_matched = 1.0`，`gw_max_abs` 分别为 3.0（上限约 18.6）与 8.5e-4（上限 0.01）（来源平台：310b；证据等级：tool_observed）。
3. 失败用例的 `gw_max_abs` 从与 golden 同量级（1.9e3 vs golden 1.87e3）降到远小于其缩放容差（来源平台：310b；证据等级：tool_observed）。
4. 修复后重编译的 `.so` 在设备会话里 `LOAD_AND_REGISTER_PASS max_abs=0.000e+00/0.000e+00/1.907e-06`，`EXIT=0`（来源平台：310b；证据等级：tool_observed）。

### 失效边界

- 只在 310B / CANN 8.5.1 上观察；竞态是时序相关的，单次全绿不能证明不存在——4-tile 用例只坏了 1.56% 元素。
- 覆盖写的精确时刻没有插桩；定位依据是（a）代码里只有单向同步、（b）损坏区与 tile 边界严格对齐这两条。
- 主 kernel 的"单次"部分和写使用同样的手工 `V_MTE3` flag，本次论证它无 WAR（不在循环里），但没有做压力测试。
- 未决项：复现并追踪根因到机制层——用缩短拷贝或加宽 tile 的方式稳定触发该窗口，并采一次带 kernel_details 的 msprof 观察 MTE3 与 V 的交叠。
- 未覆盖：多 block 时第二 kernel 仍为 1 block，`nblocks_` 只影响累加次数，不改变竞态结论。

### 坏实践

- 把 `SetFlag/WaitFlag(HardEvent::V_MTE3)` 紧贴在 `DataCopy` 之前、并据此认为"按 tile 安全"：这一对只建立了本轮 V→MTE3 的写后读顺序，从不对下一轮建立 MTE3→V 的读后写顺序。
- 在 tile 循环里用裸 `TBuf` 充当累加器，同时把写 GM 做成异步的。

### 误诊

- 第一轮把 `grad_weight` 超差读成"累加舍入误差"或"某个 block 的部分和漏加"（报告里 `gw_max_abs` 与 `gw_max_gold` 同量级，看起来像幅度问题）。但 `gx` 全对、`gw_matched` 恰为 0.5、且损坏区正好是一个 2048 元素 tile 的列范围，这是别名（aliasing）签名而不是舍入签名。
