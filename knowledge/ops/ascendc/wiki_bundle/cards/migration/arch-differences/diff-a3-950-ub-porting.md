---
title: A3 迁 950 先算 UB 驻留量再动手：整幅常驻在 248KB 上不可行，先定流式切分轴
summary: A3 内核常把整块输入设为 UB 常驻，host 只用一句 assert 兜底；950 可用 UB 约 248KB（ub_size=253952），逐行移植在大 shape 上直接不可表示，这是可行性问题而非性能问题。移植前先找到驻留集表达式，代入目标基准的最大 case 与 ub_size 比较，超了就先定流式切分轴再写 kernel。实测把驻留从整幅降到一个输出行触及的两行输入，峰值 UB 约 64.5KB。
use_when:
  - A3 源码里有 CopyGmToUbExact 这类整幅输入搬进 UB 的调用，host 侧只有 assert ub <= 192*1024 一类兜底
  - 移植后大 shape 用例还没跑性能就先撞容量，怀疑是 UB 放不下
  - 要决定整个算子按哪种方式移植，不知道先看算法还是先看驻留量
platforms: [950]
exec_model: []
scope: [host, kernel]
tags: [domain/migration, domain/memory-layout, mechanism/ub-capacity, mechanism/platform-capability, api/CopyGmToUbExact]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/cross_gen_migration_guide/a3_to_a5_ub_residency_is_the_port_decision.md
---

# A3 迁 950 先算 UB 驻留量再动手：整幅常驻在 248KB 上不可行，先定流式切分轴

## 适用条件

- 把 A3（arch22）kernel 移植到 Ascend 950，kernel 存在整块输入 UB 常驻的写法（驻留量随 shape 增长，如 `h*w*c` 或 `m*n`）。判断在写 kernel 之前就能完成，不需要上板。
- 950 可用 UB 取自平台配置 `ub_size=253952`（约 248KB）；实测数字来自单个算子 crop_and_resize（含 bilinear 与 nearest 插值）在固定 50 例基准上的观测。
- 本卡不给出普适容量阈值；换一个算子要重新按同样的顺序计算。已有算子按重写层级实施的清单见关联卡片。

## 要点

**先看 A3 源码里的驻留集表达式。** 常见形态是整幅输入常驻：kernel 入口一条 `CopyGmToUbExact(imgF, xIn[n*hwc], hwc)` 把整幅搬进 UB，host 侧只用 `assert ub <= 192*1024` 兜底。这个表达式就是驻留集；找不到显式表达式时，按 InitBuffer 与 DataCopy 的规模推。

**代入目标基准的最大 case，和 950 的 ub_size 比。** 实测例子：图像缩放算子的驻留集是 `h*w*c`，50 例基准里最大到 12,582,912（1x2048x2048x3，约 50MB），17/50 例超过 A3 那条 assert 的边界，更远超 950 的 248KB。结论写得很清楚：逐行移植在这个基准上根本不可表示，先撞的是可行性，不是性能。

**超了就先定流式切分轴，再写 kernel。** 不要先写一版看看。切分轴的选择依据是输出元素实际触及的输入范围：图像缩放类每个输出行只触及至多两行输入（bilinear 要上下两行，nearest 只要一行），驻留从 `O(h*w*c)` 降到 `O(w*c)`。用 2 槽行缓存实现，键为绝对行号，跨 batch 失效。这版实测峰值 UB 约 64.5KB，约为 248KB 上限的 26%。

**流式化顺带解决性能来源。** 参考实现会把整块中间量物化（同一最大 case 物化约 3.2GB），流式 kernel 只读真正需要的行。该 case 相对参考实测约 113 倍，整体 50 例逐例几何均值约 45.5 倍；参考腿是 PyTorch/torch_npu 的模型实现而非 CANN 融合算子，读这些倍数时必须带这个限定。

**判断顺序固定成三步。** 找驻留集表达式；代入最大 case 与 `ub_size` 比较；超过就先设计流式切分（或升级为重写层级），再动手。可迁移的是这个顺序本身，不是任何具体数字。

## 验证与边界

- 驻留集判据的完整闭环（判表达式、改流式、复测峰值）只在图像缩放这一个算子的 50 例固定基准上完成；阈值没有在其他 A3 算子上复现，不作为跨算子常数。
- 来源自行标注其内容包含推断成分、公开出处待补；`ub_size=253952` 来自平台配置，248KB 的表述按此换算，其他型号的 950 变体用前先查平台配置。
- 峰值 UB 64.5KB、113 倍与 45.5 倍都是单算子单基准的实测，且性能倍数相对的是 PyTorch 参考而非 CANN 实现，换参考口径后倍数无意义。
- 驻留量判断发生在移植之前，与本仓其他 UB 预算卡互补：预算推导方法见 host 侧 UB 预算推导，超容量后的流式方案见[数据超过 UB 时经 GM 分趟流式](../../implementation/memory-layout/exceed-ub-gm-streaming.md)。
- 950 上还要给 SIMT DCache 预留 40KB，可用量比 ub_size 更小，见[迁 950 的 L1/L2 重写清单](regbase-port-rewrite-checklist.md)。

## 来源与关联

- 来源：a3_to_a5_ub_residency_is_the_port_decision.md（`ops/ascendc/guides/cross_gen_migration_guide/`），支持驻留集三步判据、流式行缓存改法与全部实测数字及其限定。
- 分级决策里 UB 放不下 SIMT 预留时升级处理的规则见[迁移分级决策树](porting-tier-decision-tree.md)。
- host 侧 UB 预算的推导与守卫方法见 [host 侧 UB 预算推导](../../implementation/memory-layout/host-ub-budget-derivation.md)。
