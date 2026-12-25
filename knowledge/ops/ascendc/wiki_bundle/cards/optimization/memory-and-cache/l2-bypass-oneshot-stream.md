---
title: "一次性流式数据启用 L2 Bypass 避免污染热数据缓存"
summary: "仅在运行期可证明某块大权重或输入张量只被单次消费、后续无重读可能时，才配置 L2 bypass/evict 提示防止其挤占热数据 L2 命中；凡存在跨核或跨波次复用可能时严禁盲目绕过。"
use_when:
  - "流式大张量单次扫描后将频繁复用的热权重或激活挤出 L2，导致 L2 命中率明显下降"
  - "可在运行期由合法 shape 或调度谓词严格证明目标物理区间后续不再被重读"
platforms: [a2, a3, 950]
exec_model: [simd, regbase, cube]
scope: [kernel]
tags: [domain/memory-layout, domain/data-movement, mechanism/cache-thrashing, technique/evict-cache]
status: stable
sources:
  - "https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/mem-05-l2-bypass-one-shot.md"
---

# 一次性流式数据启用 L2 Bypass 避免污染热数据缓存

## 适用条件

- **适用代际**：通用方法（arch22 / arch35）；具体 API、指标和阈值按目标核验，示例或实测仅代表所标平台。
- **适用 bound**：访存 / Cache

- 大权重、scale 或输入块只被一个完整 problem/tile 消费一次，而热数据的 L2 命中受这些流式读挤压。
- 能在运行时由合法 shape/schedule 谓词证明“后续没有同一物理区域的读取”，而不是仅凭某个 benchmark case 猜测。
- Tensor 物理行跨度满足该 API 的 cache-line 对齐要求。

## 要点

### 机理与适用逻辑

流式一次性读填充 L2 会驱逐之后真正要复用的数据。对这样的读取设置 bypass，使数据不填入 L2；但若当前 problem 被拆成多个 M tile、多个 wave 或热点专家会被重复处理，L2 命中本身就是收益来源，bypass 会退化。

### 实施改法

DAV_3510 float 高维搬入示例，仅当 noLaterReuse 与 rowAligned 都已由真实调度/布局证明时启用 bypass。bytes>0，dst 至少预留向上补齐到 32B 的空间：

```cpp
asc_load_l2_cache_mode cacheMode = noLaterReuse && rowAligned
    ? asc_load_l2_cache_mode::NOTALLOC_KEEP
    : asc_load_l2_cache_mode::NORMAL_FIRST_VICTIM;
asc_copy_gm2ub_align(dst, src, 1, bytes, 0, 0, false, cacheMode, 0, 0);
```

这里不设置 tensor 级属性，也不把枚举追加到只接受三个参数的连续搬运重载。其它通路和架构按其原型选择；`NOTALLOC_KEEP` 不启用 L2 分配且保持已有 cache line 状态。来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/vector_datamove/asc_copy_gm2ub_align/asc_copy_gm2ub_align_arch_3510.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/defs/enum/asc_load_l2_cache_mode.md`。

## 验证与边界

### 观测与验收

比较 L2 命中、DDR 流量和 `aiv_time`，至少覆盖“完整一次性读取”与“拆成多 tile/wave”的两类 case。后者必须验证回退到 normal cache 后不退化。

### 停止规则与边界

- **没有可证明的无复用谓词就不能开 bypass**；禁止按 case ID、固定 shape 列表或一次 profiling 结果硬路由。
- 对齐按物理布局而非逻辑 shape 判断。950 历史样本以 128B cache line 校验，ND/NZ 与 scale 的 stride 分别检查；实际 API 以当前 CANN 头文件为准。
- 同一数据被后续 M tile、其他 wave、其他核或重算路径读取时保持 normal cache。
- 该手段优化 cache 污染，不会减少 GM 读字节；带宽本已饱和且无热数据被驱逐时通常无收益。

## 来源与关联

- 原始技术参考：[`mem-05-l2-bypass-one-shot.md`](https://gitcode.com/ascendc-agent/workbench/blob/9a65db69b98e07b0e5779209529c8c64ad46e0a3/modules/skills/optimize/asc-harness-optimize-diagnose-performance/references/single-core-pipeline/techniques/mem-05-l2-bypass-one-shot.md)（自单核流水优化技术库沉淀为独立知识卡，CANN Open Software License Agreement Version 2.0）。
- 相关知识卡：[关联主题](l2-cache-hints.md)。
