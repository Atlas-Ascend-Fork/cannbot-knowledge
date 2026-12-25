---
title: REGIST_MATMUL_OBJ 必须在 kernel 入口调用且首参传 &pipe
summary: REGIST_MATMUL_OBJ 即 REGIST_CUBE_OBJ，展开后在 AIC 分支内嵌 return，放在 Init 等成员函数里只退出那一层，AIC 继续跑 Process，KFC 分工被破坏，StreamSynchronize 永不返回。首参类型是 TPipe*，传 TPipe 值报 InitObj 无匹配。正确位置是入口函数、GET_TILING_DATA 之后、Init/Process 之前。
use_when:
  - 编译报 no matching member function for call to 'InitObj'，提示 TPipe 到 TPipe* 无法转换
  - ld.lld cannot open ..._mix_aic_1.o，但更早处有真正的宏展开 error
  - 单用例 ST 超时 exit 124，plog 里 SelectBin 与 LaunchKernel 正常，StreamSynchronize 之后无任何日志
  - plog 显示 task ration: 1:2、non-single-bin multi-kernel 的 AIC/AIV 协同任务
platforms: [950]
exec_model: [cube]
scope: [kernel]
tags: [domain/compute-cube, symptom/compile-error, symptom/hang, mechanism/macro-expansion, mechanism/deadlock, technique/read-plog, api/REGIST_MATMUL_OBJ, api/GetSysWorkSpacePtr, api/GET_TILING_DATA_WITH_STRUCT, api/aclrtSynchronizeStream, tool/plog]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/regist_matmul_obj_kernel_entry_tpipe_pointer.md
---

# REGIST_MATMUL_OBJ 必须在 kernel 入口调用且首参传 &pipe

## 适用条件

- 用高阶 Matmul API（`Matmul<...>` 对象加 REGIST_MATMUL_OBJ 注册）写的 kernel，运行在 AIC/AIV 协同形态（taskRation 1:2）。纯 AIV kernel 不涉及这个注册宏。
- 两条契约都在 Ascend950PR（arch35）、CANN 9.1.0 上实测：编译期契约来自一次构建失败，运行期契约来自修复后单用例从 exit 124 超时到正常完成的闭环。宏展开的依据是安装头文件 `kfc_register_obj.h` 的逐字读取。
- 结论针对默认 `CFG_NORM` 配置；启用 mix dual master 时宏的 AIC 分支不 return，行为另论，未验证。其他 CANN 版本的宏展开需要重查。

## 要点

**先看编译错误定首参类型。** 首参传 TPipe 值时编译报：

```text
error: no matching member function for call to 'InitObj'
no known conversion from 'AscendC::TPipe' to 'AscendC::TPipe *' for 1st argument;
take the address of the argument with &
```

`REGIST_MATMUL_OBJ` 是 `REGIST_CUBE_OBJ` 的别名，展开调用 `server.InitObj(tpipe, ...)`，形参是 `TPipe*`。签名记法：`REGIST_MATMUL_OBJ(TPipe* pipe, workspace, matmulObj, tiling)`，第一个参数取地址，其余原样传。级联的 `ld.lld: error: cannot open ..._mix_aic_1.o` 是源码编译失败的链接噪声，不要去查链接。

**挂起的根因是宏的位置，不是 tiling。** 首参改成 `&pipe` 后编译安装通过，运行却在 `aclrtSynchronizeStream` 处永挂（ST exit 124）。plog 能证明 kernel 已被正常选中并启动：

```
SelectBin: Available bin for op <op> is ....o. Key is 0/1/|float16/ND/...
get task type, task ration: 1:2
non-single-bin multi-kernel 4, 2
LaunchKernel: numBlocks: 4, scheduleMode: 0, blockDimOffset: 0
StreamSynchronize: stream_id=61.
```

