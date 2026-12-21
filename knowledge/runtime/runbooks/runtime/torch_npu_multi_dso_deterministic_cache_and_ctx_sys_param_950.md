---
type: Runbook
title: "多 DSO 自定义算子扩展：确定性静态缓存失步与 Context 级参数下发"
description: "在 PyTorch（torch_npu）混合确定性训练中，当自定义 C++/opapi 算子扩展将 deterministicAlgorithms() 缓存在 static/thread_local 变量或跨多个 .so 混用进程级 aclrtSetSysParamOpt 时，进程内动态切换 torch.use_deterministic_algorithms(True/False) 会导致扩展卡死在首次状态；给出每次下发动态读取、dlsym 优先调用 aclrtCtxSetSysParamOpt 及单进程三段切换校验方法。"
tags:
  - task.debugging
  - topic.precision
  - topic.implementation.api_layer.cpp_api
  - topic.implementation.resource_lifecycle
status: draft
sources: []
created_at: "2026-11-26T10:00:00Z"
updated_at: "2026-12-11T09:45:00Z"
platforms:
  - "950"
aliases:
- aclrtCtxSetSysParamOpt
- aclrtSetSysParamOpt
- ACL_OPT_DETERMINISTIC multi-DSO
---

# 多 DSO 自定义算子扩展：确定性静态缓存失步与 Context 级参数下发

> **适用平台与版本**：Ascend 950（`dav-c310` / `arch35`）、CANN 9.2、PyTorch + `torch_npu`；适用于单训练/验证进程同时加载多个自定义 C++ / `opapi` 算子动态库（`.so` DSO）并在运行期动态切换 `torch.use_deterministic_algorithms(True/False)` 的混合模式工程。
>
> **来源说明（2026-11-26）**：多 DSO 状态失步现象与修复验证来自 `Ascend 950` 自定义算子扩展实测，因原始工程代码暂无法匿名公开获取，本卡按治理规范以 `draft` 收录。

## 适用场景

- 训练或对比评测脚本在同一 Python 进程中交替执行确定性精度对账段（`torch.use_deterministic_algorithms(True)`）与高性能压测段（`torch.use_deterministic_algorithms(False)`）。
- 进程内除 `libtorch_npu.so` 外，还通过 `torch.ops.load_library` / `pybind11` 加载了一个或多个独立编译的自定义 Ascend C / ACLNN C++ 扩展 `.so`。

## 失步症状与双层根因

在单进程内执行 `det=True -> det=False -> det=True`（或反向切换）时，`torch.are_deterministic_algorithms_enabled()` 返回值已更新，但自定义算子仍表现为首次调用时的性能或非确定性抖动：

1. **根因一：扩展内部用 `static` / `thread_local` 首次初始化冻结了确定性状态**：
   许多自定义 C++ 包装为减少查询开销，写成 `static const bool sys_det = ...` 或仅在 `last_applied` 局部缓存变化时才下发，忽略了两件事：
   - 用户可在运行期随时调用 `torch.use_deterministic_algorithms(bool)` 翻转 `at::globalContext().deterministicAlgorithms()`；
   - 进程内其他 DSO（包括 `torch_npu` 自身的 `OpParamMaker` 或另一个自定义 `.so`）可能在同一 Context 上改写了底层 Runtime 的 `ACL_OPT_DETERMINISTIC` 参数，导致当前 `.so` 内部的私有 `last_applied` 缓存与真实 Context 状态失步！
2. **根因二：跨 DSO 混用进程级 `aclrtSetSysParamOpt` 与 Context 级 `aclrtCtxSetSysParamOpt`**：
   `aclrtSetSysParamOpt` 作用于进程级配置，而 `aclrtCtxSetSysParamOpt` 作用于当前线程绑定的活动 Context。当框架主线或其他扩展已在当前 Context 上设置了 Context 级 `ACL_OPT_DETERMINISTIC` 时，自定义扩展若仅调用进程级接口或未同步更新当前 Context 参数，会导致底层算子实际读取到的确定性标志不一致。

## 修复实现与单进程三段回归验证

### 1. C++ 扩展侧：每次启动动态读取状态 + `dlsym` 优先下发 `aclrtCtxSetSysParamOpt`

