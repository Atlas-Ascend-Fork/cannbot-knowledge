---
title: baseK 上界要用 realize 后的 baseN 算，常量下界会放过超预算的 plan
summary: 权重流 GEMM 的 host tiling 用常量 MIN_STREAM_BASE_N（32）给 baseK 定上界，而某个遗留 plan realize 出 baseN=128，B 片段实际占 128x128x4=64KB，超过 L0B/2（910B2C 上 32KB 双缓冲预算），host 全过、设备侧 ACL 507015 硬崩。任何 bM·bK、bN·bK 预算式右端必须代入本 plan 实际块尺寸，baseN 与 capK 的校验放同一处按序执行。
use_when:
  - host 侧预算检查全部放行，跑到某个具体 plan 时设备直接硬崩，其余 plan 正常，形如 ACL 507015
  - 几十例 sweep 里只有一个 case 崩，像偶发单例
  - baseK 上界表达式里出现 MIN_STREAM_BASE_N 这类常量
  - baseN 在别处被调大，而 baseK 的上界不知道
platforms: [a2]
exec_model: [cube]
scope: [host]
tags: [domain/tiling, domain/compute-cube, symptom/device-error, symptom/crash, mechanism/ub-capacity, technique/guard-check, error/507015]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/discovered/f27_capk_l0b_ceiling_uses_min_stream_basen_910b2c.md
---

# baseK 上界要用 realize 后的 baseN 算，常量下界会放过超预算的 plan

## 适用条件

- host tiling 里给 baseK 或其他 L0 块尺寸写上界预算的算子，尤其权重流 GEMM、matmul、cv-mix 类；预算式中用常量代理某个维度的实际值时都适用。
- 实测在 Ascend910B2C（a2 系，单算子证据）；baseN*baseK*4 不超过 L0B/2 是同族硬约束，换平台先查本平台的 L0A/L0B 容量与双缓冲预算。
- 不覆盖 UB 容量推导与 workspace 声明问题，那些有各自的卡。

## 要点

**发作形态。** host 侧 tiling 全部放行，个别 plan 上设备侧 ACL 507015 硬崩：跑不起来，不是性能退化。绝大多数 plan 恰好 baseN 等于常量下界（本例 32），几十例 sweep 把它掩盖成“偶发单例崩溃”。

**根因：预算式用了常量代理，实际几何是别的值。** 原始写法：

```cpp
capK = min(l0aSize/2/(4*baseM), l0bSize/2/(4*MIN_STREAM_BASE_N), 512);
//                                 ^^^^^^^^^^^^^^^^^^ 常量（本例 = 32）
```

`MIN_STREAM_BASE_N` 是“至少要有多少列才能流水”的常量下界，capK 因此隐含假设 B 片段只有 32 列宽。本算子有一个遗留 plan realize 出 baseN = 128，B 片段实际占 128 * baseK * 4 字节；capK 被允许从 64 抬到 128，B 片段 128 x 128 x 4 = 65,536 B = 64 KB，超过 L0B/2（910B2C 上 32 KB，双缓冲预算）。

**规则。** 任何形如 bM·bK、bN·bK、bM·bN 的 L0 预算校验，右端必须代入本 plan realize 后的实际块尺寸，不允许用常量下界代替某一维的实际值。baseN 与 baseK 的预算校验放在同一处、按先后顺序执行：先定 baseN，再据它重算 capK；两地分写必然漂移（baseN 在别处被抬升而 capK 不知道）。

**复核方式。** 对每个改过的 plan 打印 `(baseM, baseN, baseK, baseM*baseK*4, baseN*baseK*4, L0A/2, L0B/2)`，断言两个字节量都不超过半区；并在全量用例上跑一次，单 case 冒烟会漏。同族硬约束：`baseN*baseK*4 <= L0B/2`，越过即全例 ACL 507015。

**同类错误。** “算过的几何与实际跑的几何不一致”这一类还包括调用了钳位接口却没读返回值、按钳位前的数值继续算预算的写法；两者症状相同，预算按一个几何算，设备按另一个几何执行。排查时把预算式里每个量与实际生效的几何逐一对账。

## 验证与边界

- 单算子实测（910B2C）：常量下界版本在 baseN=128 的遗留 plan 上 host 全过、设备 507015；改用 realize 后的 baseN 参与预算后恢复。逐 case 数据在原证据包，本卡未附。
- 几十例 sweep 漏检的前提是“绝大多数 plan 的 baseN 等于常量”，plan 分布不同时漏检概率不同；全量跑一次是必要而非充分条件。
- L0B/2 = 32 KB 是 910B2C 的双缓冲预算值，其他型号先查容量；公式里的 4 是每元素字节数（示例配置），其他 dtype 换成各自字节数。
- 设备侧报错与 host 侧信号之间没有更细的判别字段，靠打印对账定位。

## 来源与关联

- 来源：f27_capk_l0b_ceiling_uses_min_stream_basen_910b2c.md（`contrib/ascendc/optimizations/evolution_strategies/discovered/`），支持现象、预算式、规则与复核方式。
- host 侧 UB 预算的推导与余量见 [host 侧 UB 预算推导](../../implementation/memory-layout/host-ub-budget-derivation.md)。
- 崩溃后的 plog 定位流程见 [507035 向量核异常排查](err-507035-plog-triage.md)。
- 事件窗口与跨 launch 两类 507015 见 [L0A/L0B 事件窗口冲突](err-507015-l0ab-event-conflict.md)。
