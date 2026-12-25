---
title: TilingData 定义与注册的编译错误判别表：从报错文本到修复
summary: 新增或注册 TilingData 时的五类编译错：struct 只在 kernel 侧定义致 host 报 does not name a type；GET_TILING_DATA 首参误传类型名；GM_ADDR 标量被当结构体指针解引用；多分支用 REGISTER_TILING_DEFAULT 注册不同 struct 冲突；tilingdata_base.h 宏族须包 optiling 且已废弃，标准做法是普通 POD 加 REGISTER_TILING_DEFAULT。
use_when:
  - host 构建报 'XxxTilingData' does not name a type 或 was not declared in this scope
  - kernel 构建报 does not refer to a value 或 Only one default tiling structure can be configured
  - bisheng 报 member reference base type '__gm__ uint8_t' is not a structure or union
  - 报错行落在 tilingdata_base.h 内部，如 expected class-name before '{' token
platforms: [950, a2]
exec_model: []
scope: [host, kernel]
tags: [domain/tiling-data, symptom/compile-error, mechanism/tiling-data-layout, mechanism/macro-expansion, mechanism/namespace-lookup, api/GET_TILING_DATA, api/GET_TILING_DATA_WITH_STRUCT, api/REGISTER_TILING_DEFAULT, api/REGISTER_TILING_FOR_TILINGKEY, api/GM_ADDR, api/GetTilingData, tool/bisheng]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/tilingdata_host_kernel.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/get_tiling_data.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/gm_addr_tiling.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/register_tiling_default_struct.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/tiling_data_def_macros_need_optiling.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/begin_tiling_data_def_deprecated.md
---

# TilingData 定义与注册的编译错误判别表：从报错文本到修复

## 适用条件

- 覆盖自定义算子 TilingData 的定义、host 侧取用与 kernel 侧注册取数五类编译错。证据主要来自 Ascend 950（arch35）与 CANN 9.0.0 至 9.2.0 的算子仓构建；GM_ADDR 一条来自 Ascend 910B3（DAV_2201，a2 系列）CANN 9.0.0 的 bisheng 编译。
- 只覆盖编译期。tiling 数值算错、字段错位引发的运行期数据错乱只在相关条目里提示，不展开。
- 宏签名随 CANN 版本可能变化，使用前按当版头文件核对。

## 要点

**先按报错文本对号入座。**

| 报错文本（原样） | 阶段 | 修复 |
| --- | --- | --- |
| `'XxxTilingData' does not name a type` / `was not declared in this scope`，伴随 `no matching function for call to 'gert::TilingContext::GetTilingData<<expression error>>'` | host 构建 | host 可见头内同 namespace 再定义一份 struct |
| `no matching function for call to 'InitTilingData'` 加 `candidate template ignored`，或 `'Xxx' does not refer to a value` 加 `use of undeclared identifier` | kernel 构建 | GET 宏首参改传变量名，或换 GET_TILING_DATA_WITH_STRUCT |
| `member reference base type '__gm__ uint8_t' is not a structure or union`（成片多条） | kernel 构建 | tiling 形参用 typed `__gm__` 指针，入口处 cast |
| `[message:Only one default tiling structure can be configured.]` | opbuild | 新分支改用 REGISTER_TILING_FOR_TILINGKEY |
| `expected class-name before '{' token` 落在 tilingdata_base.h 内部 | 宿主 opbuild | 宏块包进 namespace optiling；更推荐整体改纯 POD |

**struct 只在 kernel 侧定义。** host 侧 `GetTilingData<T>()` 要求 T 在 host 翻译单元是完整类型。kernel 侧 struct 头带 kernel-only 构造（含 kernel_operator.h 等），host 翻译单元吃不下，include 它没有出路。修法是在 host 可见头（算子公共 struct 汇总头，或 host tiling 类自己的头）内同 namespace 再定义一份，字段顺序与类型逐字一致，两侧靠翻译单元隔离避免重定义。常量同理：host tiling 用到只定义在 kernel 头的常量（如 `constexpr uint32_t BLOCK_BYTES = 32`）时，在 host 侧头补同语义常量，两边口径必须一致，否则对齐值与 kernel 布局错位。字段不一致编译能过，运行期拿到错值更难查。探针：`grep -rn "struct <TilingData名>" op_host/ op_kernel/` 确认两侧各有一份。

**GET_TILING_DATA 的两种形参表。** `GET_TILING_DATA(data, ptr)` 两参，首参是变量名；带类型名的是 `GET_TILING_DATA_WITH_STRUCT(T, data, ptr)` 三参。首参传类型名时，宏展开声明同名变量遮蔽类型，`InitTilingData<HistogramTilingData>` 的模板实参解析成变量，报 `candidate template ignored: invalid explicitly-specified argument for template parameter 'T'`；给两参宏套三参则报 `does not refer to a value` 加 `use of undeclared identifier`。判据是 `expanded from macro` 行里 `&<首参>` 取地址，证明首参按变量名使用。两种取法都要先 `REGISTER_TILING_DEFAULT(T)`。两参展开得到指针、三参得到结构体值，向 kernel 类 `Init(..., const T* tilingData, ...)` 传参时前者传 `tilingData`、后者传 `&tilingData`，混用不调整取址会连锁报错。

