---
title: "RegBase VF 尾块统一递减 Mask 折入主循环替代独立尾块"
summary: "在 DAV_3510 的 RegBase VF 处理非整除 VL 长度时，不必复制整段计算体编写独立尾块循环，而是配合预算计数器与 asc_update_mask_b8/b16/b32/b64 逐拍递减，让主循环最后一拍自动窄化掩码收尾。"
use_when:
  - "Ascend 950 上 VF 为处理非整除 VL 余数而重复拷贝 load/compute/store 编写独立 tail 循环"
  - "尾块边界变量繁琐易错且额外指令体积增加指令缓存压力或引入尾块分支开销"
platforms: [950]
exec_model: [regbase]
scope: [kernel]
tags: [domain/compute-regbase, mechanism/repeat-mask, api/asc_update_mask_b32]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/vec-13-vf-tail-unified-mask.md"
---

# RegBase VF 尾块统一递减 Mask 折入主循环替代独立尾块

## 适用条件

- **适用代际**：arch35（A5 / DAV_3510）独占；该做法依赖 RegBase / Reg C API / VF，不用于 arch22 实现。
- **适用 bound**：VEC / Scalar

- VF 里对不整除 VL 的长度，用「`loopNum` 主循环 + 一到两个独立尾块循环」处理余数。
- 尾块循环把整段 load/compute/store 计算体**又抄一遍**（指令 cache 压力、维护易错），且尾块边界量（`tailNum/tailTwoVL/tailOneVL/tailLen`）计算繁琐、易越界。
- 一拍处理多个 VL 半区（如 interleave 一拍两个 VL）时尤为明显：尾块要区分"尾 > 1 VL"和"尾 ≤ 1 VL"两种。

## 要点

### 机理与适用逻辑

`asc_update_mask_b32(uint32_t&)` 每次消耗最多 64 个 float 通道并更新计数器。在同一循环顺序获取两份 mask，即可使最后一拍的第一/第二寄存器自动收窄，不计算 count=0 时会下溢的 loopCount−1。

### 实施改法

DAV_3510 float VF，src/dst 的布局与偏移一致，所有起点 32B 对齐。src 容量按每拍两个完整寄存器（128 个 float）向上预留，mask 只保护有效写回，不保护 full load。示例片段置于已定义 VF 中：

```cpp
uint32_t remaining = count;
for (uint32_t offset = 0; offset < count; offset += 128) {
    vector_bool firstMask = asc_update_mask_b32(remaining);
    vector_bool secondMask = asc_update_mask_b32(remaining);
    vector_float first;
    vector_float second;
    asc_loadalign(first, src + offset);
    asc_loadalign(second, src + offset + 64);
    asc_mul_scalar(first, first, scale, firstMask);
    asc_mul_scalar(second, second, scale, secondMask);
    asc_storealign(dst + offset, first, firstMask);
    asc_storealign(dst + offset + 64, second, secondMask);
}
```

supported_dtypes（示例）: `float`。来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/reg_compute/reg_mask/asc_update_mask.md`。

### 实施核对要点

统一 mask 方案要求在进入主循环前准确计算总有效元素计数，并在每拍末尾按当前向量宽度递减剩余元素数；调用 `asc_update_mask_b8/b16/b32/b64` 时必须与实际元素位宽一一对应，同时确保写回 GM 的尾块边界不会越过合法输出区间或覆盖相邻张量数据。

## 验证与边界

### 观测与验收

msprof `aiv_time` + I-Cache：计算体从 3 份收敛到 1 份，尾块无分支。**待实测**（预期：短向量 / 尾块占比高时，去重复计算体 + 省尾块标量分支收益明显）。

### 停止规则与边界

- 每个独立行重置 remaining，不能复用已耗尽的计数器。
- 同一个计数器不再手动扣减 64。
- 按两次完整 load 预留容量；最后第二份 mask 为空不代表可以越界 load。
- count=0 时不执行循环，不计算无符号下溢。

## 来源与关联

- 原始技术参考：[`vec-13-vf-tail-unified-mask.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/vec-13-vf-tail-unified-mask.md)（自单核流水优化技术库沉淀为独立知识卡，CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](../pipeline/loop-sink-inside-vf.md)。
