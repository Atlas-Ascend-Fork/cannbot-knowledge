---
title: 红基线必须失败：ST 用例无效的六种测试侧成因
summary: 红基线阶段或验收时出现本该失败却通过，先查测试侧：输出哨兵被全零页或期望值巧合命中、哨兵位型撞 NaN、全空输出用例结构性恒过、测试写死了生产会计算的入参、异常用例非法性没物化、dummy 可选输入切换 kernel 路径、退化参数使精度门无鉴别力。每条给判别信号与修复方向。
use_when:
  - kernel 还是桩时数值用例显示 [PASS] 8 elements match golden，或 Mock 模式异常用例全过而 Real 模式同组全挂
  - 主精度门全 bit-exact，但换任何实现输出都相同，精度门没有鉴别力
  - 失败边界恒为某个与形状无关的常数，跨 B、N 四倍范围和所有 S、D 都不变
  - 无某可选输入的用例也通过了，怀疑对应 kernel 路径从未被执行
platforms: [950, 310p]
exec_model: []
scope: [host]
tags: [domain/verification, symptom/test-false-pass, symptom/precision-mismatch, mechanism/uninitialized-memory, technique/probe, technique/guard-check, technique/ab-compare, api/aclrtMemcpy, api/aclrtMalloc, tool/acl, error/161002]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/st_red_baseline_poison_prefill_exact_zero.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/empty_output_cases_cannot_form_red_baseline.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/harness_supplied_value_production_computes.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/l2_exception_invalidity_not_materialized.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/st_dummy_optional_input_switches_kernel_path.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/zero_init_gamma_precision_gate_blind_spot.md
---

# 红基线必须失败：ST 用例无效的六种测试侧成因

## 适用条件

- 自建 aclnn ST 与黑盒精度测试的用例有效性审查：测试先行的红基线阶段、验收期"通过不可信"、负向异常用例设计。六个成因都在测试侧构造，判别它们与 kernel 自身缺陷的区别是主线。
- 哨兵与分配行为实测于 Ascend 950PR（CANN 9.0.0-beta.2 与 9.1.0）；代算入参一例为 950DT 加 CANN 9.2.0；退化参数结构自检实测于 310P（CANN 9.0.0 加 torch_npu 2.9.0）。方法层结论与平台无关。
- 不覆盖比较器口径与 golden 精度引起的假失败（见关联卡片），不覆盖 kernel 语义错误的定位。

## 要点

**哨兵预填防巧合命中。** aclnn 不清零调用方分配的输出缓冲，且 `aclrtMalloc(ACL_MEM_MALLOC_HUGE_FIRST)` 的新分配常表现为全零：接口桩不写输出时，输出保持预填值或全零页，"kernel 未写"与"kernel 写了全零"在缓冲上不可区分。期望恰好全零的用例直接假通过，实测未预填时 `total=15 PASSED=2`，全零期望用例报 `[PASS] 8 elements match golden`；预填哨兵后 `PASSED=1`，该用例失配 `expected=0 actual=-999`。所以每次调用前都要显式上载哨兵，依赖"非零脏数据"与依赖"清零"同样错误。

哨兵取值四条性质：有限、非零、远离用例数据与 golden 值域、在该 dtype 可精确表示。实测有效取值与边界：

| 哨兵 | 适用 | 失效条件 |
| --- | --- | --- |
| fp32/bf16 3.0e30、fp16 30000 | host 按 dtype 填充后 `aclrtMemcpy` 上载 | 值域贴近哨兵的极值用例 |
| -999 | fp32/fp16 双 dtype 的简单比对 | 输出值域含 -999 附近 |
| 0xCD 字节 | 黑盒框架、dtype 无关，全量 517/517 无扰 | dtype 解码值撞上合法值域 |
| 0x41 字节 | 用例集含 NaN 期望 | 各 dtype 解码均有限（fp32=12.078431、fp16 约 2.627、bf16=12.0625、int32=1094795585） |
| 0xFF 字节 | golden 全有限的用例集 | 0xFF 对 IEEE 浮点是 NaN 位型，NaN 期望用例上桩假通过（实测误判 IMPLEMENTED，换 0x41 后判 STUB） |

NaN 做哨兵被否：比较器"两侧同 NaN 匹配"语义下，哨兵 NaN 会与 golden 的 NaN 位置同位匹配，"kernel 真实写出的 NaN"与"缓冲残留的 NaN"不可分。`aclrtMemset` 也不可：字节 pattern 跨 dtype 语义不定，0x7F 在 fp32 是 3.4e38 量级的有限值，在 fp16 是 NaN。确定性双跑的每一轮都重新上载哨兵。0xFF 配 special 标签驱动的 NaN 感知比较可以化解碰撞，无标签机制的框架必须用有限位型。

**全空输出用例不提供红基线。** poison、读回、比对三处对 0 字节输出全部跳过或短路，空字节流对空字节流恒相等，与 kernel 行为无关，这类用例在桩阶段就 PASS 属结构性必然。红基线口径按"kernel 是否必须写输出"拆分：全空输出组预期 PASS（早退桩即最终语义，只当调用链冒烟），待写输出组才计期望通过数为 0。实测 12 例空张量分支恰好 6 PASS（全空）对 6 FAIL（零填充待写），通过集与失败集无交叉。

