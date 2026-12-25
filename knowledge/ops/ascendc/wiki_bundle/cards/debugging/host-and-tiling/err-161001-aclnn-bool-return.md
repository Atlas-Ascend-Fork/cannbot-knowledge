---
title: aclnn 两段式接口恒返回裸 1：校验函数的 bool 返回值被当成错误码
summary: aclnnGetWorkspaceSize 恒返回 1，而 ACLNN 段错误码是 161001、161002、561101。根因是参数校验函数返回 bool，调用方用 CHECK_RET(ret == ACLNN_SUCCESS, ret) 比较：成功时 true 被 int 提升成 1 返回，失败时 CHECK_COND 写入的错误码被 bool 截断成 true。校验函数改返回 aclnnStatus 即修复。
use_when:
  - 全部用例在 GetWorkspaceSize 阶段失败，返回码是裸的 1，对不上 161xxx 或 561xxx 段
  - op_api 代码里没有任何地方显式 return 1，错误码表里查不到
  - 校验函数内部 CHECK_COND 失败时 return 161001，接口拿到的却是 1
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/aclnn-integration, symptom/wrong-result, symptom/device-error, mechanism/type-punning, technique/probe, api/CHECK_RET, api/CHECK_COND, api/ACLNN_SUCCESS, api/ACL_ERROR_INVALID_PARAM, error/161001, error/161002]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/checkparams_bool_ret_bare_error_1.md
---

# aclnn 两段式接口恒返回裸 1：校验函数的 bool 返回值被当成错误码

## 适用条件

- ops-registry-invoke 形态的自定义算子 op_api（aclnn L2 适配层），GetWorkspaceSize 接口使用 opdev 宏族 CHECK_RET、CHECK_COND、OP_CHECK 组织参数校验的代码。纯 C++ 类型错配，与算子无关。
- Ascend 950PR、CANN 9.1.0 实测闭环；CHECK_RET、CHECK_COND 的宏语义以该版本的 opdev 头文件为准，其他版本按机制推断，未验证。
- 不覆盖 kernel 侧代码，也不覆盖不使用"CHECK_RET 包 ACLNN_SUCCESS 比较"模式的调用方。

## 要点

**判别：裸 1 不属于 ACLNN 错误码段。** op_errno.h 里 ACLNN 段的错误码锚点是 ACLNN_ERR_PARAM_NULLPTR 161001、ACLNN_ERR_PARAM_INVALID 161002、ACLNN_ERR_INNER_CREATE_EXECUTOR 561101。一个 aclnn 接口恒返回 1、而代码里没有任何显式 return 1 时，第一怀疑是某个非 ACLNN 段的值被误当状态码返回，1 恰好撞上基础 ACL 层的 ACL_ERROR_INVALID_PARAM：

```bash
grep -n "ACLNN_ERR" $ASCEND_HOME_PATH/include/aclnn/opdev/op_errno.h
export ASCEND_SLOG_PRINT_TO_STDOUT=1 ASCEND_GLOBAL_LOG_LEVEL=0
# 重跑测试，观察 OP 日志里 CheckParams 与 GetWorkspaceSize 的 errno
```

**机制链。** 典型组合是校验函数返回 bool、调用方按状态码比较：

```cpp
static bool CheckParams(...) {
    CHECK_COND(CheckNotNull(x, gamma, beta, y), ACLNN_ERR_PARAM_NULLPTR, "CheckNotNull failed");
    // ...
    return true;
}
auto ret = CheckParams(x, gamma, beta, numGroups, epsilon, y);
CHECK_RET(ret == ACLNN_SUCCESS, ret);
```

两个方向同时坏掉：校验全部通过时 return true，`ret == ACLNN_SUCCESS` 就是 `1 == 0` 恒为 false，CHECK_RET 把 ret（true）返回，bool 提升成 int 的 1；校验失败时 CHECK_COND 在函数内部 return 161001 或 161002，被 bool 返回类型截断成 true，错误码语义丢失。所以无论校验通过与否，接口都返回 1。

**处理：返回类型改 aclnnStatus。** 成功返回 ACLNN_SUCCESS，失败路径保留真实错误码；调用方的 CHECK_RET 不用改，它对 aclnnStatus 是正确写法：

```cpp
static aclnnStatus CheckParams(...) {
    CHECK_COND(CheckNotNull(x, gamma, beta, y), ACLNN_ERR_PARAM_NULLPTR, "CheckNotNull failed");
    // ...
    return ACLNN_SUCCESS;
}
```

CHECK_COND 本身是"失败即 return 错误码"的语义，返回类型换成 aclnnStatus 后这些宏原样工作，上层日志与调用方都能拿到 161001、161002 这类真实原因。在 bool 函数里使用 CHECK_COND，错误码必然被隐式截断，这条组合直接列为坏实践。

## 验证与边界

- 实测（950PR、CANN 9.1.0）：修复前 41/41 用例报 GetWorkspaceSize 失败: 1；改返回类型并重装后错误码迁移为 161002，证明校验链路开始真实生效，并暴露出当时真正的失败原因（epsilon 校验问题）。修后暴露的 161002 是独立根因，另见关联卡。
- 1 等于 ACL_ERROR_INVALID_PARAM 属基础 ACL 层，本次只观测到返回值恰好撞上该段，未另行核对头文件取值。
- CHECK_RET、CHECK_COND 的展开语义以 CANN 9.1.0 的 opdev 头为准，其他版本未验证。
- 排查时曾把算子包安装期的 libcust_opapi.so undefined symbol 报警当成返回 1 的原因，该符号由 libopapi.so 运行时解析，与本错误无关；真因在返回类型。

## 来源与关联

- 来源：checkparams_bool_ret_bare_error_1.md（`ops/ascendc/runbooks/compilation/`），支持裸 1 判别、机制链、aclnnStatus 修复与误诊记录。
- OP_CHECK 校验宏的另两类高频写错（花括号拆参、条件写反）见 [OP_CHECK 的两类高频写错](../compile-errors/err-161002-op-check-macro.md)；161001 另一种成因（校验函数用 nullptr 占位凑签名）见 [可选输入输出传 null 的占位约定](err-561103-optional-placeholders.md)。
