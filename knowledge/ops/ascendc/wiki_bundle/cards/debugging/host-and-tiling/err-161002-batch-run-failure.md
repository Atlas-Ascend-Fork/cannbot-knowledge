---
title: 单跑通过、批跑失败：aclnn 执行器缓存键不含属性与同进程状态连带
summary: aclnn 算子单个用例跑通过、批量跑失败时先分三路判别。主因是执行器缓存键由接口名与输入输出张量元组构成、不含属性：同 shape 不同属性的后续调用复用首个用例的 tiling 结果，失败随执行顺序漂移。另有负向用例属性校验被跳过、偶发流同步失败的状态连带两条支线。处理按能否改 op_api 选 DFX_IN 补全、AbandonCache 或进程隔离。
use_when:
  - 失败用例单独重跑全部通过，放进批量按顺序跑就失败，失败集随执行顺序移动
  - 同 shape 的后续用例错成第一个用例的模式，actual 恰好等于用前一个用例的属性计算的结果
  - tiling 函数的日志在 N 个用例里只出现一次，L2 入口打印 N 次而函数体打印少于 N 次
  - 负向用例期望 GetWorkspaceSize 返回 161002，先跑过一批正常用例后却返回成功
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/aclnn-integration, symptom/nondeterministic, symptom/wrong-result, mechanism/executor-cache, technique/ab-compare, technique/probe, api/AbandonCache, api/DFX_IN, api/ACLNN_CACHE_LIMIT, api/L2_DFX_PHASE_1_WITHOUT_CACHE, error/161002, error/507014]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/aclnn_tilingdata_runtime_attr.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/aclnn_l2_cache_key_missing_scalar_partial_mismatch.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/same_process_attr_validation_order_sensitive_skip.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/tilingkey_expansion_cannot_bypass_aclnn_cache.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/st_continuous_run_fail_independent_repro_pass.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/st_batch_507014_isolated_rerun_triage.md
---

# 单跑通过、批跑失败：aclnn 执行器缓存键不含属性与同进程状态连带

## 适用条件

- aclnn 两段式接口的自定义算子，ST 或 pytest 在单个进程内顺序执行几十到几百条用例的形态；失败表现为"该用例单独跑通过、放进批量就失败"。
- 实测集中在 Ascend 950PR，跨 CANN 9.0.0-beta.2、9.1.0、9.2.0 多条独立链路。执行器缓存行为属框架层，算子代码无法修复，本卡给判别与测试侧、op_api 侧的规避。
- 不覆盖独立 repro 也复现的失败（那是 kernel 或适配层真实缺陷，走精度定位）；隔离重跑仍失败的用例同样按真实缺陷处理。

## 要点

**第一步：把批跑失败按错误串分三路。** 流同步失败与数值 mismatch 混在一起时先分类，三条支线的成因完全不同：

| 批跑日志形态 | 支线 |
| --- | --- |
| 数值失败随执行顺序漂移，actual 错成"按前例属性计算"的结果 | 执行器缓存撞键（主因，见下） |
| 期望 161002 的负向用例返回成功，且只在正常用例先跑后出现 | 属性校验被缓存跳过 |
| 个别用例流同步失败 507014，紧随其后的用例数值大面积错乱 | 偶发错误加状态连带 |

**支线一：执行器缓存撞键。** L2 的缓存键是 hash(接口名 + op config + DFX_IN 与 DFX_OUT 的张量元组)，不含属性也不含 TilingKey；命中时直接复用缓存的 executor 与 TilingData，tiling 函数根本不执行。触发面覆盖标量、int64 枚举、bool、float（float 属性的序列化漏项另行实测）与 IntArray 切片属性；属性不进 TilingData 但 tiling 或执行依赖它时同样命中。属性改变输出 shape 或 dtype 的调用因张量元组不同天然不命中。

判别指纹，命中越多越确定：

- 同 shape 的第一个用例永远正确，后续同 shape 异属性用例整片错成首例模式；MARE 呈 1.0 或畸高量级，而非小偏差。
- actual 恰好等于"用前一个用例的属性计算"：期望有限值实际全正负无穷、scalar 被无视恒按默认分支、切片输出从 begin=0 开始。
- 失败集随执行顺序移动，逆序跑全量失败集翻转；把失败用例调到首位即通过，即"首跑者胜"。
- tiling 函数计数小于用例数且缺的恰是同 shape 用例；L2 入口打印 N 次而函数体内部打印少于 N 次（函数被调用但缓存短路）。
- 多轮修改 kernel 后全量结果与修改前逐位相同，说明改动根本没被消费。
- 把失败用例的 shape 改成进程内未出现过的值后通过，即缓存撞形。

计数探针一例：tiling 函数末尾加打点后 `grep -c "TILING_DEBUG"`，行数小于用例数即命中。注意 L2 层用 printf 或 stderr，OP_LOGI 不落 plog。

**处理按能否改 op_api 选路线。**

| 前提 | 路线 |
| --- | --- |
| op_api 可改，属性可入 DFX_IN | DFX_IN 补全所有影响 tiling 的输入（tensor 加 scalar），保留缓存收益 |
| op_api 可改，属性不可入 DFX_IN | 首段宏换 L2_DFX_PHASE_1_WITHOUT_CACHE，宏内无空指针检查需自带；或 CREATE_EXECUTOR 之后、ReleaseTo 之前调 `uniqueExecutor->AbandonCache(true)`，两处落点均实测有效 |
| op_api 不可改（黑盒） | `export ACLNN_CACHE_LIMIT=0`（仅测试侧注入）；或用例设计互异 shape；或重复 shape 签名的用例放新线程（缓存按线程局部存储）；或逐用例子进程隔离 |