**GM_ADDR 标量不可解引用。** Kernel 直调入口的 `GM_ADDR tiling` 展开为 `__gm__ uint8_t` 单字节标量，函数体内直接 `tiling->field` 报成片（例中 12 条）同一根因的 `member reference base type '__gm__ uint8_t' is not a structure or union`。官方模板的写法是 Init 形参用 `const __gm__ AddTilingData* tiling`、入口处 `(__gm__ AddTilingData*)tiling` 显式 cast。函数体内对 GM_ADDR 标量再 cast 到指针同样被 bisheng 拒绝；改 `__aicore__`/`__vector__` 限定符不是出路，实测两者都能编，根因在标量被当指针。最稳做法是入口直接声明 typed `__gm__` 指针形参。aclnn 注册算子的 tiling 经 GetTilingData 下沉，不走 GM_ADDR 入口，无此问题。

**default 注册槽位只有一个。** `REGISTER_TILING_DEFAULT(T)` 把 T 注册为整个算子唯一的 default tiling 结构；多条 `if constexpr` 分支编译期全部实例化，两条分支注册不同 struct 即报 `[message:Only one default tiling structure can be configured.]`，binary 生成中断。新分支用自己的 struct 时改用 `REGISTER_TILING_FOR_TILINGKEY(<key 字符串>, T)`，key 与既有分支严格不重叠，host 侧 GetTilingKey 与 kernel 侧 key 字符串一字一致；既有分支不必跟着改。

**tilingdata_base.h 宏族：先包 optiling，再考虑弃用。** `BEGIN_TILING_DATA_DEF`/`TILING_DATA_FIELD_DEF`/`END_TILING_DATA_DEF`/`REGISTER_TILING_DATA_CLASS` 展开引用的 TilingDef、FieldInfo、CheckAlignAndGenPlaceHolder、CTilingDataClassFactory 都声明在 namespace optiling 内，宏块裸放全局作用域就报落在头文件内部的 `expected class-name before '{' token` 与 `'CheckAlignAndGenPlaceHolder' was not declared in this scope`；头文件注释示例恰恰没写命名空间，照抄即踩坑，包进 `namespace optiling { ... }` 宿主侧即可编过。选型上不应走到这一步：CANN 9.1.0 内置算子语料里 `REGISTER_TILING_DATA_CLASS` 使用计数为 0，内置算子参考头明令禁用该宏族，adv_api 头里的旧宏风格属 CANN 自身代码路径不可照抄。标准做法是平凡 POD struct（定宽标量、定长数组、默认初始化器，不用位域与非平凡成员）加 kernel 入口 `REGISTER_TILING_DEFAULT`：注册机制由设备侧编译单元生成 `.ascendc_tiling.<struct>` ELF 段，编译管线读出结构体大小，不依赖字段描述宏。同一份 tiling.h 还被 kernel 侧 include 时，宏族在 kernel 侧另报 DT_* 宏冲突，彼时应整体改纯 POD。构建后 grep `do not registe tiling struct` 做注册门槛检查，POD 加 REGISTER_TILING_DEFAULT 路径实测无此告警。

## 验证与边界

- host/kernel 双定义：950（arch35）构建验证，host 库链接成功，未上板运行；a2/a3 未构建，机制推断可迁移。
- GET 宏：主证据 950 加 CANN 9.1.0 的受控切换实验（三参失败、两参与 WITH_STRUCT 均通过并完成包安装）；910B（a2，CANN 8.5.0-beta.1）为历史证据，同两参形态；"指针与值"的形态差异由连锁报错与传参切换推证，未逐行展开宏体。
- GM_ADDR：a2（910B3/DAV_2201/CANN 9.0.0）实测，改 typed 指针后构建通过；3510 的 RegBase/SIMT 入口约定未验证，结论不外推。
- default 槽位：950 构建验证，改 REGISTER_TILING_FOR_TILINGKEY 后报错消失、binary 恢复生成，未上板。
- 宏族命名空间：950 宿主侧 CANN 9.1.0 验证；"包 optiling 后端到端可用"未继续验证（该工程最终改纯 POD）。宏族废弃的裁定基于 9.1.0 语料检索与内置算子参考头注释，升级后需重新检索。
- `do not registe tiling struct` 告警与注册缺失的对应关系未完全追清，只把它当门槛信号用。

## 来源与关联

- 来源：tilingdata_host_kernel.md（host/kernel 双定义与常量双定义）、get_tiling_data.md（GET 宏形参表与遮蔽机制）、gm_addr_tiling.md（GM_ADDR 展开形态与 typed 指针修复）、register_tiling_default_struct.md（default 槽位冲突与按 key 注册）、tiling_data_def_macros_need_optiling.md（宏族的 optiling 命名空间要求）、begin_tiling_data_def_deprecated.md（宏族废弃与 POD 标准做法），均在 `ops/ascendc/runbooks/compilation/`。
- 共享 TilingData 头的 include 路径问题见 [host 编译找不到 op_kernel 下的 TilingData 头](host-tiling-struct-include-path.md)。
- tilingKey 与入口映射、逐 key 注册的运行期面见 [361001：tilingKey 与 funcEntry 的映射](../host-and-tiling/err-361001-tilingkey-funcentry.md)。
- 两份定义字段漂移后的布局契约见 [TilingData 改布局后须重编 kernel 并清理 kernel meta 缓存](../host-and-tiling/tiling-layout-stale-meta.md)。
