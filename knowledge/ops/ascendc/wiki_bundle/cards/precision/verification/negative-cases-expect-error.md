---
title: 负向用例期望报错但算子成功：先判约束可否表达，再判真假阴性
summary: 负向用例期望报错而算子成功时，先判断异常条件在 aclnn C API 层能否表达：张量类取决于校验层、格式类只拒私有格式、标量属性与 NaN 值不可表达为拒绝。期望报错但成功不能判 FAIL，用两段判据或 SKIP 保留观测；验收期 UNEXPECTED-PASS 按值域对账、校验代码、正向覆盖、姊妹用例四步判真假阴性。
use_when:
  - 用例期望 GetWorkspaceSize 报 161002 却返回 0，或用例名带 exception 却通过
  - 修复后负向套件报 UNEXPECTED-PASS，要定性是放松校验还是用例误标异常
  - NaN 属性、float64 标量被算子接受且输出正确，不确定算不算真缺陷
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/verification, symptom/test-false-pass, mechanism/nan-propagation, technique/probe, technique/guard-check, api/IsPrivateFormat, api/aclCreateTensor, tool/acl, error/161002, error/161001]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/expect_error_kernel_succeeded_not_enforced.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/l2_unexpected_pass_false_negative_triage.md
---

# 负向用例期望报错但算子成功：先判约束可否表达，再判真假阴性

## 适用条件

- aclnn 自定义算子的负向/异常（L2）用例：期望 `GetWorkspaceSize` 或执行段报错而实际成功；或验收期出现 UNEXPECTED-PASS 需要定性。
- 实测于 Ascend 950PR：张量类约束观测为 CANN 9.0.0-beta.2 与 9.1.0；格式类机制定位为 9.1.0；意外 PASS 判别为 9.2.0。仅覆盖 aclnn 单算子直调路径，GE 图模式的校验行为未验证。
- 不覆盖：其他 CANN 版本是否开始强制 rank/format/dtype 校验（升级后应重测）；负向套件脚手架自身缺陷的排查。

## 要点

**先判断异常条件在 C API 层能否表达。** 设计文档声明的约束与运行时实际校验层要分开核对，三类异常条件的行为不同：

| 异常条件类型 | 例子 | 运行时行为 |
| --- | --- | --- |
| 张量类（dtype/rank/shape） | float64 输入、rank 9、updates dtype 与 data 不一致 | 可表达，是否拒绝取决于校验层；float64 在测试侧映射 ACL_FLOAT 后正常执行 |
| 格式类 | NCHW 输入 | op_api 模板的 `CheckFormat` 只用 `IsPrivateFormat` 拒私有格式（NC1HWC0/FRACTAL_Z/FRACTAL_NZ）；NCHW/NHWC/ND 是公共格式，放行并按 view shape 正确计算。op_def 的 `.Format` 注册声明不构成运行时白名单 |
| 标量属性类 | beta/threshold 传 NaN、"float64 标量" | 标量以宿主 C++ double 传入，标量 dtype 在 API 层不存在，算子收到的一定是合法 double；NaN 属性被接受并按 IEEE-754 传播（z=NaN 时比较为 false 走另一分支），是合法且正确的行为 |

**期望报错但成功不能判 FAIL。** 约束未被运行时强制是 CANN 的行为，不是被测算子的缺陷；异常用例断言的对象应是"可观测的拒绝行为"。判据写成两段：拒绝即 PASS；接受则回退普通数值验证，golden 计算期望并逐元素比对，匹配才 PASS（打印 `expect_error (accepted, output verified)`），输出错误照样 FAIL。软化只放宽"接受即失败"的判定，不放松数值标准，对算子侧拒/收两种实现都稳健。另一条已验证的处置是 SKIP 加显式资源清理：expectError 分支已创建张量与流，直接落回正常比对路径会重复释放。两种处置都不要删用例，约束未被强制这一观测本身有价值；SKIP 文案保留"expect_error but kernel succeeded"字样，静默 SKIP 会把事实藏掉。

