---
title: "递推循环改用地址后递增触发 507035 的基址核对与分层回退"
summary: "向量循环改用指针推进后出现异步 507035 设备异常时，先固定首错日志与装载库，按块槽步列出指针访问范围表，并逐层恢复按步重算基址以隔离越界根因。"
use_when:
  - "短尾输入刚跨过时间分块边界，AIV 设备侧即上报 507035 异步异常"
  - "向量内循环工作正常，但把指针后递增推进移到外层时间步循环后设备执行失败"
  - "异常 PC 落在标量加载指令（如 LD_IO.b64），无法直接对应源代码中的向量访存语句"
platforms: [950]
exec_model: [regbase, simd]
scope: [kernel]
tags: [domain/memory-layout, symptom/device-error, mechanism/async-fault-surfacing, mechanism/address-space, technique/bisect, error/507035]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/7df2a5ca2b0b55cbf8249ef9ffd99d40b4718af8/reference/kimi-delta-attention-optimization-2026.md"
---

# 递推循环改用地址后递增触发 507035 的基址核对与分层回退

## 适用条件

适用于 Ascend 950（DAV_3510）上按时间步更新递推状态、在多层循环中推进片上 UB 或 GM 指针的 SIMD/RegBase 向量核函数。在 Ascend950PR_9589、CANN 9.3.0 实测实验中复现过该故障；由于 `507035` 可对应多类设备错误，定位前须先确认引入差异的精确代码改动。

## 要点

1. **先固定第一次异常的完整证据**：保留同一次故障的设备号、执行流、首个失败输入、核函数符号、实际加载的共享库摘要与 plog 首错时间戳。对照同一份二进制产物反汇编，明确异步上报机制下“异常 PC 停驻位置”与“实际越界指令发起位置”分离的特点，核对所属核类型、代码段装载基址及异常 PC 前后的搬运与地址计算窗口，切勿把附近加载指令直接等同于首错指令。
2. **为每个推进指针建立完整地址窗口表**：按块号、双缓冲槽位、时间步与行组逐项列出初始偏移、单次访问起止范围、每次步进增量与循环退出偏移，分别标注元素数与字节数。用最短跨块合法输入手工推演第一步、最后一步与换槽后的第一步，重点排查：
   - 相邻时间步的读写起点是否错位；
   - 尾块缩短、向量掩码截断或循环展开是否使实际指针递增步长偏离下一轮所需行距；
   - 指针访问上界是否超出当前已分配缓冲容量或仍在被前序流水消费的槽位。
3. **按循环层次做单变量回退隔离**：保留已被验证安全的内层组内后递增，先仅把外层时间步起点恢复为按步显式重算基址，随后分别隔离读指针与写指针。每轮复测固定输入、编译选项与同步事件顺序，在独立进程确认设备状态清洁后执行，先消除越界根因再重新评估循环展开与流水调度。

## 验证与边界

在 FP16、1 批、33 步、3 头、32×48 且开启归一化的边界用例上观测到 AIV `507035`、`core_error 340`（相对地址候选 `0xb98` 对应 `LD_IO.b64`）。实际工程收口时保留了组内后递增并舍弃整步指针推进，故障消除。不同布局与分块参数下须重新按地址窗口表逐项核算，不能把单次反汇编窗口外推为通用结论。

## 来源与关联

- 来源文档：`kimi-delta-attention-optimization-2026.md`（https://gitcode.com/ascendc-agent/workbench/blob/7df2a5ca2b0b55cbf8249ef9ffd99d40b4718af8/reference/kimi-delta-attention-optimization-2026.md）。
- Host 侧 Runtime 故障证据纪律参考 `cannbot-knowledge` 卡片 `knowledge/ops/ascendc/debugging/runtime/evidence_discipline_and_error_routing.md`。
- 跨循环双缓冲槽位所有权与事件配对见 [融合算子 Online Softmax UB 状态跨循环常驻与双缓冲流水优化](../../optimization/pipeline/op-reduce-state-residency.md)。
