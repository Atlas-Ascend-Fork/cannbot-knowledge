---
title: 标量输入在 tiling 阶段被拒：用例 shape 违约与 tiling rank 校验过严
summary: 标量（rank 0）输入引发的 tiling 失败有两类：用例给 role 为 scalar 的输入赋了非标量 shape，TilingFunc 的标量广播路径走不通，报 errno 561002 do tiling failed；算子自己在 PadAndSqueeze 之前做 raw rank 一致性校验，把合法的标量广播判成 GRAPH_FAILED。两者都发生在 tiling 阶段，kernel 未执行。
use_when:
  - 黑盒全量几乎全部 NO_OUTPUT，日志含 errno[561002] ... do tiling failed, ret is -1
  - torch adapter 测试报 softplus_v2_grad: rank(gradOutput)=0 != rank(self)=2 这类算子自打印
  - 标量输入在 spec 里声明 role: scalar，但用例 gen_data 赋了一维大 shape
  - 广播用例一方是 rank=0 标量、另一方是 [2,3] 张量，右对齐后本可广播却失败
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/tiling, domain/verification, symptom/wrong-result, mechanism/api-difference, technique/probe, technique/guard-check, api/PadAndSqueeze, api/OP_LOGE, api/NnopbaseExecutorDoTiling, tool/acl, error/561002]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/shape_561002.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/softplus_v2_grad_tiling_rank.md
---

# 标量输入在 tiling 阶段被拒：用例 shape 违约与 tiling rank 校验过严

## 适用条件

- 输入含标量（rank 0 或 shape 为 []、[1]）并参与广播的 aclnn 算子，tiling 阶段失败或广播用例被拒。
- 成因一（用例 shape 违约）在 Ascend950、CANN 9.0.0 实测；成因二（rank 校验过严）在 Ascend950PR 实测复现并取证到代码行，CANN 版本未记录。a2/a3 未验证，TilingFunc 的标量语义与广播契约跨平台推断一致。
- 只覆盖 tiling 阶段的 shape 与 rank 拒绝；输入本就是张量、TilingFunc 按 shape 处理时的 561002 另查他因。

## 要点

**先看报错来自框架还是算子自身。** 框架侧是 `errno[561002] OpName:[...] ... do tiling failed, ret is -1. ... Check NnopbaseExecutorDoTiling(executor) failed`，说明 TilingFunc 返回失败、kernel 未执行；算子侧是带算子名前缀的 OP_LOGE 文本（如 `rank(gradOutput)=0 != rank(self)=2`），说明是自己的校验主动返回 GRAPH_FAILED。两类成因的判别与处理：

| 信号 | 成因 | 处理 |
| --- | --- | --- |
| 几乎全部用例 NO_OUTPUT 且高度一致；golden 独立验证正常；spec 声明 role:scalar 而用例赋了一维大 shape | 用例数据违反算子标量语义 | gen_data 对标量输入只赋 [] 或 [1] |
| 仅标量对张量的广播用例失败；代码里 rank 一致性校验插在 PadAndSqueeze 之前 | raw rank 校验把合法广播判死 | 删校验，或改为右对齐后逐维兼容 |

**成因一：用例给标量赋了非标量 shape。** spec.yaml 把 `w_square_sum`/`g_square_sum`/`weight_decay`/`learning_rate` 声明为 `role: scalar`（synthesize shape 为 `[]` 或 `(1)`），TilingFunc 按标量语义实现 PadAndSqueeze 与 CheckBroadcastShape（标量广播到 w 的 shape）。黑盒用例 gen_data 给这些输入赋了一维大 shape 后，标量广播路径走不通，DoTiling 返回 -1，kernel 无输出。判别三步：读 spec 列出所有 role:scalar 输入及 synthesize shape；读用例 CSV/gen_data 的实际 shape；比对，非 `[]`/`[1]` 即命中。对照实验先排除 golden 侧（golden 独立验证返回正确 shape/dtype）与执行配置侧。大批用例高度一致地 NO_OUTPUT 是系统性 shape 不符的指纹，不是个别计算缺陷。生成用例后加一轮合规校验：标量输入 shape 不得超过一维、不得含多于一个元素。

