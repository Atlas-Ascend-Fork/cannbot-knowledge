---
title: A3 迁到 950 的排查总纲：先探路由，原位修复，CPU 仿真分算法与执行错
summary: A3 到 950 迁移的算子出错时按信号具体度排序排查：host tiling 加探针确认每种 dtype/shape 实际走的代码路径；默认原位修复不动高性能路径；首次大面积失败先做一次 CPU 仿真，区分算法错与执行错；host 预填 NaN 区分没执行与执行了但错；507035 类设备错误按固定清单核对；结果接近但不对照先逐 kernel 二分，不先调容差。
use_when:
  - 迁移后的算子结果不对或大面积失败，不知道先查哪一层
  - 怀疑代码走的路径和以为的不一样，比如以为走 MatmulImpl 实际走了手写 mmad
  - 流同步报 507035、507014 或 EE9999，编译本身正常
  - 输出接近正确但个别元素偏差，想先调比较器阈值
platforms: [a3, 950]
exec_model: [cube, simd]
scope: [host, kernel]
tags: [domain/migration, domain/verification, symptom/wrong-result, symptom/device-error, mechanism/api-difference, mechanism/nan-propagation, mechanism/async-fault-surfacing, technique/probe, technique/bisect, api/MatmulImpl, error/507035, error/EE9999]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/a5_source_migration_recipe_001.md
---

# A3 迁到 950 的排查总纲：先探路由，原位修复，CPU 仿真分算法与执行错

## 适用条件

- 从 A3（arch22）迁到 Ascend 950（arch35）的 Ascend C 算子，迁移完成后出现结果错、精度不过或设备报错。排查顺序按信号具体度从高到低排列，适用于任何迁移期故障。
- 来源在三个算子工程（matmul、conv、mbt 形态）的 A3 到 950 迁移实测中提炼，路由探针在全部三个工程上都纠正过前提。
- 不覆盖纯性能调优（结果全部正确只是慢）和编译不过的问题；编译错误按首错定位处理。

## 要点

**第一件事是探路由，不是猜根因。** 给 host tiling 加调试输出，确认每种 dtype/shape 实际走哪条代码路径。实测教训：一个转置 matmul 算子的 fp16/bf16 大 shape 全部走了手写 mmad，没有走 `MatmulImpl`，排查方向一开始就错了。迁移的三个算子都靠路由探针纠正过"以为在某条路径"的前提。

**默认原位修复，不动高性能路径。** 按固定清单逐条核对修复：TQue 深度、PIPE 事件配对、Exp 配置、Broadcast workspace、UB 预算、kernel 入口宏、Release/-O2 编译选项、裸 cube 守卫。把计算整体降级到纯向量兜底是例外手段，需要客观的死亡证据（最小原语复现）支撑；有算子在没有证据时整体降级，后续全部重做。

**首次大面积失败先做一次 CPU 仿真。** 失败用例占比很大（约八成以上）时，把同一份算法放到 CPU 上对冻结的参考实现跑一遍：

| CPU 仿真结果 | 结论 | 下一步 |
| --- | --- | --- |
| 仿真通过 | 算法对，执行错 | 按设备侧清单逐项排查，或逐 kernel 二分 |
| 仿真不通过 | 算法本身错 | 先修算法，修好前不再上板 |

参照系用冻结的参考实现，不用 kernel 自己的意图自洽；两个独立算子靠这一步分别定位到执行缺陷与算法错。

**NaN 哨兵区分"没执行"与"执行了但错"。** host 侧把输出预填 NaN，跑完后看输出形态：全部还是 NaN，说明 kernel 根本没执行，查入口宏、注册、launch 配置；出现有限垃圾值，说明执行了但算错，查同步与数据通路。

**设备报错且编译正常时按固定清单核对。** 报 507035、507014 或 EE9999 而构建本身正常，按顺序检查：`DataCopyPad` 的 UB 到 GM 写、2D `ReduceSum` 步长、`SetFlag`/`WaitFlag` 配对、V_MTE2/V_MTE3 HardEvent 方向。编译选项是 Debug/-O0 时先怀疑编译选项本身引入的问题，再查算子代码。

**结果接近但不对照，逐 kernel/stage 二分，不先调容差。** 有一个算子的"接近但不对"最终定位是 UB 越界，与精度无关；先调阈值会把真问题盖住。多 kernel 流水线给每个 stage 的中间输出加环境变量开关（如 `OA_DBG_KERNELS=1..7` 这类逐个放行），定位第一个坏 stage。

**反模式。** 雷留在运行期一颗颗引爆，每颗雷消耗一轮完整构建加全量评测；凭直觉下根因结论不跑路由探针；没有死亡证据就整体降级；near-miss 先调容差；把 Debug/-O0 下的 507035 误判成环境问题。

## 验证与边界

- 排查顺序与各步骤的判别规则来自三个算子工程的迁移实测，关键步骤（路由探针、CPU 仿真分算法与执行、NaN 哨兵）在多个算子上重复验证过。
- "约八成以上失败先做 CPU 仿真"的阈值是一条固定规则（≥80% case FAIL），是经验分界，不是推导值。
- NaN 哨兵的"全 NaN 即未执行"假设输出缓冲只有 kernel 一个写入方；存在多个写入方或部分写场景时，先隔离到单 kernel 再用。
- 楔死清单中的条目是高频成因集合，不是完备集合；清单全部排除后回到逐 stage 二分。
- 迁移决策先于排查的场景（整个算子按哪一级改写）见[迁移分级决策树](porting-tier-decision-tree.md)。

## 来源与关联

- 来源：a5_source_migration_recipe_001.md（`ops/ascendc/optimizations/`），支持六步排查顺序、CPU 仿真分流规则、NaN 哨兵、楔死清单与反模式清单。
- 507035 的 plog 判读方法见 [507035 向量核异常排查](../../debugging/runtime-faults/err-507035-plog-triage.md)。
- SetFlag/WaitFlag 的配平规则见[事件跨迭代配平](../../debugging/runtime-faults/err-507014-setflag-waitflag-pair.md)。
- UB 容量决定的移植可行性判断见 [A3 到 A5 移植先判 UB 驻留量](diff-a3-950-ub-porting.md)。
