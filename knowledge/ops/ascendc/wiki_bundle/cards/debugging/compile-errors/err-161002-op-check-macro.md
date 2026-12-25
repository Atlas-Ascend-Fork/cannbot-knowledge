---
title: OP_CHECK 两类高频写错：花括号逗号拆参、校验条件写反拒掉所有合法输入
summary: OP_CHECK 断言第一参为真，条件为假才报错并返回。把 return {a, b} 放进第三参会被预处理器按顶层逗号拆成第 4 个实参；把 != 一类错误条件当断言会让所有合法输入在 GetWorkspaceSize 阶段统一报 161002，而真正非法的输入反而放行。判别靠 plog 行号与 must be X, got X 式自相矛盾日志。
use_when:
  - 编译报 macro "OP_CHECK" passed 4 arguments, but takes just 3，后面跟着 'OP_CHECK' was not declared in this scope
  - ST 全部用例在 GetWorkspaceSize 阶段统一报 161002，而 CPU golden 自测全部通过
  - plog 报 x dim must be 3, got 3 这类报错值本身满足要求的日志
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/aclnn-integration, symptom/compile-error, symptom/crash, mechanism/macro-expansion, technique/guard-check, api/OP_CHECK, api/OP_CHECK_IF, tool/plog, error/161002, error/161001, error/561101, error/561103]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/op_check_macro_brace_comma_arg_split.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/161002_op_check_condition_inverted.md
---

# OP_CHECK 两类高频写错：花括号逗号拆参、校验条件写反拒掉所有合法输入

## 适用条件

- op_api 层（L2 aclnn 接口与 L0 launcher）用 `OP_CHECK` 做入参校验的代码，两类写错分别发生在编译期与首轮 ST 联调期。
- 全部结论在 Ascend950PR 上多个算子工程上实测，CANN 9.1.0 与 9.2.0 均有命中；宏语义（`op_log.h` 展开为 `if (unlikely(!(cond)))`）在这两个版本一致，其他版本升级时先重读一次宏展开。
- 不覆盖校验宏对真正非法参数的正确拦截；`OP_CHECK_DTYPE_NOT_SUPPORT` 等专用宏的语义各自独立，见要点末尾。

## 要点

**先读宏语义再落笔。** `include/aclnn/opdev/op_log.h` 的定义是 `#define OP_CHECK(cond, log_func, return_expr)`，展开为 `if (unlikely(!(cond))) { log_func; return_expr; }`，即断言 cond 成立、不成立才报错返回。`OP_CHECK_IF` 传错误条件（op_host 的 InferShape/Tiling 里这么用是正确的），`CHECK_COND` 与 `OP_CHECK` 同为 `!(cond)` 触发。自查红线：`OP_CHECK` 第一参里出现 `!=`、`>`、`||`、`!` 开头的错误条件几乎必然写反，应写成 `==`、`<=`、`&&` 连接的期望条件。

**写错一：花括号内顶层逗号被拆参。** 返回 `std::tuple` 的 L0 API 把 `return {nullptr, nullptr}` 放进第三参时，预处理器在语法分析之前按未加括号的顶层逗号切分实参，花括号挡不住，宏收到 4 个实参：

```text
error: macro "OP_CHECK" passed 4 arguments, but takes just 3
error: 'OP_CHECK' was not declared in this scope   ← 连带误导，不要去补头文件
```

处理：返回 tuple 或含逗号 braced-init 的失败分支改显式 `if` 加 `OP_LOGE` 加 `return`；`return nullptr;`、`return false;` 无逗号，可继续用宏。把实参包进括号救不了：`return ({nullptr, nullptr})` 不是合法 C++ 语句，`std::make_tuple(nullptr, nullptr)` 仍含顶层逗号。这类报错在双输出算子的 L0 层成片出现，一个算子里 5 处调用点同型。

**写错二：校验条件写反。** 把 `!=` 当断言条件后，合法输入触发失败分支，非法输入全部放行。指纹是报错值本身合法：

| plog 原文形态 | 说明 |
| --- | --- |
| `x dim must be 3, got 3.` | got 的值满足要求，条件写反 |
| `y dtype must be INT8, got 2.` 且同帧 DFX 打印 `data_type = DT_INT8` | ACL_INT8 即 2 |
| `weight must be 3D, got dimNum=3` | 维度数合法仍被拒 |
| 加打印后 `IsSupported=1` 仍触发 | 判定函数没写错，宏极性写反 |

