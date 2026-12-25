---
title: aclnn 361001：tilingKey 到 funcEntry 的映射与逐 key 注册
summary: host SetTilingKey(N) 而 kernel 侧没有对应注册时 aclnn 报 361001。两个注册面都要核对：ASCENDC_TPL_SEL 按 SEL 位置映射 funcEntry，须含占位或按 UI_LIST 列全组合；tiling struct 面须对每个会下发的 key 写 REGISTER_TILING_FOR_TILINGKEY，表达式是字符串。无 TPL 的单 binary 算子走互斥路线：host 恒置 0。
use_when:
  - aclnn 调用行或 aclrtSynchronizeStream 报 ACLNN error 361001，GetWorkspaceSize 正常返回
  - 给 TilingFunc 加了 SetTilingKey(N) 后冒烟从全过变全挂，kernel 入口只有 REGISTER_TILING_DEFAULT
  - plog 报 BinaryGetFunctionByEntry failed 或 Value N for parameter funcEntry is invalid
  - 新增分支用例整批失败而既有 key 用例正常，或无报错但输出与另一分支公式逐位一致
platforms: [950]
exec_model: []
scope: [host, kernel]
tags: [domain/tiling-data, domain/kernel-launch, symptom/device-error, symptom/wrong-result, mechanism/tiling-data-layout, technique/probe, api/SetTilingKey, api/REGISTER_TILING_FOR_TILINGKEY, api/TILING_KEY_IS, api/ASCENDC_TPL_SEL, error/361001, error/RTS_BINARY_FAILURE]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/aclnn_361001_tilingkey_funcentry_sel_position.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/aclnn_361001_register_tiling_for_tilingkey_per_key.md
---

# aclnn 361001：tilingKey 到 funcEntry 的映射与逐 key 注册

## 适用条件

- 使用 `context->SetTilingKey(N)`（N 不恒为 0）做分支分派的 aclnn/AscendC 算子，含渐进式开发（TilingFunc 先行实现 key 编码、kernel 还是桩）的阶段。
- 实测集中在 Ascend950/950PR（arch35）的 CANN 9.1.0 与 9.2.0；a2/a3 未验证，SetTilingKey 与 ASCENDC_TPL 机制推断跨架构一致。
- 不覆盖 kernel 访问非法内存引发的 361001 类异常；也不覆盖 GE 图执行路径下未注册 key 的报错形态（未验证）。

## 要点

**先核对两个注册面，再定修复路线。** 运行时按 (OpType, tilingKey) 匹配 tiling struct 布局，并直接令 funcEntry 等于 tilingKey 查内核入口；tilingKey 不参与二进制选择（kernel json 的匹配串只含 dtype/format/implMode）。host 下发了一个 kernel 侧从未注册的 key，launch 即失败。判别动作：

1. 看报错位置：361001 在 aclnn 调用行是 launch 失败；507035 在 aclrtSynchronizeStream 是执行崩溃，按错误串里的调用点区分。
2. `cat` kernel 配置 json（`$ASCEND_OPP_PATH/opp/vendors/<vendor>/op_impl/ai_core/tbe/kernel/config/ascend950/<op>.json`）的 kernelList，看入口后缀集合。
3. 最小 A/B：TilingFunc 去掉 SetTilingKey 后通过、加上即挂，锁定 key 未注册。361001 是干净报错，进程不崩；同时观察到的段错误（exit 139）是另一个独立缺陷，分开归因。

| kernelList 形态 | 结论 | 修复 |
| --- | --- | --- |
| 只有 `_0`，host 传非 0 key | 单 binary 无 TPL，走互斥路线 | host 恒置 0，分支号写进 TilingData 字段 |
| 有 `_0.._N` 但缺某项 | SEL 部分实例化 | SEL 按 UI_LIST 列全组合 |
| 入口齐但 struct 只注册 default | tiling struct 面缺失 | 逐 key REGISTER_TILING_FOR_TILINGKEY |

**TPL 模板面：funcEntry 是 SEL 列表的位置。** SEL 紧凑按序（0..N 无空缺）时位置恰等于 KEY，KEY=N 必须放在 SEL 位置 N；KEY=0 留占位（运行时永不调用）。漏掉占位会让 tilingKey=1 命中 index 0 的其他组合。修复示例（struct.h）：

```cpp
ASCENDC_TPL_SEL(
    ASCENDC_TPL_ARGS_SEL(
        ASCENDC_TPL_UINT_SEL(KEY, ASCENDC_TPL_UI_LIST, TILE_WITH_AXIS_KEY_0)),
    ASCENDC_TPL_ARGS_SEL(
        ASCENDC_TPL_UINT_SEL(KEY, ASCENDC_TPL_UI_LIST, TILE_WITH_AXIS_KEY_1))
);
```

多属性组合用 UI_LIST 逐值列全（如 `ASCENDC_TPL_UINT_SEL(DROP_PAD_MODE, ASCENDC_TPL_UI_LIST, 0, 1, 2, 3)`），SEL 只实例化列表内组合。kernel 头需 include struct.h，使 ASCENDC_TPL 符号进入 tiling .so。未实例化 key 有两种表现：多数报 361001（plog 原文 `BinaryGetFunctionByEntry failed. Value 257 for parameter funcEntry is invalid ... ErrorCode=EE1001`、`rtsFuncGetByEntry:ErrCode=107000`）；个别会静默落到已实例化的 kernel，输出与错误分支的公式逐位一致（实测 key=513 落到 mode0 公式，MERE=4.66 对正确 golden），报错与静默错的用例分开归因。稀疏编码键（257/513/769 这类位段编码值）按编码值匹配而非列表位置，此时以 kernel json 实际键集对照，不能按位置推算。