严禁在 `static` 变量中跨调用冻结确定性布尔值；每次核函数或 ACLNN 启动前动态查询 `at::globalContext().deterministicAlgorithms()`（并兼容环境变量强制开关），通过符号查找优先调用当前 Context 级接口 `aclrtCtxSetSysParamOpt`，仅当旧版 Runtime 缺失该符号时回退至 `aclrtSetSysParamOpt`：

```cpp
#include <ATen/Context.h>
#include <cstdlib>
#include <dlfcn.h>
#include "acl/acl_rt.h"

namespace {
using CtxSetSysParamFn = aclError (*)(aclSysParamOpt, int64_t);

inline bool ResolveEffectiveDeterministic() {
    // 1) 显式环境变量强制开启时优先遵守；否则每次调用动态读取 PyTorch 全局上下文状态（禁止 static 冻结!）
    const char* env_det = std::getenv("HCCL_DETERMINISTIC");
    if (env_det != nullptr && std::string(env_det) == "1") {
        return true;
    }
    return at::globalContext().deterministicAlgorithms();
}

inline aclError ApplyRuntimeDeterministicToCurrentCtx(bool det_enabled) {
    const int64_t val = det_enabled ? 1 : 0;
    // 2) 仅缓存函数指针（符号地址进程内恒定），绝不缓存 det_enabled 取值（防跨 DSO 改写失步）
    static CtxSetSysParamFn ctx_fn = reinterpret_cast<CtxSetSysParamFn>(
        dlsym(RTLD_DEFAULT, "aclrtCtxSetSysParamOpt"));
    if (ctx_fn != nullptr) {
        return ctx_fn(ACL_OPT_DETERMINISTIC, val);
    }
    return aclrtSetSysParamOpt(ACL_OPT_DETERMINISTIC, val);
}
} // namespace

// 在每次自定义算子 Launch 入口同步。返回值必须检查：设置失败时不得继续 dispatch，
// 否则 Context 未被更新而内核仍按 det 选路，产生与宿主声明不一致的结果。
// const bool det = ResolveEffectiveDeterministic();
// const aclError st = ApplyRuntimeDeterministicToCurrentCtx(det);
// if (st != ACL_SUCCESS) { return st; }          // 停止本次 launch，向上抛出错误码
// DispatchCustomKernel(..., /*deterministic=*/det);
```

### 2. Python 侧：必须执行单进程 `True -> False -> True` 三段回归测试

仅在两个独立子进程中分别测 `det=True` 和 `det=False` **无法捕获** `static` 缓存冻结缺陷！验收测试必须在同一进程、同一 Context 内连续完成两次翻转：

```python
import torch

# 三段都必须【同时】核对两件事：Context 回读值，以及分派点实际选中的 kernel 路径。
# 任一段只验其中一件都会漏：Context 正确切换而 dispatch 卡在某一分支时，Context 读数与
# 逐位一致断言可以全部通过（已构造该反例：三段分派实际为 deterministic=2 / fast=3）。
# 下面的累计分派计数按本脚本的调用次数依次应为 (2,0) -> (2,1) -> (4,1)，Context 依次为 1 -> 0 -> 1。
def _check(stage, want_ctx, want_counts):
    ctx = custom_ext.get_ctx_deterministic()        # 伪代码：内部 aclrtCtxGetSysParamOpt(ACL_OPT_DETERMINISTIC, &val)
    cnt = custom_ext.get_dispatch_counts()          # 伪代码：扩展暴露的分派分支累计计数
    assert ctx == want_ctx, "stage %s: ctx=%s want %s" % (stage, ctx, want_ctx)
    assert (cnt["deterministic"], cnt["fast"]) == want_counts, \
        "stage %s: counts=%s want %s" % (stage, cnt, want_counts)

# 阶段 1：开启确定性 -> 连续运行 N 次自定义算子，断言逐位一致（max diff == 0）
torch.use_deterministic_algorithms(True)
out_det_1 = custom_ext_op(inputs)
out_det_2 = custom_ext_op(inputs)
assert torch.equal(out_det_1, out_det_2)
_check(1, 1, (2, 0))

# 阶段 2：同进程切回非确定性高性能路径 -> 必须【可执行地】核实已退出确定性分支
# 前置条件：本阶段必须在 HCCL_DETERMINISTIC 未设为 1 的环境下运行。上面的
# ResolveEffectiveDeterministic() 在该环境变量为 1 时会强制返回 true，属于设计内行为；
# 若带着 HCCL_DETERMINISTIC=1 跑本回归，阶段 2 会"失败"，那是环境强制而非 static 缓存冻结缺陷。
torch.use_deterministic_algorithms(False)
_ = torch.matmul(a, b)          # 触发主线 DSO 状态同步路径作交叉干扰探针
_ = custom_ext_op(inputs)
_check(2, 0, (2, 1))

# 阶段 3：同进程再次开启确定性 -> 再次连续运行，断言恢复逐位一致
torch.use_deterministic_algorithms(True)
out_det_3 = custom_ext_op(inputs)
out_det_4 = custom_ext_op(inputs)
assert torch.equal(out_det_3, out_det_4) and torch.equal(out_det_1, out_det_3)
_check(3, 1, (4, 1))
# 负控（必须跑）：用模拟扩展让阶段 3 的分派卡在 fast，而 Context 正常切回 1、
# 且该输入下两条路径的结果恰好相等。此时上面的 torch.equal 断言全部通过，
# 只有 _check(3, 1, (4, 1)) 会在分派计数上失败（实际为 (2, 3)）——要求它确实失败。

# 互补序同样必须跑：把上面三段封成一个函数，分别以 True 和 False 作为首态各跑一遍。
# 单序 True -> False -> True 对"首态冻结在 True"的退化【不可能失败】：阶段 3 仍逐位一致
# 且等于阶段 1，全部断言通过；只有 False -> True -> False 那一序能抓到它。
```

