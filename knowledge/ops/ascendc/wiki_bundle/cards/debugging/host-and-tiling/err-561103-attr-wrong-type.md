---
title: aclnn 561103 的属性读取错位：类型宽度与不透明布局两类根因
summary: GetWorkspaceSize 报 561103（ACLNN_ERR_INNER_NULLPTR）而属性值形态异常时，查属性读取链。标量属性按 OP_ATTR 调用点 C 类型宽度存储，GetAttrPointer<T> 不做类型校验，float 读 double 存储得错位值且指针非空；aclIntArray 只有前置声明，按 size 在前的直觉布局手解会读到 vtable 与指针垃圾。
use_when:
  - GetWorkspaceSize 返回 561103，errMsg 里形状或属性值是 -1e17 量级垃圾且用例间只差小常数
  - tiling 打印属性得 beta=0.000000 这类错位值，或 float 属性全垃圾而 int64_t/bool 属性正确
  - 改 GetAttrPointer 类型后 NPU ST 恢复但 UT 属性用例失败（或相反）
  - 对 aclIntArray 按 {size; values[]} 写 reinterpret_cast 辅助结构，或假设存在取值函数
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/aclnn-integration, symptom/wrong-result, symptom/precision-mismatch, mechanism/attr-type-mismatch, mechanism/type-punning, technique/probe, api/GetAttrPointer, api/OP_ATTR, api/aclGetIntArraySize, tool/acl, error/561103, error/EZ1001]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/561103_beta_float_graph_failed.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/561103_aclintarray_layout_misread.md
---

# aclnn 561103 的属性读取错位：类型宽度与不透明布局两类根因

## 适用条件

- 自定义算子的 op_api 或 Host TilingFunc 读取标量属性（GetAttrPointer）或 ListInt 属性（aclIntArray）的场景。
- 类型宽度错位两个独立算子在 Ascend950/950PR、CANN 9.1.0 实测（softplus_v2_grad 读侧、AdamW 与 GroupNorm 写侧加双路径）；aclIntArray 布局在 x86_64、CANN 9.1.0 实测。aarch64 与 a2/a3 未验证。
- 不覆盖 561103 的全部成因：广播张量存储秩不匹配导致 l0op::Contiguous 返回 nullptr 也报同一码，须用探针区分到具体返回 GRAPH_FAILED 的一步。

## 要点

**判别签名：垃圾值有结构，不是随机数。** 561103 是框架级 nullptr 笼统码，第一步看属性值的形态：

| 属性值形态 | 指向 |
| --- | --- |
| beta=0.000000（应 1.0/2.0），单个属性错位 | float 读 double 存储 |
| float 属性全垃圾（lr 应 0.001 实得 -518969491456.0），int64_t/bool 正确 | OP_ATTR 实参宽度与声明不一致 |
| 形状值 -1e17 量级、用例间只差小常数 | 指针被当值读，不透明类型布局错位 |

**读侧：GetAttrPointer 按 T 宽度读，无类型校验。** 标量属性按 OP_ATTR 调用点 C 类型的位宽落盘。L0 API 以 double 传 beta 时存储 8 字节，TilingFunc 用 `GetAttrPointer<float>(0)` 按 4 字节重解释得 0.0，`beta > 0` 校验失败返回 GRAPH_FAILED，l0op 返回 nullptr 后被 CHECK_RET 报成 561103。关键陷阱：存储是 double 时 GetAttrPointer<float> 返回非空但值错误的指针，用 nullptr 判断兜底不成立；"先 float 再 double 双兜底"的写法在 NPU 上永远走不到 double 分支，还会把已修复的问题引回来。探针一次定性：TilingFunc 里加 `fprintf(stderr, "DEBUG beta=%f\n", beta);` 重编重跑捕获 stderr，或在 tiling 函数里 OP_LOGI 配 `ASCEND_GLOBAL_LOG_LEVEL=1 ASCEND_SLOG_PRINT_TO_STDOUT=1` 跑一条用例。修复是按属性在 L0 API 的声明类型读，读后再 `static_cast<float>` 参与计算。

**写侧：OP_ATTR 实参类型必须与 op_def 声明严格一致。** aclnn 入参是 double 时直接透传会让 OP_ATTR 按 8 字节存储，而 op_def 声明的 Float 不约束这条直传路径，读取侧按声明类型读就错位。实测例：AdamW 类算子跨层重构（aclScalar 指针改直接标量）把实参变成 double，输出放大 4.63e16 倍（期望 0.67928763，实得 31428204145147904）。修复在写侧显式收窄：

```cpp
    OP_ATTR(static_cast<float>(lr), static_cast<float>(beta1), static_cast<float>(beta2),
            static_cast<float>(weight_decay), static_cast<float>(epsilon), step, maximize)
```

