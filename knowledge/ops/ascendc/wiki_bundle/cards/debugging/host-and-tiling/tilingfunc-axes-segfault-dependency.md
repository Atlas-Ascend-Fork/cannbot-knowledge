---
title: TilingFunc 读输入数据段错误：placement 决定 GetData 能不能解引用
summary: TilingFunc 是 host 回调，aclnn 路径的输入张量多为 kOnDeviceHbm，GetData 返回设备地址，解引用即段错误 exit 139，而 UT 用 host 缓冲构造全绿。判别用 placement 探针；修复三条路线：组合注册 TilingInputsDataDependency 加 HostInputs 让框架 D2H，dlsym 手工拷贝兜底，或把计算搬到 kernel 读 GM。
use_when:
  - aclnn ST 第一个用例 Segmentation fault（exit 139）且无任何框架报错，同机对照算子正常
  - TilingFunc 里有 GetInputTensor(i)->GetData<T>() 一类的解引用
  - UT 全绿但上板 ST 全崩，或 ST 输出全 0 而 golden 正常
  - 单独声明 .TilingInputsDataDependency({i}) 或 .HostInputs({i}) 后 tiling 仍拿到设备地址
platforms: [950]
exec_model: []
scope: [host, kernel]
tags: [domain/aclnn-integration, symptom/crash, symptom/wrong-result, mechanism/address-space, technique/probe, technique/guard-check, api/GetInputTensor, api/TilingInputsDataDependency, api/HostInputs, api/GetData, api/aclrtMemcpy, tool/acl]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/tilingfunc_axes_segfault.md
---

# TilingFunc 读输入数据段错误：placement 决定 GetData 能不能解引用

## 适用条件

- 归约、动态 shape 类算子的 host TilingFunc 需要按 axes、scalar 张量等数据相关输入的实际值切分时。
- 机制与三条修复路线在 Ascend950/950PR 上实测：崩因初测于 CANN 9.0.0-beta.2，placement 机制、组合注册与路线对比在 CANN 9.1.0 经三条独立联调复现。a2/a3 未验证，不得据 950 结果推断其他平台的 GetInputTensor 返回契约。
- 不覆盖 kernel 执行期崩溃与 tiling struct 注册类 361001；只覆盖 host 侧解引用输入数据这一族。

## 要点

**先确认崩在 tiling 的数据读取，再验 placement。** 指纹：aclnn ST 首个用例 exit 139，plog 里 DoTiling 都没写完、一条用例输出都没有（tiling 崩溃带崩整个执行器进程）；同机已知正常算子对照正常。隔离链可复用：同机对照算子排除环境，git stash 回退可疑变更复跑锁定回归源，再把 TilingFunc 最小化二分（纯桩、桩加写 TilingData、桩加 SetTilingKey、完整实现四个版本）收敛到"读张量值"，最后 grep 每个 GetData 解引用点核对守卫。附加排除项：强制 tilingKey=0 仍崩排除 key，usedCoreNum=1 单核仍崩排除多核 blockDim。

**机制：placement 决定 GetData 能不能解引用。** aclnn 路径的输入张量由 aclrtMalloc 加 aclCreateTensor 创建，placement 是 kOnDeviceHbm，`GetData<void>()` 返回设备地址；TilingFunc 在 host 进程运行，解引用即段错误。TilingUT 用 host 缓冲构造（kOnHost），同一份读值代码在 UT 正常运行，这是"UT 绿、上板崩"的形态根源。判别用 placement 探针，一次跑通定性：

```cpp
    const auto* t = context->GetInputTensor(1);
    fprintf(stderr, "[TILING-DIAG] placement=%d isOnHost=%d dataPtr=%p\n",
        t ? (int)t->GetPlacement() : -1,
        (int)(t && gert::TensorPlacementUtils::IsOnHost(t->GetPlacement())),
        t ? t->GetData<void>() : nullptr);
```

实测输出 `placement=0 isOnHost=0 dataPtr=0x120000018000`，设备地址段。两个反直觉事实：头文件文档写"未配置数据依赖时返回 nullptr"，实测返回的是真实设备地址；`OP_CHECK_NULL_WITH_CONTEXT(data)` 兜不住，指针形态有效、数据无效，解引用直接段错误，没有优雅返回的机会。`dataPtr != nullptr` 不是安全判据。

**修复路线一（推荐）：组合注册让框架做 D2H。** `.TilingInputsDataDependency({1})` 表达"tiling 要读该输入"，`.HostInputs({1})` 触发框架在 tiling 前把输入拷到 host，两者并存注册后 placement 变 host 可读，实测 60/60 用例通过：