## 验证信号

- 移除自定义 C++ 扩展中的 `static` 确定性布尔缓存并改为每次调用动态读取 `at::globalContext().deterministicAlgorithms()` + 优先调用 `aclrtCtxSetSysParamOpt(ACL_OPT_DETERMINISTIC, val)` 后，单进程与多扩展交叉调用下的 `True -> False -> True` 及 `False -> True -> False` 切换均即时生效，确定性阶段重复运行逐位一致（`0 ULP`），非确定性阶段即时恢复无原子规约锁定的完整吞吐（来源平台：Ascend 950；证据等级：artifact_verified）。

## 失效边界

1. **宿主参数不自动消除内核级非确定性指令**：下发 `aclrtCtxSetSysParamOpt(ACL_OPT_DETERMINISTIC, 1)` 仅同步 CANN Runtime / ACLNN 标准算子的确定性配置；若自定义 Ascend C 核函数自身无条件执行跨核异步 `SetAtomicAdd<float>()`，内核仍会产生浮点归约乱序！自定义算子的 Kernel 分发逻辑必须同时读取该 `det` 布尔值，在 `det=true` 时路由至固定归属归约或分核 Workspace 后归约路径。
2. **异步流边界**：在切换 `torch.use_deterministic_algorithms` 前后，若前序配置下发的异步流任务尚未执行完毕且依赖延迟求值状态，在精密基准对比切换点处应先执行 `torch.npu.synchronize()` 隔离新旧流任务样本。
3. **已建通信域与静态捕获图边界**：本卡针对 Eager 模式下算子与 Runtime Context 参数的动态切换；已初始化的 HCCL 通信域内部拓扑或已固化捕获的 `aclgraph` / `npugraph_ex` 实例不因单纯调用 `aclrtCtxSetSysParamOpt` 自动重编译，需按对应通信/图生命周期规范重建。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`use_deterministic_algorithms static cache`、`HCCL_DETERMINISTIC custom C++ extension`

## 相关知识

- 内置知识卡 `runtime/apis/context_management/aclrt_ctx_set_sys_param_opt` 与 `runtime/apis/runtime_configuration/aclrt_set_sys_param_opt`：Context 级与进程级 `aclSysParamOpt` 接口的参数定义、线程绑定前提与返回码契约。
- 内置知识卡 `model/training/guides/torch_npu_deterministic_algorithm_scope`：`torch_npu` 主线 `OpParamMaker` 动态状态快照机制与产品算子清单边界。
- [Ascend 950 原子写回：32B 对齐、MTE3 栅栏与 L2 错峰](../../../ops/ascendc/runbooks/runtime/507035_atomic_add_datacopypad_32b_mte3_barrier_wave_l2_950.md)：算子内核侧跨核 `SetAtomicAdd<float>()` 产生 `<= 1 BF16 ULP` 抖动的根因及确定性替代边界。