跨层重构后第一件事是核对全部下游消费点的类型宽度（Float 对 float、Int 对 int64_t、Bool 对 bool）。

**UT 与 NPU 的存储宽度可以不一致，两侧都要跑。** UT 框架按 `AnyValue::CreateFrom<float>` 的宽度存 4 字节，NPU 运行时按调用点类型存 8 字节。GroupNorm 实测：改 GetAttrPointer<double> 后 NPU 的 NaN 消失，但 UT 的 epsilon 用例失败（期望 0.001 实得默认 1e-5）。唯一可靠的对齐点是 OP_ATTR 打包处 cast 到声明类型，让两条路径自然一致；属性链改动后必须同时跑 NPU ST 与 UT，单跑一边检不出宽度不一致。

**aclIntArray 手解布局：先探针实测，不按直觉猜。** 公开头文件只有前置声明，公开 API 仅 create/size/destroy，没有按下标取值的函数；假设 `aclGetIntArrayValue` 存在会在编译期报 `was not declared in this scope`。x86_64、CANN 9.1.0 实测布局是 offset 0 vtable 指针、offset 8 `const int64_t* data`（指向值数组，非内联）、offset 16 uint64_t size。按 `{uint64_t size; int64_t values[]}` 写 repr 会把 vtable 与 data 指针的位组合当元素值读出，垃圾形状参数触发 InferShape 判空失败报 561103，errMsg 形如 `AclNN_Parameter_Error(EZ1001): H_out(1) or W_out(-101169876662129144) <= 0`。探针方法：`aclCreateIntArray` 构造已知值（如 {111,222,333,444}），dump 前 64 字节并解引用指针验证；编译须补 `-lnnopbase`。修复是 repr 按 `{vtable; data; size}` 定义、经 data 指针读值，读前先用公共 `aclGetIntArraySize` 校验长度防越界。

```cpp
    struct AclIntArrayRepr {
        void* vtable;
        const int64_t* data;   // 实际内存布局（x86_64, CANN 9.1.0）
        uint64_t size;
    };
```

手解内部布局是兜底路线：能用框架侧属性传递（如 NnopbaseAddIntArrayAttr 路径）时优先框架路径；兜底代码必须带版本锚点注释，升级或换架构须重跑探针。`data[index]` 无内建边界检查。

**别只查空指针。** 见到 561103 去逐个排查 l0op 调用链哪个返回 nullptr，真实失败点常在属性值被读坏后的下游报错；先看 errMsg 里的垃圾数值模式，再用探针打印 tiling 实际读到的值。

## 验证与边界

- 读侧（softplus_v2_grad，Ascend950、CANN 9.1.0）：fprintf 观测 beta=0.000000，改 GetAttrPointer<double> 加 static_cast<float> 后 12/12 冒烟通过、561103 消失。
- 写侧与双路径（AdamW、GroupNorm 两个独立算子，Ascend950PR、CANN 9.1.0）：AdamW 修复前 12/12 失败且实际值为期望的 4.63e16 倍，tiling 标量硬编码后全 PASS 实锤 tiling 数据错，OP_ATTR 收窄后 11/12 通过（余 1 例独立问题）；GroupNorm 终态 UT 19/19、ST 35/35。float 兜底失效由"NPU NaN 复现 26 通过/9 失败"的受控对照证实。
- 布局（Conv2d 类算子，x86_64、CANN 9.1.0）：探针实测 offset 8 指针解引用得 111/222/333/444、offset 16 为 size=4；修复后全量 ST 50/50 PASS。aarch64 未验证；aclBoolArray、aclFloatArray 同类不透明类型未逐一探针，机制推断相同、布局须各自实测。
- CANN 版本升级可能改变字段顺序或新增字段，也可能提供公开取值 API；届时整体替换手解方案。
- int64_t/bool 属性在两个独立算子中均不受影响，前提是实参类型恰好与声明一致；换类型编码时同样核对。

## 来源与关联

- 来源：561103_beta_float_graph_failed.md（`ops/ascendc/runbooks/compilation/`），支持读侧错位、写侧 OP_ATTR 契约与 UT/NPU 双路径结论；561103_aclintarray_layout_misread.md（同目录），支持 aclIntArray 实际布局、探针程序与值级校验写法。
- 新增输入 dtype 时的全链类型联动清单见 [新增输入 dtype 的联动检查清单](err-561103-dtype-linkage-check.md)。
- aclnn 返回码被错读的另一形态见 [aclnn 返回裸 1：校验函数 bool 被当状态码](err-161001-aclnn-bool-return.md)。