```cpp
IMPL_OP_OPTILING(BenchNoHarnessForeachNorm)
    .Tiling(BenchNoHarnessForeachNormTilingFunc)
    .TilingParse<CompileInfo>(TilingParseForForeachNorm)
    .TilingInputsDataDependency({1})
    .HostInputs({1});
```

单声明不物化是关键边界：单独 `HostInputs({1})` 或单独 `TilingInputsDataDependency({1}, TILING_ON_HOST)` 时，plog 可见 vendor 注册行（`[Tiling][HostInputs]` 等），但 GetInputTensor 仍返回设备地址，ST 仍全 0。注册成功不等于执行期物化，判别以 placement 探针为准。已验证范围是 aclnn 单算子路径加单输入 `{1}`；GE 图模式与多输入 host 化（`HostInputs({0,1})`）未验证。

**修复路线二（兜底）：dlsym 手工 D2H。** 注册路径不可用时（如 vendor 算子与内置算子重名、依赖声明被拒），host 张量直接解引用，device 张量用 `dlsym(RTLD_DEFAULT, "aclrtMemcpy")` 把小缓冲 D2H 拷到 host 再读；dlsym 惰性解析保证 tiling .so 在不链接 libascendcl 的上下文（如 TilingUT）也能加载，解析失败返回 GRAPH_FAILED 干净拒启。证据有分歧：一条 trace 实测通过，另一条 trace 的 dlsym 变体曾 60 秒挂起且机制未定位，此路线只作兜底并保留拒启出口。

**修复路线三：把数据依赖计算搬到 kernel。** 框架约束导致依赖无法声明时（如 ValueDepend 因 opbuild dtype 组合冲突被移除），把 TilingData 标量化为几十字节标量，host 只读 shape 与 dtype，kernel 用 DataCopyPad 从 GM 读数据、自行计算前缀和与切分表。前提是输入数据量在 device UB 预算内，超限时 tiling 显式 GRAPH_FAILED 拒绝；int64 输入的 UB 消耗翻倍，上限相应减半。

**守卫陷阱：非 host 就退空是错误路线。** 只加 IsOnHost 守卫止崩、非 host 一律按空 axes 走全规约兜底，会静默改变语义：pattern 变化导致 tilingKey 误判，路由到未实现的桩 kernel，输出全 0。判别口诀："UT 全绿、ST 全 0"先怀疑 tiling 拿到的输入与 UT 不同 placement，不是先怀疑 kernel；退空兜底已被实测证伪。

**回滚要核对生效。** 调试循环里构建输出重定向到 /dev/null 且用 `;` 串联后续命令时，构建连续失败无人察觉，几次"回滚后仍 139"实际跑的是旧的无守卫 .so，造成"回滚无效、另有根因"的误判。调试期构建必须看 exit code；安装到 OPP vendors 目录、运行期从该目录加载的工程形态尤其如此。

## 验证与边界

- 崩因以受控配对闭合：去掉 placement 守卫 build exit=0 后 run exit=139，两次独立复现；恢复守卫后 build exit=0、run exit=0（基线失败数不变、无崩溃）。原始观测在 CANN 9.0.0-beta.2，未采集 core dump 栈级证据。
- 组合注册：foreach 类标量张量输入算子（CANN 9.1.0、Ascend950PR）修复前 ST Real 60/60 `signal=11`，注册后 60/60 PASS、UT 24/24。单声明不物化在三条独立 trace 一致复现。"HostInputs 使 placement 变 host"的机制是推断（探针通过与直接读取分支生效间接支持），修复后 placement 实际取值未直接观测。
- dlsym：EuclideanNorm trace 通过（修复后 maxRel=9.929e-08），另一 trace 挂起，同符号不同次实验的结果分歧未定位。
- 路线三：MoE 重排算子修复前首个 Real 用例段错误，标量化后推进到正常比对，终态 ST 12/12、UT 30/30（含其他独立缺陷的修复）。
- kFollowing、kOnDeviceP2p 等其他 placement 组合未验证，修复只覆盖 host 与 device HBM 两种，其他 placement 走 GRAPH_FAILED 拒启。

## 来源与关联

- 来源：tilingfunc_axes_segfault.md（`ops/ascendc/runbooks/compilation/`），支持 placement 机制、探针、三条修复路线与守卫陷阱、回滚核对纪律。
- 桩阶段段错误与 507035 的分侧判别见 [接口桩阶段的 tiling 失败](err-507035-stub-tiling-uninit.md)。
- host 侧故障的证据保存顺序与错误分流见 [host 运行时故障的证据纪律](../diagnosis-methods/host-runtime-evidence-routing.md)。
