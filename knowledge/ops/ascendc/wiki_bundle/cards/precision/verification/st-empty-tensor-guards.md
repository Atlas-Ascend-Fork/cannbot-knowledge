---
title: 空张量用例的 0 字节守卫：aclrtMalloc 拒 0、storageDims 恒传、比对先判空
summary: aclrtMalloc 对 0 字节请求不返回成功（CANN 9.1.0 实测报 ACL error 100000），空张量用例挂在测试脚手架而非算子。守卫清单六处：分配占位或跳过、0 字节拷贝短路、storageDims 恒传 shape、比对器 size==0 先于判空、oracle 归约循环前早退、空张量与空指针两类用例分开。空张量用例必须 Real 模式跑，Mock 会掩盖。
use_when:
  - 空张量用例报 [FAIL] 创建 x tensor 失败，Mock 模式同用例却通过
  - 0 元素张量调 GetWorkspaceSize 返回 161001
  - 跑空 shape 用例时测试进程段错误 EXIT=139，或比对器报 null pointer input
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/verification, symptom/crash, symptom/oob, symptom/test-false-pass, mechanism/platform-capability, technique/guard-check, api/aclrtMalloc, api/aclrtMemcpy, api/aclCreateTensor, tool/acl, error/100000, error/161001]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/aclnn_st_empty_tensor_case_zero_byte_guards.md
---

# 空张量用例的 0 字节守卫：aclrtMalloc 拒 0、storageDims 恒传、比对先判空

## 适用条件

- 为支持空张量退化（shape 含 0 维、元素数为 0）的算子搭 aclnn ST 时的守卫清单，覆盖设备分配、上载拷贝、张量描述符、比对器、oracle、用例语义六个环节。
- 实测于 Ascend 950PR 与 950（CANN 9.0.0-beta.2、9.1.0、9.2.0），四条独立算子链路复现同一分配根因。0 维 `aclCreateTensor` 描述符与空张量 tiling 路由的行为在 950PR 实测，其他平台按机制推断迁移。
- 不覆盖 kernel 直调用例；非连续布局的 physicalSize 计算需按 strides 展开，未涉及。

## 要点

**失败签名先认。** 空张量用例在按正维度搭的测试桩上必挂，挂点集中在脚手架而非算子：

| 失败签名 | 根因 |
| --- | --- |
| `创建 x tensor 失败` | 对 byteSize=0 直接 `aclrtMalloc(deviceAddr, 0, ACL_MEM_MALLOC_HUGE_FIRST)` 不返回 ACL_SUCCESS；CANN 9.1.0 实测报 ACL error 100000（参数非法），确切错误码与官方最小分配约束未查证 |
| `GetWorkspaceSize 失败: 161001` | 0 元素张量的 `aclCreateTensor` 把 storageDims 传了 nullptr，描述符不完整被参数校验拒绝 |
| 段错误 EXIT=139 | 自写 oracle 的归约循环以非归维乘积为边界，空乘积等于 1 使循环体执行并读空 vector 的 x[0] |
| 比对器 `null pointer input` | null 检查先于 size==0 执行；空 vector 的 data() 合法返回 nullptr，被误判非法输入 |
| `RuntimeError: max(): Expected reduction dim ... numel() == 0` | Python 比对器对空张量直接取 max 崩溃 |

同用例 Mock 模式通过、UT 通过，失败点与算子空张量语义无关；manifest 装载校验用 `< 1` 拒掉 0 维也是同族问题，应改 `< 0` 放行合法退化。

**六处守卫。**

