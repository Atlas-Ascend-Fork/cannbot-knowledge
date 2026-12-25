---
title: ST 假通过的三个掩盖形态：内部 sync 吞错、框架盖码、kernel 未写输出
summary: aclnn 执行段内多一次 aclrtSynchronizeStream 会把 stream 上的异步错误取走，测试侧 sync 返回成功，kernel 崩溃被记成用例通过；自建测试框架在 GetWorkspaceSize 成功时拿比对结果覆盖 execute 错误码；kernel 未写输出时表现为 poison 保持或读回恒定常量加冒烟全绿。判别靠对照重跑、逐返回码探针与输出签名。
use_when:
  - 删掉一段看似无关的 host 回读逻辑后 ST 通过数大幅下降，怀疑那段逻辑在帮忙
  - ST 用例批量失败，详情只有 sum_to_one、isnan mismatch 这类对比信息，没有任何错误码
  - 接口冒烟 9/9 全绿而数值 ST 全挂，读回值全是同一个常量如 -nan 或 -131008
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/verification, symptom/test-false-pass, symptom/device-error, mechanism/async-fault-surfacing, technique/probe, technique/ab-compare, api/aclrtSynchronizeStream, api/ACLNN_ERR_RUNTIME_ERROR, tool/acl, error/507035, error/361001]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/aclnn_internal_sync_false_pass.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/aclnn_st_masks_execute_error_code_probe.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/st_poison_red_baseline_unwritten_output_signature.md
---

# ST 假通过的三个掩盖形态：内部 sync 吞错、框架盖码、kernel 未写输出

## 适用条件

- aclnn 两段式自定义算子的自建 C++ ST 上板测试，覆盖三种掩盖形态：执行段内部含流同步或回读逻辑的接口、比对结果会覆盖错误码的测试框架、kernel 为接口桩或未写输出的阶段。
- 实测平台为 Ascend 950（950PR，arch35），CANN 9.1.0 为主，poison 签名一例为 9.0.0-beta.2。形态与平台无关的成分（框架拼接逻辑、输出签名判读）可按机制迁移。
- 不覆盖官方 TTP/UTT 框架的错误透传行为（未验证）；不覆盖比较器口径引起的假失败，见关联卡片。

## 要点

**形态一：aclnn 内部 sync 吞掉错误码。** 触发信号是"通过率对一段无关 host 改动异常敏感"。判别手法是对照重跑：只删掉 aclnn 第二段内部的 `aclrtSynchronizeStream` 与回读、kernel 一字不改，前后各跑一轮并统计 507035 计数：

```bash
./test_aclnn_<op> --scope <回归范围> 2>&1 | grep -c "507035"
```

实测对照（950PR，CANN 9.1.0）：有内部 sync 时 60/74 通过、测试侧 sync 不报错；删除内部 sync 后同一 kernel 31/74，其中 39/43 个失败是 `sync stream: 507035`，int32 回归范围 0/16；修好 kernel 后 67/74、507035 计数为 0。同一个崩溃的 kernel，有无那一次 sync，测试结论完全相反。

机制：`aclrtSynchronizeStream` 对 stream 上的异步错误是消费型的，第一次调用取走错误码，aclnn 内部把它当"回读条件不满足"吞掉并照常返回 `ACLNN_SUCCESS`，测试侧随后的 sync 拿到成功，崩溃被翻译成通过。消费语义由三组成对计数推出，未从 ACL 文档逐条核实。处理：执行段内原则上不追加流同步；确需回读中间结果时，内部 sync 非 `ACL_SUCCESS` 必须向调用方返回错误，而不是跳过回读仍报成功。

**形态二：测试框架把 execute 错误码顶掉。** 触发信号：用例批量失败但详情全是对比类字样（`invariant sum_to_one: sum=0.000000`、`isnan mismatch at 0`），没有任何 `GetWorkspaceSize=` 或 `aclnn=` 前缀，且输出全 0（测试预清零过）。根因是框架只在第一段成功时短路：`s2 != 0` 时写入的错误码 detail，被 `if (s1 == 0)` 分支里的 golden 对比结果覆盖。此时不要钻进 kernel 数值代码逐行重审，先跑最小直连探针（单用例、逐返回码打印、非零元素计数）：

```text
GetWorkspaceSize: 0, wsSize=0
aclnn: 361001
SynchronizeStream: 0
nonzero output elements: 0 / 411828224
```

