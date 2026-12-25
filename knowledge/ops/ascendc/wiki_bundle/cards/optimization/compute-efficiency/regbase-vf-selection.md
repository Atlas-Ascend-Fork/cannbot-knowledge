---
title: DAV_3510 上按数据流选择 RegBase 向量函数范例
summary: 向量热点即使没有现成 VF 调用，也可按公式匹配旋转、动态量化、寄存器链和归约范例。核对布局与前提后再决定是否采用，目录中的设计摘录需要在目标工程验证。
use_when:
  - RoPE rotary_pos_emb 前后半交换乘加 paired-segment-rotate
  - 量化 Cast Pack 用 shared-exponent-pack 还是 two-pass-amax-cast
  - RegBase VF 范例库怎样选短轴归约、整行驻留和在线最大值求和
platforms: [950]
exec_model: []
scope: [host, kernel]
tags: [domain/tiling, symptom/perf-regression, mechanism/register-residency, technique/probe]
status: stable
sources:
  - workbench@921c35da7028fe434b68eba1b4c360b1721ecab2:modules/skills/query/asc-harness-query-find-optimization-patterns/references/common/arch35/regbase/README.md
  - workbench@921c35da7028fe434b68eba1b4c360b1721ecab2:modules/skills/query/asc-harness-query-find-optimization-patterns/SKILL.md
---

# DAV_3510 上按数据流选择 RegBase 向量函数范例

## 适用条件

适用 Ascend 950 的 DAV_3510 向量计算、寄存器重排、归约和类型转换热点。先确定算子族与实际数据流，基线源码未出现 Reg 或 MicroAPI 也可以查候选。

## 要点

从随包 Wiki 的 `optimization/references/common/arch35/regbase/README.md` 进入，按 catalog.json 中的提示、布局和前提阅读对应分册。

1. 对旋转位置编码，公式中出现原向量乘余弦再加旋转后向量乘正弦，或前后半交换乘加时，读取 paired-segment-rotate 的说明和代码，逐项核对两段偏移、对齐与布局。不能因为已归到逐元素族就跳过。
2. 量化要先看缩放值怎样产生。共享指数、倒数、低比特打包在同一寄存器流水时优先查 shared-exponent-pack。同行先求绝对最大值或极值、再做动态缩放和转换时查 two-pass-amax-cast。外部静态缩放或仅有量化类型不能证明满足上述条件。
3. 对短归约轴查转置后沿伴生轴向量化，整行可驻留时查全载入，分块跨越片上容量时查在线最大值与求和。已在片上且向量计算主导的连续计算链可查 register-resident-vector-chain，避免中间结果反复写回片上缓冲。

## 验证与边界

七个条目的可用状态均为 reference_only。记录所选与被排除的条目及理由，新建 RegBase 算子通过 samples 读取真实工程，核对接口声明和构建契约，再在目标工程验证编译、精度和性能。

## 来源与关联

- README.md 记录各计算模式匹配条件和可用状态。
- SKILL.md 规定旋转与量化的选路顺序和证据要求。
- 参见[算子族选型](../tiling-and-dispatch/operator-family-routing.md)。
