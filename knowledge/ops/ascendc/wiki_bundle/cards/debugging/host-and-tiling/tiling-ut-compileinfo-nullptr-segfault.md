---
title: Tiling UT 的 compileInfo 传 nullptr 无声段错误，传非空空结构体的地址
summary: Tiling UT 的用例在框架层无差别段错误时，先查 TilingContextPara 的 compileInfo 槽位：传 nullptr 会让框架拿到空上下文，崩点随 CANN 版本漂移且无报错输出。修复为定义与算子一致的空 CompileInfo 结构体静态实例并传其地址；构造函数的 nullptr 默认值不可当作可以不传的许可。
use_when:
  - "Tiling 首条用例 Segmentation fault (core dumped)，退出码 139，无任何 gtest 失败详情"
  - "InferShape 套件全过，崩点在 SetPlatformRes 或 GetContext 附近，预期失败用例同样崩"
  - "构造 TilingContextPara 时 compileInfo 参数写了 nullptr 或留了默认值"
  - "修复后抛 C++ exception not found <OpName>，UT 可执行找不到被测符号"
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/verification, symptom/crash, mechanism/address-space, technique/bisect, technique/probe, api/TilingContextPara, api/GetPlatformInfo]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/tiling_ut_compileinfo_nullptr_segfault.md
---

# Tiling UT 的 compileInfo 传 nullptr 无声段错误，传非空空结构体的地址

## 适用条件

- op_host Tiling 单元测试：`gert::TilingContextPara` 加 tiling_case_executor（faker 框架）在 x86_64 主机执行，动态加载或链接 op_host 代码。InferShape UT 不涉及，`InfershapeContextPara` 没有 compileInfo 槽位。
- 在 950（含 Ascend950PR 目标）host 侧 UT 上验证，CANN 9.2.0 与 9.1.0 的多个独立算子（卷积、MlaProlog 类、argmax、SwiGlu、TopK、ApplyAdamW 类）复现同一根因并修复闭环。aarch64 主机未验证。
- 被测 tiling 真实消费 compile info 内容（TilingParse 填充的真实结构）时，空占位结构体不够，需按真实结构构造；实测算子的 tiling 只用 `GetPlatformInfo()` 而不读 compile info 内容，空 struct 即可走通。

## 要点

**判别：崩在框架公共路径，与用例内容无关。** 无论用例应成功、还是应在参数校验处失败（比如 groups 不等于 C 时应返回 GRAPH_FAILED），都在 `ExecuteTiling` 内部崩、没有任何 gtest 失败输出，崩点就在算子 tiling 逻辑执行之前。第一怀疑对象是公共入参 compileInfo、platformInfo、coreNum，不要先查算子 tiling 代码。

**gdb 不可用时的定位法。** 容器里 ptrace 常受限（`ptrace: Operation not permitted`），直接改用插桩：`ExecuteTiling` 前后打点确认崩在 executor 内部；再把 faker 的 DO_TILING 宏手工展开成带 `[DBG] n:` 步骤打印的等价实现，崩溃落在哪两条打印之间，问题就在那一步。辅助排除：最小程序打印 `sizeof(fe::PlatFormInfos)`（正常 24 字节）排除 ABI 不一致；补 `ASCEND_OPP_PATH`、`FMK_PLATFORM_INFO_PATH` 无效则排除环境缺失。观测到的崩点有两种形态：

- `GetContext()` 返回 nil：Build 表面成功、不抛异常也不返回错误码，下一条 `GetPlatformInfo()->SetPlatformRes(...)` 解引用空指针即崩。
- 崩在 `GetPlatformInfo()` 调用内部：测试里加的空指针保护拦不住。

**机制。** CANN 9.2.0 头文件（exe_graph/runtime/tiling_context.h）里 `GetPlatformInfo()` 依赖 compileInfo 槽位非空才能取到 PlatFormInfos，compileInfo 为 nullptr 时该路径返回 nullptr；faker 宏对返回值直接调 `SetPlatformRes`，没有空检查。9.1.0 观测到的是 `Build()` 对 null compileInfo 静默返回空 holder 的行为级形态。判别以 compileInfo 槽位是否非空为准，不依赖具体崩溃行。

**修复：传非空空结构体的地址。**

```cpp
// 与 op_host tiling.cpp 中的 CompileInfo 定义一致；tiling 不读其内容时为空即可
struct DummyCompileInfo {};
static DummyCompileInfo g_compileInfo;   // 静态存储期，不传临时对象

gert::TilingContextPara para(
    OP_NAME, inputs, outputs, attrs,
    &g_compileInfo,          // compileInfo：必须非空，空 struct 也行
    coreNum, ubSize, TILING_DATA_MAX_SIZE);
```

参考样例 add_example 传的就是空结构体实例的地址。决定性单变量对照：同一探针仅切换 compileInfo 实参，传 nullptr 时 `GetContext()` 恒为 0，换成 `&g_compileInfo` 立即返回有效指针。

**两个伴生坑。**

- 调试中注释掉 `platformInfo.Init()` 会让段错误消失，形成已修复的假象，但 tilingFunc 返回 4294967295（GRAPH_FAILED）。Init 负责 SoCInfo、version 等平台资源加载，跳过它则 tiling 内的平台查询失败。
- 修复 compileInfo 后抛 `C++ exception "not found <OpName>"`：UT 可执行与被测 op_host .so 是两个构建目标，make 测试目标不连带构建被 dlopen 的 .so，须显式构建该目标。

## 验证与边界

- 修复前各 trace 一致呈现：Tiling 首用例即段错误、退出码 139；修复后同一套用例全量通过（多次闭环分别为 27/27、12/12、8/8 等），TilingKey、BlockDim、WsSize 正常输出。
- 崩点形态随 CANN 版本与 faker 宏版本变化：9.1.0 观测到 GetContext 返回 nil 与 GetPlatformInfo 内部崩两种；9.2.0 的 null-return 路径为头文件原文。换版本后先按 compileInfo 非空核对，再对崩点。
- 一条 trace 首跑单跑一条 InferShape 用例也在 `[ RUN ]` 后崩溃，修复 tiling 侧后该套件恢复；是否同槽位未做单变量隔离，不外推 InferShape 受 compileInfo 影响。
- `GetLibApiWorkSpaceSize` 返回 4294967295（哨兵值）在 UT 运行中出现，但 tilingRet 为 0 且用例通过，语义未追查。
- 头文件机制取自 9.2.0；9.1.0 的 gert/metadef 为闭源 .so，只有行为级证据。

## 来源与关联

- 来源：tiling_ut_compileinfo_nullptr_segfault.md（`ops/ascendc/runbooks/validations/`），支持判别信号、两种崩点形态、单变量对照探针与修复配方。
- 平台参数如何 mock 进核数与 UB 查询见 [UT mock 平台参数怎么喂进 GetCoreNumAiv 与 UB](tiling-ut-mock-platform-resources.md)。
- 可选输入槽在 UT 直调层的另一种段错误见 [Tiling UT 的可选输入](err-561103-ut-optional-encoding.md)。