**成因二：raw rank 一致性校验插错了位置。** 代码特征是在 GetShapeAttrsInfo 里、dtype 校验之后、PadAndSqueeze 之前插入了：

```cpp
    OP_CHECK_IF(raw_input_shapes_[0].size() != raw_input_shapes_[1].size(),
        OP_LOGE(ctx_->GetNodeName(), "rank(grad_output) != rank(self)"),
        return ge::GRAPH_FAILED);
```

三处证据表明这是冗余且自相矛盾的插入：aclnn API 契约要求 gradOutput 与 self 满足 broadcast 关系（右对齐、允许不同 rank）；同算子 InferShape 已按 numpy 广播右对齐前缀补 1；PadAndSqueeze 内部的 pad lambda 已用 `max_rank - s.size()` 个 1 对短 rank 左填充，tiling 流程本就能处理不同 rank。该校验把 rank=0 标量对 [2,3] 这类合法输入提前判死。修复方向是删掉这条校验、依赖 PadAndSqueeze；要保留防御性校验时，校验右对齐后逐维兼容（每维为 1 或两两相等），不要校验 raw rank 相等。

**历史限制与需求的辨析。** 旧 CANN TBE 实现（aclnnSoftplusBackward 一类）按历史行为对 rank 不同返回 GRAPH_FAILED，需求分析文档里可能把它写成"两输入 rank 不同则失败"。迁移到新 Ascend C 实现时，这是旧实现的限制记录，应标注为实现限制而非照抄成需求级校验，否则新实现无法满足 broadcast 契约、还与同算子 InferShape 自相矛盾。

**两类成因都别改 kernel。** 561002 与该 GRAPH_FAILED 都发生在 tiling 阶段，kernel 尚未执行，改计算链或 TilingFunc 公式无济于事；把大批 NO_OUTPUT 标成"已知问题/环境问题"放行同样掩盖了用例或校验缺陷。

## 验证与边界

- 成因一在 Ascend950、CANN 9.0.0 闭环：黑盒全量执行几乎全部 NO_OUTPUT 且高度一致，spec 的 role:scalar 声明与用例 shape 的不一致经代码与日志双侧取证。修复（gen_data 改标量 shape）的终版代码未逐字保存，判别结论可靠、修复后的通过率数字无记录。
- 成因二在 Ascend950PR 复现：581 用例中 3 个 L0「标量 rank=0 vs [2,3]」用例在 float32/float16/bfloat16 三 dtype 上全部报错，校验插入点取证到具体文件行；修复方向（删校验、依赖 PadAndSqueeze）只诊断到，未应用、未验证修复后通过。同跑的其余 117 例 L1 精度失败属另一现象。
- 561002 在本卡两条链之外还有成因（tiling 切分越界、workspace 超额、多 vendor 符号冲突等），本卡只覆盖标量 shape 与 rank 校验两类。
- a2/a3 未验证；其他 CANN 版本上 raw rank 校验是否已被框架吸收或 GetInputStride 类元数据是否可用，换版本先重新确认。

## 来源与关联

- 来源：shape_561002.md（`ops/ascendc/runbooks/compilation/`），支持成因一的机制链、判别三步与对照实验；softplus_v2_grad_tiling_rank.md（同目录），支持成因二的校验插入点取证、三处冗余证据与历史限制辨析。
- 561002 的另一类成因（多 vendor 同名 TilingFunc 符号互抢）见 [多 vendor 同名 TilingFunc 符号互抢](err-561002-tilingfunc-collision.md)。
- 输入元数据（stride）在 tiling 层不可得的另一族问题见 [非连续输入的 stride 与 AutoContiguous](err-561000-noncontiguous-stride.md)。