此后无返回日志，说明 kernel 不结束。此时查 kernel 里 AIC/AIV 分工类的构造，第一嫌疑是 REGIST_MATMUL_OBJ 的调用位置。机制：宏展开在 AIC 分支内含 `while (server.isRun()) { server.Run(...); }; server.Quit(); return;`，AIC 核只应运行这个 KFC 服务循环（响应 AIV 发来的 matmul 请求），AIV 核运行用户代码。宏里的 `return` 退出的是调用宏的函数。把宏放进 `Init()` 后：AIC 的 `Init()` 被提前退出，入口函数继续调 `Process()`，AIC 执行了本应由 AIV 执行的用户循环，KFC 服务循环无人运行；AIV 的 matmul 请求发往不存在的服务，跨核等待永不满足。

**正确写法：宏移到入口函数，成员公开。** 宏放在 kernel 入口函数里、`GET_TILING_DATA_WITH_STRUCT` 之后、`op.Init()`/`op.Process()` 之前，首参传 `&op.pipe`；`mm` 与 `pipe` 声明为 public（或友元）供入口访问：

```cpp
__global__ __aicore__ void grouped_matmul(GM_ADDR x, ..., GM_ADDR tiling)
{
    REGISTER_TILING_DEFAULT(GroupedMatmulTilingData);
    GET_TILING_DATA_WITH_STRUCT(GroupedMatmulTilingData, tilingData, tiling);
    Ns::GroupedMatmul<D_T_X, HAS_BIAS, TRANSPOSE_WEIGHT> op;
    // 宏在 AIC 核上内嵌 return，会退出整个 kernel 函数，
    // 确保 AIC 只运行 KFC server 循环，AIV 运行用户代码。
    REGIST_MATMUL_OBJ(&op.pipe, GetSysWorkSpacePtr(), op.mm, &tilingData.mmTiling);
    op.Init(x, weight, bias, y, workspace, tiling, &tilingData);
    op.Process();
}
```

workspace 用 `GetSysWorkSpacePtr()`（host 侧 TilingFunc 已按 `GetLibApiWorkSpaceSize()` 声明大小）。注册时序在 GM buffer 绑定之后、任何 Matmul 调用（SetTail/SetTensorA/IterateAll）之前，宏只建立对象与 pipe、workspace、tiling 的绑定。CANN 内置算子的用法对照（REGIST_MATMUL_OBJ 都在入口顶层调用）可以佐证位置预期。

**不封装进成员函数。** 把宏包进任意成员函数或子函数都会让内嵌的 `return` 只退出那一层，AIC/AIV 分工同样被破坏，症状与放在 Init 里相同。

## 验证与边界

- 编译期契约：修复传值后 `build.sh --soc=ascend950` 的 grep error 无输出，全量构建产出 3 个 kernel .o（覆盖 12 个 TilingKey，coreType MIX、taskRation 1:2、intercoreSync 1）。
- 运行期契约：修复位置后 plog 出现 `stream synchronize exit, stream_id=61, result=0x0`，kernel 正常结束，测试推进到精度比对。修复前后对照均来自同一算子的首板上板（Ascend950PR、CANN 9.1.0）。
- `PrintTilingData` 打印全 0 与挂起的因果关系未定论：宏位置修复后挂起消失，但未复查该打印可能输出的是启动参数而非 TilingData 本体。别的场景见到全 0 打印，不要直接套用本卡结论。
- 宏签名与展开基于 CANN 9.1.0 的 `kfc_register_obj.h` 与 `kernel_kfc.h`，版本变更后先重读展开再套用。
- 注册后 Matmul 对象的多次 IterateAll 运行时行为在该实验未上板验证。

## 来源与关联

- 来源：regist_matmul_obj_kernel_entry_tpipe_pointer.md（`ops/ascendc/runbooks/compilation/`），支持两条契约、宏展开机制与修复写法的全部结论。
- MIX 角色编译期隔离与 SetBlockDim 语义见 [MIX kernel 角色隔离与启动核数](err-507046-mix-role-blockdim.md)。
- ld.lld cannot open .o 的级联噪声判读见 [ld.lld cannot open object](../compile-errors/ld-lld-cannot-open-object.md)。
- host 侧 MatmulApiTiling 的配套坑见 [MatmulApiTiling host 配方坑](../host-and-tiling/err-507015-matmulapitiling-host.md)。
