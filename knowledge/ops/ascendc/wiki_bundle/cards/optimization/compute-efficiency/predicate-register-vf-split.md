---
title: "RegBase VF 出现 Predicate 寄存器溢出时按条件拆分 VF"
summary: "在 DAV_3510 上，单个 VF 同时承载过多条件分支或长生命周期掩码会触发异常 preg spill/reload 拖慢向量流水；按运行期不变量或条件模式将大 VF 拆为两个职责单一的小 VF，可有效降低活跃寄存器峰值。"
use_when:
  - "Ascend 950 反汇编或仿真 trace 显示 VF 内出现异常的 preg 或向量寄存器 spill 与 reload"
  - "单个 VF 混杂多个运行期固定的可选分支或掩码路径，导致编译期寄存器分配紧张"
platforms: [950]
exec_model: [regbase]
scope: [kernel]
tags: [domain/compute-regbase, mechanism/register-residency, mechanism/vf-context]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/vec-12-preg-split.md"
---

# RegBase VF 出现 Predicate 寄存器溢出时按条件拆分 VF

## 适用条件

- **适用代际**：arch35（A5 / DAV_3510）独占；该做法依赖 RegBase / Reg C API / VF，不用于 arch22 实现。
- **适用 bound**：VEC / 无 bound

trace 中可确认 spill/reload，或编译产物表明寄存器压力使热循环停顿时考虑拆分。不从 C++ 双寄存器 trait 的寄存器计数推导 C API 实际占用，也不因 load 支持 int64 就宣称所有算术支持 int64。

## 要点

### 机理与适用逻辑

按实际运行条件选择功能等价但活跃值更少的 VF，缩短寄存器 live range；最终以编译产物和真机 trace 判断，不依赖未提供等价 C 类型的旧 trait。

### 实施改法

Kernel 在 VF 外按条件选择两个已定义的 `__simd_vf__` 入口，分别通过 `asc_vf_call` 调用；两者要对选中形状满足完全相同的算子语义。没有完整实现时只给设计方案，不保留 `VF_small(...)` 之类伪可编译入口。来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/vf_call/asc_vf_call.md`。

### 实施核对清单

1. 在目标芯片与 CANN 版本上通过接口查询确认所选 C API 的原型、对齐要求与同步约束，不跨代际套用 RegBase/VF 写法。
2. 保持 Host Tiling 侧的缓冲容量预算、对齐粒度、循环次数与 Device Kernel 侧消费逻辑严格一致，防止单侧改动引发越界或性能回退。
3. 每次只改变单一优化变量，保留基线对照输入与精度校验记录，便于在收益不达预期时快速回滚。

## 验证与边界

### 观测与验收

msprof / 仿真 trace：**验收必须回图看 preg spill/reload 是否消失**，不能只数源码寄存器个数（int64 的 ×2 占用看不出）。**待实测**（预期：spill/reload 消失后计算流连续、`aiv_time` 下降）。

### 停止规则与边界

- **验收看 trace 的 spill/reload 是否消失**，不能只数源码寄存器个数。
- 拆分维度要保证两路**功能等价**；选错维度（活跃寄存器没真正减少）会两路都仍溢出。
- 拆分引入分支/代码膨胀，收益不抵成本时换维度或改用其他降 preg 手段（复用寄存器、缩短活跃区间）。

## 来源与关联

- 原始技术参考：[`vec-12-preg-split.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/vec-12-preg-split.md)（自单核流水优化技术库沉淀为独立知识卡，CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](regbase-dual-dispatch-limits.md)。
