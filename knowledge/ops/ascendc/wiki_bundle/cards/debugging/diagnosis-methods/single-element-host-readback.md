---
title: 精度比对报单元素污染：先查 host 读回地址与缺失同步
summary: 单个元素污染、位置固定、其余元素逐位一致时，先比对错值是否为另一个输出的合法值，再用 device 打印核对 UB 与写后 GM 回读，最后在 host 侧只增删同步做 A/B。换内核写法无效而 host 时序 A/B 稳定复现，可判定为分配器或流竞态，不是数值缺陷。
use_when:
  - 比对只报一个失配元素，每轮都卡在同一个下标（如 flat index 0），其余全部逐位相同
  - 错值的十六进制恰好等于本 case 另一个输出（如 lse）或上一轮迭代结果
  - 换 DataCopyPad、严格 32B DataCopy、SetValue 三种写法现象不变
  - host 侧比对程序多流或异步执行，ref 与 cand 之间没有同步点
platforms: [a2, a3]
exec_model: []
scope: [host, kernel]
tags: [domain/verification, symptom/precision-mismatch, symptom/test-false-pass, mechanism/buffer-reuse, mechanism/pipe-dependency, technique/probe, technique/ab-compare, api/torch.npu.synchronize, api/DataCopyPad, api/SetValue]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/discovered/disc_x170.md
---

# 精度比对报单元素污染：先查 host 读回地址与缺失同步

## 适用条件

- 精度比对出现单元素或少量元素污染、污染位置固定（例如 flat index 0）、其余元素逐位一致时使用；host 侧比对程序多流或异步执行、ref 与 cand 之间的同步是否齐全是重点怀疑对象。
- 平台为 A2、A3（来源登记），来源未标注 CANN 版本；判据流程来自一次实际排障的沉淀，各步方法明确但未附具体数值证据，按一次排障的经验对待，换环境先用第 4 步反证确认。
- 不适用于大面积失配或错值无规律的数值缺陷，那类问题走[上板精度失败的二分流程](device-precision-failure-bisection.md)。

## 要点

**第一步比对错值来源，通常最快结案。** 把 host 读到的错值拿去和本 case 的其它输出（lse、中间量、上一次迭代的结果）逐项比对，打印错值的十六进制与浮点两种表示。错值恰好等于某个本应存在、但当前路径并不写出的量，就是读错了地址，不是算错了数。

**第二步在 device 侧取证。** 对失败 case 加 `PRINTF`，覆盖三个点：计算完成时的 UB 值、写完 GM 后立即回读的值、host 读到的值。前两者都正确而 host 读错，内核无罪。打印与 dump 的扰动纪律见 [kernel 打印与 dump 的纪律](kernel-printf-discipline.md)。

**第三步做 host 时序 A/B。** 把官方比对程序的执行流程逐行镜像到自己的复现脚本，唯一变量是 ref 与 cand 之间有没有 `torch.npu.synchronize()`：去掉就稳定复现、加回就逐位通过，即为分配器或流竞态。重复多次统计复现率，不以单次结果下结论。

**第四步反证内核无控制权。** 换三种内核侧写法各跑一次：`DataCopyPad`、严格 32B 对齐的 `DataCopy`、`SetValue` 标量直写。现象完全不变，说明内核对这个字的写入没有控制权，继续改内核没有意义。

**处置。** 这类问题在以该比对流程为验收的官方门下不可交付，即使内核正确。交付只能从 host 与运行时侧绕：让另一个输出的分配不与 out 相邻，或在自己的 wrapper 里补一次同步，且必须写明理由与风险。修完 host 后跑全量精度加重复 launch 稳定性再收尾。

**反面教训。** 连续多轮把换 softmax 写法、Fill 目的缓冲、加 `PipeBarrier` 当修复手段，实际都是在扰动调度；这类尝试若只在子集用例上通过、全量仍失败，立即转做第一步和第二步。确认是 host 侧问题后，不要再用更高精度或改算法去"修"。

## 验证与边界

- 判据四步与处置结论来自来源登记的 A2、A3 排障记录；来源未附具体数字与 CANN 版本，置信度低于本目录其他卡的实测信号。
- "错值是另一个输出的合法值"等价于读错地址，这一步推理成立的前提是各输出的取值域互不重叠，比对前先确认。
- host A/B 的判定要求镜像脚本与官方流程逐行一致，只保留同步差异；镜像不完整时会引入第二个变量。
- 三种内核写法都不改变现象才构成反证；任一写法改变现象说明内核仍有影响，回到常规数值排查。
- 首次 launch 出现残留 UB 的另一类"设备侧正确、读回脏数据"问题见[DataCopyPad 32B 打包偏移与首次 launch 残留](../runtime-faults/datacopypad-packing-first-garbage.md)；跨 launch 竞态见[跨 launch 的 L0B 竞态](../runtime-faults/err-507015-l0b-launch-race.md)，两者共享"单跑通过不足以证明正确"的结论。

## 来源与关联

- 来源：disc_x170.md（`contrib/ascendc/optimizations/evolution_strategies/discovered/`），支持四步判据、处置方式与反面教训。
- 数值类精度失败的分层二分见[上板精度失败的二分流程](device-precision-failure-bisection.md)。
- 首次 launch 的 UB 残留形态见[DataCopyPad 32B 打包偏移与首次 launch 残留](../runtime-faults/datacopypad-packing-first-garbage.md)。