**tiling struct 面：逐 key 写 REGISTER_TILING_FOR_TILINGKEY。** `REGISTER_TILING_DEFAULT(Struct)` 只把布局登记到默认 key 0；TilingFunc 会下发的每个 key 都要注册，桩阶段可共用同一 struct。宏第一个参数必须是字符串匹配表达式，写类型名或裸整数会编译失败：

```cpp
    REGISTER_TILING_DEFAULT(EuclideanNormTilingData);
    if (TILING_KEY_IS(1)) {
        REGISTER_TILING_FOR_TILINGKEY("TILING_KEY_VAR == 1", EuclideanNormTilingData);
        GET_TILING_DATA_WITH_STRUCT(EuclideanNormTilingData, tilingData, tiling);
    }
```

表达式写错时 op 编译报 `[errCode:EB0500] tiling struct match expression is wrong`。官方参照写法见 CANN 内置算子 avg_pool 的 apt 入口：default 注册加 TILING_KEY_IS 分支内逐 key 注册加 GET_TILING_DATA_WITH_STRUCT。

**无 TPL 的单 binary：host 恒置 0 是唯一配套路线。** kernel 没有任何 ASCENDC_TPL 声明时，编译只产出默认 `_0` 入口，kernel 源码里的运行时 if/else 不会被自动发现并产出 `_N` 入口；host 把设计语义的"分支号"透传给 SetTilingKey 必 361001 且输出全 0（kernelList 仅 `_0`，clean rebuild 后仍只 `_0`）。修复是 host `context->SetTilingKey(0)`，真实分支号写进 TilingData 字段、kernel 读字段分发。该路线与 per-key 注册互斥：声明了 SEL 后 host 恒置 0，非 0 入口永不命中。判别顺序固定为先看 kernelList 后缀集合，再对照 host 传入值。

**测试先行新 key 的两种预期失败的基线形态。** aclnn 形态：整批用例在 aclnn 调用行报 361001，同期路由到已实现 key 的边界用例全 PASS（顺带证明 host 路由没写错）；把新 key 并入入口分发后 361001 立即消失。白盒 kernel 模式形态：结果表中 `dyn_prec=RTS_BINARY_FAILURE` 且 precision_metrics 全空，执行日志报 `Kernel register failed. Expected symbol ... does not exist ... This is usually caused by wrong tiling key.`，没有比对数据，不是精度失败；有 stat_rel_err 数值的 FAIL 才走精度排查。归因按 dyn_tiling_key 字段分类，未实现 key 归后续分支任务。

## 验证与边界

- SEL 位置映射：TileWithAxis Branch-1（Ascend950 arch35、CANN 9.1.0）补占位与 KEY_1 后，json 出现 funcEntry_0/funcEntry_1，10/10 用例 bitwise 通过；SEL 按 UI_LIST 补齐 4 个 mode 后（Ascend950PR、CANN 9.1.0）全部 PASS（MERE 2.13e-08 到 4.13e-08）。
- tiling struct 逐 key 注册：EuclideanNorm 5 个 key（Ascend950PR、CANN 9.1.0）注册后冒烟 8/8、TilingUT 19/19；A/B 隔离证明非零 key 是唯一触发变量。
- 路线 A：CANN 9.1.0 与 9.2.0 两条独立 trace 验证，host 恒置 0 后 361001 全部消失、用例进入 kernel 执行。
- "funcEntry=SEL 位置"只在 SEL 紧凑按序时成立；SEL 顺序乱序（如 {2,1}）时按 kernel json 实际位置核对。静默落错 kernel 的 fallback 机制是从输出逐位一致推断的，未直接观测运行时选核逻辑。
- 另一结论称 TILING_KEY_IS 运行时分发在单 binary 下 host 置非零 key 可用（kernel 读框架传入的 g_tilingKey），该路线与恒置 0 路线未在同一工程对拍，采用前以本工程 kernelList 形态实测为准。
- 361001 在官方错误码表中的准确措辞未逐字核对，判读以实测报错行为为准；a2/a3 未验证。

## 来源与关联

- 来源：aclnn_361001_tilingkey_funcentry_sel_position.md（`ops/ascendc/runbooks/compilation/`），支持 funcEntry 位置映射、SEL 部分实例化的报错与静默形态、路线 A；aclnn_361001_register_tiling_for_tilingkey_per_key.md（同目录），支持 tiling struct 逐 key 注册、字符串表达式要求与 A/B 隔离法。
- REGISTER_TILING_DEFAULT 档位与 opParaSize 的另一类注册问题见 [TilingData 传到 kernel 被截断](err-561002-missing-setdatasize.md)。
- TilingKey 位域编码规则见 [ASCENDC_TPL 下 TilingKey 的位域编码](../../implementation/tiling-and-launch/ascendc-tpl-tilingkey-encoding.md)。
