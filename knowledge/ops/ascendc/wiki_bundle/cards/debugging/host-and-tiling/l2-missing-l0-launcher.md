---
title: aclnn 输出全零而直调探针通过：L2 缺 L0 调用，launcher list 为空
summary: 手写 L2+L0 的 aclnn 算子输出全零、kernel 直调探针却通过时，查 GetWorkspaceSize 是否在 Contiguous 后漏调 L0 算子。launcher list 为空时 CommonOpExecutorRun 不 dispatch 任何 kernel，输出保持初始零值且无任何报错；修复是补 INFER_SHAPE 加 ADD_TO_LAUNCHER_LIST_AICORE。
use_when:
  - aclnn 调用与流同步都返回成功，但非空张量用例输出全零
  - kernel 直调探针（<<<>>> 启动）在同一 NPU 上结果正确
  - "plog 里只有 register OP_IMPL : [Tiling][TilingParse]，看不到 tiling 函数的 OP_LOGI"
  - 手写 L2 骨架的 GetWorkspaceSize 里 L0 调用处还留着待实现注释
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/aclnn-integration, symptom/wrong-result, mechanism/executor-cache, technique/probe, technique/ab-compare, api/ADD_TO_LAUNCHER_LIST_AICORE, api/INFER_SHAPE, api/CommonOpExecutorRun, api/Contiguous, tool/plog, tool/acl]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/aclnn_l2_get_workspace_size_requires_l0_launcher_list.md
---

# aclnn 输出全零而直调探针通过：L2 缺 L0 调用，launcher list 为空

## 适用条件

- 手写 L2 与 L0 两层的 aclnn 算子（aclnn_exclude 类型，代码生成器不自动生成 L2）的骨架与联调阶段。
- 在 Ascend950PR（arch35/DAV_3510）、CANN 9.0.0 实测；launcher list 机制相同，a2/a3 推断可迁移，未验证。
- 不覆盖 aclnn_include 类型算子（L0 调用由代码生成器填入）；补齐 L0 调用后仍全零的情形另查编译目标架构与 TilingData 一致性。

## 要点

**判别：直调探针与 aclnn 框架调用成对验证。** kernel 直调探针（`<<<>>>` 启动）在同一 NPU 上结果正确（max_diff=9.31e-10 量级），证明 kernel 计算逻辑与二进制没问题；aclnn 路径全零则问题锁定在 host 调用链。这一对比是定位该根因的关键判别信号，联调第一轮就应成对执行。

**plog 佐证与一个误诊。** plog 里能看到 `Op type[ApplyAdamV2] register OP_IMPL : [Tiling][TilingParse]` 注册行，却看不到 tiling 函数的 OP_LOGI。此时别急着断定"tiling 函数未执行"：注册成功说明 tiling 已挂接，OP_LOGI 不可见多是日志级别或输出路径问题。真正未执行的是 kernel dispatch：tiling 注册了，kernel 从未被启动。

**机制：launcher list 为空则静默不 dispatch。** 两段式接口里，GetWorkspaceSize 负责把 L0 算子的 INFER_SHAPE 与 launcher 注册做完。骨架阶段在 Contiguous 处理后直接返回（留待实现注释），executor 的 launcher list 为空，`CommonOpExecutorRun` 据此不 dispatch 任何 kernel，输出 tensor 保持初始零值。launch 与流同步都返回成功、无任何报错，失败完全静默。

**修复：Contiguous 之后补 L0 调用。** L0 算子函数定义在 namespace l0op 内（`OP_TYPE_REGISTER` 之后），内部执行 INFER_SHAPE 配置分发信息，再 ADD_TO_LAUNCHER_LIST_AICORE 把算子加入 launcher list：

```cpp
namespace l0op {
OP_TYPE_REGISTER(ApplyAdamV2);

static aclnnStatus ApplyAdamV2(/* 输入输出张量 */, aclOpExecutor* executor) {
    L0_DFX(ApplyAdamV2, /* 参数 */);
    auto ret = INFER_SHAPE(ApplyAdamV2, OP_INPUT(/* 输入 */), OP_OUTPUT(varOut, mOut, vOut),
                           OP_ATTR(adamMode));
    if (ret != ACLNN_SUCCESS) {
        OP_LOGE(ACLNN_ERR_INNER_INFERSHAPE_ERROR, "InferShape failed.");
        return ret;
    }
    ret = ADD_TO_LAUNCHER_LIST_AICORE(ApplyAdamV2, OP_INPUT(/* 输入 */),
                                      OP_OUTPUT(varOut, mOut, vOut), OP_ATTR(adamMode));
    if (ret != ACLNN_SUCCESS) {
        return ret;
    }
    return ACLNN_SUCCESS;
}
}
```

GetWorkspaceSize 内在全部 Contiguous 之后调用该函数并把 executor 传入，再取 workspace 大小：

```cpp
    auto l0Ret = l0op::ApplyAdamV2(/* 连续化后的输入 */, varOut, mOut, vOut, uniqueExecutor.get());
    CHECK_RET(l0Ret == ACLNN_SUCCESS, l0Ret);
    *workspaceSize = uniqueExecutor->GetWorkspaceSize();
    uniqueExecutor.ReleaseTo(executor);
```

补齐后 launcher list 非空，kernel 正常 dispatch，实测小 shape 用例由全零转为通过（max_diff=2.98e-08）。

**骨架占位纪律。** L2 骨架里的"待实现"注释占位必须在进入联调前落实；带未实现占位跑 NPU 验证，暴露形态是静默全零而非报错，容易浪费排障时间。反方向检查也成立：看到全零先 grep GetWorkspaceSize 里有没有真实的 L0 调用，再怀疑 kernel。

**补齐后仍全零的下一步。** 依次查 kernel 二进制编译目标架构与 TilingData 结构一致性；这两类问题同样表现为 dispatch 后结果不对，但机制不同。

## 验证与边界

- 全部结论来自 ApplyAdamV2 算子迭代一骨架阶段（Ascend950PR、CANN 9.0.0）：修复前直调探针通过、aclnn 全部非空用例全零；补 L0 调用后小 shape 用例 var_out、m_out、v_out 全 PASS。
- 静默不 dispatch 的机制表述（launcher list 空、executor 无内容可执行）来自该 trace 的行为对照，未在 executor 内部层面直接观测列表内容。
- 大 shape 用例的端到端通过数据未在来源中给出；补齐后若仍全零，后续方向（编译目标架构、TilingData 一致性）只给了排查方向，未展开验证。
- a2/a3 平台未验证，机制推断可迁移。

## 来源与关联

- 来源：aclnn_l2_get_workspace_size_requires_l0_launcher_list.md（`ops/ascendc/runbooks/compilation/`），支持判别信号、机制与 L0 补齐配方。
- 输出异常值的分层探针链见 [输出垃圾值的分层探针](../diagnosis-methods/garbage-output-layered-probe-chain.md)。
- 同为"输出全零且无报错"的另一成因（单文件多 kernel 只注册一个 binary）见 [单文件多 kernel 只注册一个 binary](../../environment/build-and-package/multi-kernel-single-binary-registration.md)。