| 探针读数 | 指向 |
| --- | --- |
| 第一段返回 0 且 `aclnn` 非 0 | tiling/host 侧通过、execute 阶段失败：查 tilingKey 与 kernel binary 选择。361001 即 `ACLNN_ERR_RUNTIME_ERROR`，定义在 `include/aclnn/opdev/op_errno.h` |
| `aclnn` 返回 0 且 nonzero 为 0 | kernel 返回成功但没写输出：查 kernel 内早退分支与条件分发 |
| `SynchronizeStream` 非 0 | 异步执行错误在同步点暴露；本例为 0，错误在 enqueue 阶段已返回 |

实测一例 361001 配合"安装目录每 dtype 只有一个 `.o` 且 host 设了 `SetTilingKey(1)`"，定位为 tilingKey 选不到单一 binary，改为恒 0 后同 binary 立即可执行。框架侧修复：对比分支改成 `if (s1 == 0 && s2 == 0)` 包住，且两段式调用与 sync 的所有返回码在任何测试输出里显式打印，不依赖失败详情隐式携带。

**形态三：kernel 没写输出。** 两种签名按测试框架有无预填区分。

- 预填 poison 的框架：五路输出全部 mere/mare 达预填哨兵值的量级（fp32 哨兵值 3.0e30 对应 mere 1e30 到 1e37，偏大者对应小 golden 元素）、`nan_inf_mismatch=0`、`determinism OK(bitwise,2runs)`、`ERROR=0`，四条齐备即是 kernel 未写输出的直接证据，不是数值溢出也不是框架错误。
- 无预填的框架：读回恒定常量加逐元素全 mismatch 加接口冒烟全绿。实测 fp32/bf16 输出全 `-nan`（`actual=-nan expected=0.243513`）、fp16 全 `-131008`，48 用例 `0/48 PASSED`；冒烟只验证两段调用返回码，不含数值校验，stub kernel 照样 9/9 全绿。判据是"所有元素同一常量"这一形态，具体数值随设备内存分配的填充模式而变；部分元素错或读回值非常量时 kernel 有执行，本判据不适用。

## 验证与边界

- 三个形态分别实测于 Ascend 950PR：内部 sync 对照为 CANN 9.1.0 的三组成对运行（60/74、31/74、67/74，同一测试二进制）；直连探针为 CANN 9.1.0（361001 定位到 tilingKey，修复后闭环）；poison 签名为 CANN 9.0.0-beta.2 的 GRU 反向红基线，常量垃圾签名为 9.1.0 的 softplus_v2_grad。
- "错误码被第一次 sync 消费"是计数对照支持的推断，非 ACL 文档规范事实；引用时按判别手法使用，不要把机制表述当规范。
- poison 与常量签名都要求"输出缓冲由调用方分配且框架不清零"这一前提，aclnn 不清零输出缓冲是实测口径；kernel 实现后红转绿，届时 FAIL 须按数值精度分析，不得沿用哨兵值判读。哨兵取值与反巧合设计见关联卡片。
- 期望本身含 NaN 的用例（NaN 传播测试）要按位置判 `std::isnan`，不能把 NaN 出现直接当未写输出；fp16 读回常量 -131008 的位级来源未追。
- 探针只能还原返回码与输出形态，定位不了 kernel 内部逻辑错误；数值类失败走比较器口径。大 shape 探针要吃满 device 内存，复用时补 `aclrtMalloc` 返回值检查。

## 来源与关联

- 来源：aclnn_internal_sync_false_pass.md（`ops/ascendc/runbooks/validations/`），支持内部 sync 吞错的对照判别、三组实测数字与设计预防；aclnn_st_masks_execute_error_code_probe.md（同目录），支持框架盖码机制与直连探针解读规则；st_poison_red_baseline_unwritten_output_signature.md（`ops/ascendc/runbooks/precision/`），支持未写输出的哨兵值与常量垃圾签名。
- 507035 的 plog 现场提取见 [507035 向量核异常排查](../../debugging/runtime-faults/err-507035-plog-triage.md)。
- 输出预填的哨兵取值与红基线用例有效性见 [红基线必须失败](red-baseline-must-fail.md)。
- 数值类失败的比较器口径见 [自建 MERE/MARE 比较器的口径](comparator-relative-error-caliber.md)。