AbandonCache 的落点：

```cpp
auto uniqueExecutor = CREATE_EXECUTOR();
CHECK_RET(uniqueExecutor.get() != nullptr, ACLNN_ERR_INNER_CREATE_EXECUTOR);
uniqueExecutor->AbandonCache(true);   // 禁止复用历史缓存且不写入缓存
```

进程隔离的工程要点：隔离单位是 OS 进程，不是线程内清理；fork 兜底时父进程不得初始化 ACL 或持有 stream，否则子进程设备上下文失效；每用例固定开销在秒级到二十秒量级，全量需后台执行；fork 加 execl 的全新进程路线单用例分钟级，全量回归不可用。分批（每批十几条甚至两百条）实测仍失败，不充分。

**支线二：负向用例的属性校验被跳过。** 单进程先执行一批属性合法的调用后，后续非法 int64 属性用例期望 161002 却返回成功；只跑负向用例或把负向用例放最前则全部按预期拒绝。空 tensor、shape、dtype 类校验实测不受影响，Mock 模式不受影响。判别用三组顺序对照：负向用例单独跑、正常用例在前、负向用例在最前。规避是把异常用例排到正常用例之前，或与正常用例分进程执行。该规避只包住校验被跳过这一类失真，算子自身缺失的校验仍须补实现。

**支线三：偶发流同步失败与状态连带。** 批跑中个别用例报流同步失败 507014（运行时瞬时态，机制未查明），紧随其后的用例可能数值大面积错乱（MARE 高两个数量级），看起来像严重精度缺陷。判别三步：按错误串分类；检查数值失败用例是否紧跟流同步失败用例；把失败用例提取成最小 CSV 隔离重跑。重跑全 PASS 判偶发加连带，记录首跑与重跑两套日志，有效通过率按"首跑通过加重跑通过"口径如实标注；重跑仍失败转真实缺陷排查。整批跑到中途被杀（exit 137）而系统内存充足时，另查容器 cgroup 的 memory.max，与精度问题是两回事。

**已被实测证伪的手段，不要重试。** 把属性或影响 tiling 的字段扩展进 TilingKey：tiling 函数在缓存查找之后才执行，TilingKey 在结构上进不了缓存键，扩大模板参数只增加构建产物。aclrtResetDevice 加 aclrtSetDevice、aclFinalize 加 aclInit、各类算子编译缓存开关（针对的是另一层编译缓存）：都清不掉执行器缓存。aclDestroyAclOpExecutor 当刷新手段：既不刷新缓存还会 double free。cooldown、sleep、加长用例间隔：缓存与时间无关。把属性编码进其他属性的取值：被参数校验以 161002 拒绝。DISABLE_L2_CACHE=1 只作快速确认，不作修复部署。

## 验证与边界

- 各路线的实测闭环：DFX_IN 补全后 PyTorch ST 由 463/578 升至 499/578（另一次实验补 7 个标量后 92/92）；L2_DFX_PHASE_1_WITHOUT_CACHE 联合 TilingKey 修复后 105/105；AbandonCache(true) 后多个算子全绿（5/5、65/65、187/187）；ACLNN_CACHE_LIMIT=0 使 3/8 升至 6/8，终验 8/8；逐用例子进程后 74/74、183 用例全量通过；fork 隔离 687/687 无跨用例污染。
- 机制归因来自行为实验（顺序对照、计数探针、换 shape、隔离复跑）与头文件线索，缓存键的精确构成（是否含 format 等维度）未做源码级证实；线程局部缓存的存储位置未定位。
- UT 全绿不能证明属性链路正确：UT 的 faker 直接构造属性，不走 executor 序列化与缓存；Mock 模式同样绕开该缓存。
- 独立 repro 二分的前提是 kernel 隔离执行全对；kernel 自身有缺陷时先修到隔离通过。repro 必须逐字复用 ST 的 RNG、golden 与参数，任何差异都会让"全对"失去说服力。
- 偶发 507014 的触发条件未知，无法预防；状态连带观察到紧邻 1 条受影响，传播范围未系统验证。
- 逐用例隔离不解决单用例自身的 CPU golden 内存或超时问题；并行编排的失败用例须串行复核，避免 CPU 争用造成误判。

## 来源与关联

- 来源：aclnn_tilingdata_runtime_attr.md、aclnn_l2_cache_key_missing_scalar_partial_mismatch.md、same_process_attr_validation_order_sensitive_skip.md、tilingkey_expansion_cannot_bypass_aclnn_cache.md（`ops/ascendc/runbooks/compilation/`），支持缓存键构成、各处理路线与无效手段清单；st_continuous_run_fail_independent_repro_pass.md（`ops/ascendc/runbooks/precision/`），支持独立 repro 二分与进程隔离配方；st_batch_507014_isolated_rerun_triage.md（`ops/ascendc/runbooks/validations/`），支持偶发与状态连带的判别流程。
- executor 与 tensor 生命周期的另一类契约见 [acl 对象生命周期契约](acl-object-lifetime-contracts.md)；fork 隔离的驱动耗尽边界见 [单进程连跑崩、fork 隔离后驱动耗尽](../../environment/toolchain/acl-fork-isolation-driver-exhaustion.md)；exit 137 的两类成因见 [ST 批跑 exit 137 的两类成因](../../environment/toolchain/st-exit-137-oom.md)。