**要保留"会被拒"的负向覆盖，把输入换成真正触发拒绝的形式。** 格式类换 NC1HWC0 并配 4D 形状（NCHW 不会触发），仍断言 161002；同时处理更早的拒绝环节，`aclCreateTensor` 对私有格式可能返回 null，也计为异常触发。实测改后 `format_not_supported_input_NC1HWC0 => PASS (exception OK: GetWorkspaceSize returned 161002)`。

**UNEXPECTED-PASS 先判真假阴性再定性。** 修复后负向用例反而 PASS，两种定性相反：修复者放松了校验（真洗绿），或用例把合法输入误标成异常（假阴性，正确实现的必然结果）。四步静态判别，不用重跑全量套件：

1. 用权威值域核对用例的"非法"断言。一例 scatter 的 remark 写"维度下溢"，实际 dim=0、rank=7，0 在 `[0, rank)` 内完全合法。remark 与输入对不上，第一步即定性为误归类。
2. 核对算子校验代码是否被放松：标准实现（负索引加 rank 折算后查 `[0, rank)`）对合法输入本来就放行；同文件里真正改动的段带注释痕迹，可作对照旁证。
3. 同参正向覆盖反证：统计正向套件里同参数取值的用例量。实测 dim=0 的正向用例 95 条全 PASS，若为让负向被拒而拒绝 dim=0 会打挂这 95 条，洗绿负向与保住正向互斥。
4. 姊妹用例对照：同 remark 的其他用例若输入真非法（如跨 dtype 组合）修复后仍被拒，说明校验整体未动，只有输入完全合法的那条通过了。

负向判定有一个陷阱：判定脚本对非 pass 状态一律计为"被拒"，kernel 崩溃（无输出）也计 FAIL。旧通过集里可能混着假绿，"修复前这条是 FAIL"不能当"曾正确拒绝"的证据，要回到用例输入本身。输入确实非法而仍 PASS 才按真洗绿处理；为凑负向零通过给 kernel 加对合法输入的拒绝是反向洗绿，会打挂正向。

## 验证与边界

- 张量类观测跨两个 CANN 版本一致：9.0.0-beta.2 的 47 条收尾集三条 L2 全 FAIL、修复后 437/437；9.1.0 的 549 条 546/549 转 549/549。rank 9 与 NCHW 输入 kernel 按展平 buffer 正确计算。
- 格式类机制读自 op_api 模板源码；`IsPrivateFormat` 的完整覆盖集合未读实现源码验证，NHWC/ND 放行与 FRACTAL 系被拒为推断。
- 标量属性类：float64 beta 标量、beta=NaN、threshold=NaN 三条被接受且输出正确；另一观测中 float16 张量配置下 NaN 属性曾在 `GetWorkspaceSize` 被 561002 拒，NaN 属性是否被拒可能随算子与校验配置而变，两段判据对两种行为都稳健。
- 软化判据只适用于算子接受属合法行为的异常条件；若 spec 明确要求拒绝 NaN 属性，被接受就是真缺陷，软化会把缺陷记成 PASS。
- float64 用例按 fp32 精度比对通过，说明的是映射后数值正确，不代表算子支持 float64 语义；对 dtype 语义有严格要求的验收不适用此处置。
- 误归类负例的根因在用例生成侧（把合法 dim=0 标成"维度下溢"），不修生成侧则同一批算子会持续产出同类假阴性。

## 来源与关联

- 来源：expect_error_kernel_succeeded_not_enforced.md（`ops/ascendc/runbooks/validations/`），支持三类异常条件机制、两段判据与 SKIP 处置；l2_unexpected_pass_false_negative_triage.md（同目录），支持 UNEXPECTED-PASS 四步判别与崩溃计 FAIL 的陷阱。
- 用例有效性的其他测试侧成因（哨兵、dummy 输入、非法性物化）见 [红基线必须失败](red-baseline-must-fail.md)。
- 空张量用例触发的 161001（描述符不完整被参数校验拒绝）见 [空张量用例的 0 字节守卫](st-empty-tensor-guards.md)。