定位顺序：ST 全用例在 GetWorkspaceSize 阶段统一报 161002 且 CPU golden 自测通过时，先查 op_api 校验条件方向；`OP_LOGE` 不走 stdout，设 `ASCEND_GLOBAL_LOG_LEVEL=1` 后在 plog 里 grep `errno[161002]` 拿函数名与行号；`strings libcust_opapi.so | grep "must be"` 确认文案来自本算子而非环境。修复时逐条翻转为正向不变式（`GetDimNum() == 4`、`IsDtypeSupported(...)`、区间用 `>= 0 && <= 3`），不能全文件一刀切替换，`OP_CHECK(IsDtypeSupported(...))` 这类本来就正确的条件会被改坏。

**修复纪律。** 同一根因在同一文件成片出现（实测一轮 14 处、15 处），报错那条只是最先被合法输入撞上的；L2 与 L0 两个文件成对写反，只修第一处会以同型 161002 或派生的 561103（`check opResult != nullptr failed`）再次暴露，修复时整仓 grep `OP_CHECK` 逐条核对极性。修完必须重编译重装算子包再复跑，否则加载旧库误判修复无效。错误码速查（`op_errno.h`）：`ACLNN_ERR_PARAM_NULLPTR=161001`、`ACLNN_ERR_PARAM_INVALID=161002`、`ACLNN_ERR_INNER_CREATE_EXECUTOR=561101`、`ACLNN_ERR_INNER_NULLPTR=561103`。

**宏表核对与 UT 盲区。** 用前 grep 宏表确认名字：`grep -n "#define OP_CHECK" $ASCEND_HOME_PATH/<架构目录>/include/aclnn_kernels/common/op_error_check.h`；实测环境没有 `OP_CHECK_SAME_SHAPE`，正确名是 `OP_CHECK_SHAPE_NOT_EQUAL`（不相等才报错）。`OP_CHECK_NULL`、`OP_CHECK_DTYPE_NOT_MATCH`、`OP_CHECK_WRONG_DIMENSION` 等专用宏自带"坏值即报错"语义，勿随本卡翻转。条件反转下 UT 仍可能全绿（非法输入被后续检查兜住），op_api UT 要覆盖应拒绝与应放行两个方向；UT 里"合法参数返回 161002"的失败不要用 `SUCCEED()` 放松掉。

## 验证与边界

- 拆参写错在两个独立的算子工程（cummin 与 RoPE 双输出 L0 API）实测到编译闭环，修复后链接通过；该证据未上板。
- 条件写反在多个独立算子实测：修复前 ST 全量用例 161002、plog 自相矛盾日志，翻转后用例进入 kernel 执行阶段（CANN 9.1.0 与 9.2.0 均命中，覆盖 dtype、shape、属性区间、format、出参校验多种形态）。
- "L0 层宏不可见"基于一处包含链观察（同文件既报 4 参错误又报 not declared），未逐头排查缺失的传递包含；显式 if 写法不依赖该结论。
- 专用宏语义随 CANN 版本可能变化，跨版本使用前按宏表 grep 重新确认；UT 全绿的机制未验证到机制层。
- 161002 也可由真正非法的参数触发，此时拦截是正确行为，先看报错值是否合法再定方向。

## 来源与关联

- 来源：op_check_macro_brace_comma_arg_split.md（`ops/ascendc/runbooks/compilation/`），支持拆参机制、报错原文与显式 if 修法。
- 来源：161002_op_check_condition_inverted.md（同目录），支持宏语义、自相矛盾日志指纹与多个算子上的修复纪律。
- 校验函数的 bool 返回值被当错误码的相邻陷阱见 [aclnn 两段式接口恒返回裸 1：校验函数的 bool 返回值被当成错误码](../host-and-tiling/err-161001-aclnn-bool-return.md)；host 侧错误的证据保全与错误码分流见 [host runtime 故障排查：先固定最早失败与证据，再按返回码分流](../diagnosis-methods/host-runtime-evidence-routing.md)。