| 环节 | 守卫 | 说明 |
| --- | --- | --- |
| 分配 | 0 字节占位（32B、64B、1B、1 元素均实测有效，非官方最小值）或跳过分配 | 占位字节不参与计算与比对，描述符 shape 仍携带真实 0 维 |
| 拷贝 | `bytes > 0` 才调 `aclrtMemcpy`；destMax 用 allocSize、count 用 byteSize | 空 vector 的 data() 可为 nullptr；分配与拷贝守卫必须成对，有链路 memcpy 有守卫而 malloc 没有，同样挂 |
| 描述符 | storageDims 恒传 shape，0 元素也不例外 | 传 nullptr 会触发 161001 |
| 比对器 | C++ 的 size==0 短路放在 null 检查之前；Python 的 numel()==0 入口短路 | size==0 时无需解引用；null 检查保留在 size>0 路径，非空张量的 nullptr 仍是真非法输入；同文件 float 与 int 两条路径行为不一致本身就是缺陷信号 |
| oracle | 空输入在归约循环之前早退，入口判据用 N==0 而非 R==0 | N==0 同时覆盖 0 不在归约轴的空 tensor；空 axes（nAxes=0 全归约）的 golden 要展开为全归约，否则显示 1.0 假错 |
| 用例语义 | 空张量（shape 含 0 维）与空指针（nullptr 预期错误码）是两类用例 | 占位路线让两类用例在脚手架层天然可区分，nullptr 路线会把合法退化与非法输入混同 |

**三条已验证路线的取舍。** 占位分配让空张量用例走完整两段式调用链，0 维描述符被 `GetWorkspaceSize` 接受、空张量 tiling 路由真实执行，需要覆盖 kernel 空分支行为时用它；跳过分配加早返回完全不碰 NPU 执行，只关心调用链不挂、用例不误报时用；跳过分配但仍走全链路（nullptr 地址照常 `aclCreateTensor`）用于验证 host 侧空张量快速返回，前提是算子 host 与 kernel 双侧对空张量 early return，否则 nullptr 会在 kernel 侧解引用。选择时加第三个判据：测试矩阵里是否同时存在空指针类预期错误码用例。清理侧 `aclrtFree(nullptr)` 按 ACL 文档返回 ACL_SUCCESS，可无条件调用。

**空张量用例必须 Real 模式跑。** Mock 模式不过 aclrt 路径、比对用 output=golden 拷贝，既暴露不了也掩盖不住空张量问题；多条链路里空张量用例都是 Mock 过、Real 挂。定位段错误时用 `stdbuf -oL -eL ./test_aclnn` 拿崩溃前最后一条 PASS，区分 host 进程崩溃（oracle 或脚手架）与 device 侧异常。

## 验证与边界

- 失败侧实证跨四条独立链路：72 例中 2 条空 Tensor 用例挂分配（Mock 通过）、12 例中 1 例同型、另两条链路复现；修复后分别为 72/72、12/12、65/65 与 875/875 全过。
- oracle 空乘积越界为实测：`[0]` dim=-1 崩在 x[0]（EXIT=139）；`[0,4]` dim=-1 因 outerCount=0 不触发；`[4,0,8]` dim=1 会触发。修复后 Branch-2 13/13，含 `[0,0,0]` 与 `[0,2097152]`。只有非归约维不全为 0 的空 shape 才触发；oracle 用连续扁平下标加 N 边界则空输入天然不越界。
- host 侧 IsEmpty 快速返回与 op_api 的 totalElems==0 早退（workspaceSize=0、不启动 kernel）为已验证实现；含 0 元素语义的算子建议一开始就写全空早退，不要等 161001 再补。
- 多输出、带 workspace、inplace 语义的算子，输出与中间缓冲的保底分配要逐个补，守卫只示范输入加单输出。
- 空张量分支的退出码不应把红基线分支的预期失败放大成全局非 0；全空输出用例结构性通过、不构成红基线，见关联卡片。

## 来源与关联

- 来源：aclnn_st_empty_tensor_case_zero_byte_guards.md（`ops/ascendc/runbooks/validations/`），支持全部守卫点、三条路线取舍与失败侧实测。
- 全空输出用例不构成红基线与哨兵预填见 [红基线必须失败](red-baseline-must-fail.md)。
- Mock 与 Real 的证据边界见 [Mock 模式与 CPU 仿真的证据边界](mock-registry-comparison-gaps.md)。
- 比对器的 NaN 语义与阈值口径见 [自建 MERE/MARE 比较器的口径](comparator-relative-error-caliber.md)。
