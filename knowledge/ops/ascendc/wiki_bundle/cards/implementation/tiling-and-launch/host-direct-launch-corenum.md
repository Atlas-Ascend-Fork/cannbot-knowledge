---
title: 直连核函数 Host 侧 ACL 初始化顺序与核数属性选择
summary: 编写独立 .asc 直连核函数的 Host 启动代码时，必须先调用 aclInit 与 aclrtSetDevice，再调用 aclrtGetDeviceInfo 查询核数；且需按纯向量、纯矩阵或融合内核分别选用 VECTOR、CUBE 或 AICORE 核数属性，避免 1:2 架构下浪费一半 AIV 核。
use_when:
  - 独立 .asc 启动程序调用 aclrtGetDeviceInfo 失败或返回异常核数
  - 纯向量算子在 950 上只跑满了一半 AIV 核，怀疑核数查询属性选错
  - 编写直连核函数测试驱动需要核对 ACL 初始化与资源释放顺序
platforms: [950, a2, a3]
exec_model: [simd, cube]
scope: [host]
tags: [domain/kernel-launch, domain/tiling, mechanism/launch-overhead, mechanism/core-imbalance, technique/guard-check, api/aclrtSetDevice, api/aclrtGetDeviceInfo, api/ACL_DEV_ATTR_VECTOR_CORE_NUM, tool/acl]
status: stable
sources:
  - https://gitcode.com/cann/asc-devkit/blob/02af6bddfd75b48d17cd2ec0d4da5bb3700cde44/examples/02_simd_c_api/00_introduction/01_add/c_api_async_add/c_api_add.asc
  - https://www.hiascend.com/document/detail/zh/CANNCommunityEdition/82RC1alpha001/API/appdevgapi/aclcppdevg_03_0065.html
---

# 直连核函数 Host 侧 ACL 初始化顺序与核数属性选择

## 适用条件

适用于使用 `<<<blockDim, l2ctrl, stream>>>` 直连启动 Ascend C C API 内核的独立 Host 测试与执行程序，覆盖 Ascend 950（dav-3510）及 1:2 核配比的昇腾设备。不覆盖通过 aclnn 框架自动调度的 `TilingFunc` 与 `platform_ascendc::PlatformAscendC` 路径。

## 要点

**先绑定设备上下文，再查询设备核数。** `aclrtGetDeviceInfo` 依赖当前线程已经绑定有效设备上下文；在 `aclrtSetDevice` 之前调用会返回错误或不可信数值。标准 7 步 Host 生命周期依次为：`aclInit(nullptr)`、`aclrtSetDevice(deviceId)`、`aclrtGetDeviceInfo(deviceId, attr, &coreNum)`、`aclrtMalloc(..., ACL_MEM_MALLOC_HUGE_FIRST)` 与 `aclrtMemcpy`、基于实查核数计算 tiling、启动核函数并 `aclrtSynchronizeStream`、最后逆序释放显存、流、调用 `aclrtResetDevice` 与 `aclFinalize`。

**按内核类型选对核数属性枚举。** 在 AIC 与 AIV 呈 1:2 分离架构的芯片（如 Ascend 950）上，误用 `ACL_DEV_ATTR_AICORE_CORE_NUM` 会把纯向量算子的启动块数腰斩，直接造成一半 AIV 算力闲置。

| 内核类型 | 应选属性枚举 | 说明 |
| --- | --- | --- |
| 纯 Vector（`__vector__`） | `ACL_DEV_ATTR_VECTOR_CORE_NUM` | 返回可用 AIV 核数，禁止写死常数或借用 AICORE 数 |
| 纯 Cube（`__cube__`） | `ACL_DEV_ATTR_CUBE_CORE_NUM` | 返回可用 AIC 核数 |
| 融合 Mix（`__mix__`） | `ACL_DEV_ATTR_AICORE_CORE_NUM` | 按 AIC 组数配置启动 blockDim |

**用真实核数约束分核上限并做返回码检查。** 切核时 `blockDim` 取 `min(requiredBlocks, coreNum)`，确保空输入或极小 shape 不起多余空核；`aclInit`、`aclrtSetDevice`、`aclrtGetDeviceInfo`、`aclrtMalloc`、`aclrtSynchronizeStream` 均应显式校验 `ACL_SUCCESS`，并在失败路径保证已申请的设备内存与流被释放。

## 验证与边界

- 调用顺序与 `aclrtSetDevice` 先行约定来自 AscendCL 官方文档及 asc-devkit v9.2.2 的直连示例 c_api_add.asc。
- 若运行在容器或指定可见卡环境（如通过设备索引重映射），`deviceId` 应与进程可见逻辑卡号一致，切勿假设物理卡号恒为 0；具体芯片 SKU 的物理核数可结合硬件事实数据库交叉核对。

## 来源与关联

- 来源：c_api_add.asc（asc-devkit v9.2.2 示例），支持直连核函数 Host 初始化、显存分配与同步回收流程；aclcppdevg_03_0065.html（AscendCL 官方文档），支持 `aclrtGetDeviceInfo` 设备属性查询前提与枚举定义。
- 避免在 tiling 中硬编码核数的方法见 [按输入 shape 动态推导 tiling 参数避免硬编码核数](../../optimization/tiling-and-dispatch/shape-adaptive-tiling-parameters.md)。
- Host 侧错误码与设备异常的分流排查见 [Host 侧报错与运行期证据的分流方法](../../debugging/diagnosis-methods/host-runtime-evidence-routing.md)。