**测试写死、生产会计算的入参是注入缺陷。** 测试里传字面常量而生产由其他算子或运行时计算的值（元数据张量、循环上界、核数派生量），其故障表现与算子缺陷不可区分：重复运行、正负对照、独立 golden 全都共享同一错误激励，定量吻合只会加强错误结论。判据：失败边界落在与形状无关的常数上、且该常数等于测试侧某个字面量或硬件常数时，先查测试供值。实测一例：kernel 以 `loop_max = tensor_metadata[1,0]` 取主循环轮数，测试写死 `metadata{0,1}` 使 loop_max=1、每核只跑一轮；同一 kernel 二进制只改测试供值，47 例从 7/47 变 47/47。排查三步：检索传入 API 的字面标量，逐个问生产里谁计算它；算子里定义了却从未被调用的函数通常就是那个量的参考实现；对可疑供值做扫描而非取单值，饱和说明不是它、随之变化说明是。

**异常用例的非法性必须物化。** Mock 全过而 Real 全挂、且 Real 返回码都是 0（期望 161002）是脚手架没构造非法输入的特征信号：非法性只写在 CSV 的 note 文本里，Real 构造器用合法 dtype/shape 调真算子必然返回 0，Mock 再按 note 字符串匹配判 PASS，两段逻辑互相掩护。修复是把非法性物化到构造器：CSV 列保持合法以供 golden 生成，Real 分支按用例意图注入真实非法的 dtype/shape/reduce 取值，并删掉 note 字符串 fallback。用例定义本身也要与算子语义对账：一例 scatter 把 indices 沿 dim 轴超出 data 当非法，实际 `indices.shape[dim]` 不受限，需要不超过 data 的是非 dim 轴。

**dummy 可选输入会切换 kernel 路径。** 按输入存在性分路径的算子，给无该输入的用例塞 dummy 张量会让 tiling 选中另一条已实现路径：原路径一次都没执行，12/12 的通过率只是覆盖收缩。判别：对比 dummy 前后 tiling 选择的 TilingKey 或 kernel 实例是否变化。验收要求报告附路径覆盖矩阵（每个 kernel 实例被哪些用例真实命中）；调试期临时绕过需同时满足根因已定位、比对逻辑不变、报告明示"路径 X 未被本测试覆盖"三条，且不允许原位改写用例语义，要另立新用例并给原用例记 SKIP。

**退化参数使精度门无鉴别力。** 输出形如 `gamma * f(x) + x` 且 gamma 恒为 0 时，golden 逐位等于 x，主精度门对 f(x) 完全不敏感，注意力路径算错也 50/50 bit-exact。判别：主门全 bit-exact 但任何实现的输出都相同。处置：在不改冻结模型的前提下把参数设为非退化值（gamma=1），用 golden 自己的表达式做结构自检，与主门并行；结构自检结果单独报告，不并入主精度通过数。310P 实测一例首轮结构自检 4/10 暴露真实缺陷，修复后 10/10 而主门仍 50/50。

## 验证与边界

- 哨兵与全零页行为实测于 Ascend 950PR：预填前后红绿对照（15 例）、0xCD 黑盒全量 517/517 无扰、0xFF 在 NaN 期望用例上的假通过与 0x41 修正、绿基线哨兵保留后两次运行逐位一致。
- "aclrtMalloc 新分配常为全零"是 HUGE_FIRST 分配下的观测行为，不是契约；不同环境填充模式可能不同，判读一律以显式预填为准。
- 选值后做量级核对：`|s|/max(|g|)` 应超出阈值至少 10 个数量级；哨兵解码表留在测试头注释里，防止失败输出里的解码值被当数值 bug。0x41/0xCD 解码表基于 IEEE 754 与二补码 int32，其他 dtype 需重算。
- 退化参数结构自检只覆盖零初始化残差参数一类，其他退化语义逐 benchmark 确认；结构自检的参照是 golden 自己的表达式，能发现 kernel 逻辑错误，发现不了 golden 表达式本身的语义问题。
- 0xFF 转 NaN 的论证只对 IEEE 754 浮点成立；整型或特殊编码 dtype 另选位型。半实现的桩（写了部分输出）会弱化签名，桩必须全不写。

## 来源与关联

- 来源：st_red_baseline_poison_prefill_exact_zero.md（`ops/ascendc/runbooks/validations/`），支持哨兵取值、全零页观测与各变体实测；empty_output_cases_cannot_form_red_baseline.md（同目录），支持全空输出短路恒过与红基线口径拆分；harness_supplied_value_production_computes.md（同目录），支持代算入参判据与 7/47 变 47/47 实测；l2_exception_invalidity_not_materialized.md（同目录），支持非法性物化与 Mock/Real 分歧信号；st_dummy_optional_input_switches_kernel_path.md（同目录），支持路径切换 dummy 的判别与使用条件；zero_init_gamma_precision_gate_blind_spot.md（同目录），支持退化参数结构自检。
- 未写输出的读回签名与冒烟全绿的语义边界见 [ST 假通过的三个掩盖形态](st-false-pass-swallowed.md)。
- 比较器灵敏度与阈值口径见 [自建 MERE/MARE 比较器的口径](comparator-relative-error-caliber.md)。
- 空张量用例的 0 字节分配与比对守卫见 [空张量用例的 0 字节守卫](st-empty-tensor-guards.md)。
