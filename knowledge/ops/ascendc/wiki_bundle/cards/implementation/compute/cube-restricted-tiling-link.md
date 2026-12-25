---
title: 受限链接集下 matmul 库无法算 TCubeTiling，kernel 改手写 Mmad
summary: 启动共享库只链设备 kernel 与框架库时，host 侧的 TCubeTiling 计算（MatmulApiTiling::GetTiling）找不到可链接的 tiling 库，matmul 库路线在该层结构性不可构建。自行编写 host 编译目标并自管链接行时可正常链接；其余情况 kernel 改用 AscendC::Mmad 手写，不依赖 host tiling。
use_when:
  - 启动共享库的链接行由构建脚本写死为 kernels、torch_npu、m、dl 几项
  - 链接期 undefined symbol 的名字落在 MatmulApiTiling 或 GetTiling 上
  - matmul::Matmul 加 REGIST_MATMUL_OBJ 的 cube kernel 在这类构建下接不上 tiling
  - cube 类算子移植时在 Matmul 库与手写 Mmad 之间选路线
platforms: [950]
exec_model: [cube]
scope: [toolchain, kernel]
tags: [domain/build, domain/compute-cube, symptom/link-error, mechanism/compile-support, api/MatmulApiTiling, api/REGIST_MATMUL_OBJ, api/Mmad, api/TCubeTiling, tool/cmake]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/ol_235_cube_tcubetiling_unbuildable_restricted_link.md
---

# 受限链接集下 matmul 库无法算 TCubeTiling，kernel 改手写 Mmad

## 适用条件

- 用受限链接集的构建方式直接拉起 kernel 时适用：启动共享库只链设备 kernel 对象与框架库，例如 pybind 模块或 `ACLRT_LAUNCH_KERNEL` 直调。matmul、attention、conv 这类要用 Cube 单元和 `TCubeTiling` 的算子，在选实现路线前先看这张卡。
- 实测环境为 Ascend 950（V351）加 CANN 9.1.T500，证据来自对启动库链接行的实际探查与构建脚本源码确认。链接行为由构建脚本决定，换构建流程或 CANN 版本后先复核链接行。
- 不覆盖自行编写 host 编译目标、自管链接行的构建流程，那条路径可以正常链接 host tiling 库，见要点。

## 要点

**先看 TCubeTiling 的计算落在哪个编译目标。** `matmul::Matmul` 加 `REGIST_MATMUL_OBJ` 的 cube kernel 需要一份 host 算好的 `TCubeTiling`，由 host 侧 tiling 库产生：`matmul_tiling::MatmulApiTiling::GetTiling`，头文件 tiling/tiling_api.h。这份计算能否进行，取决于算它的编译目标有没有把 tiling 库链上。

判别方法：读启动库的实际链接行。实测环境里构建脚本生成的 CMake 把 pybind 模块固定链成：

```cmake
target_link_libraries(pybind11_lib PRIVATE
  kernels torch_npu m dl)
```

链接行里没有导出 `MatmulApiTiling` 的 host tiling 库。tiling_api.h 与 libplatform.so 虽然存在于环境中，但不在 pybind 目标的链接路径上。此时 matmul 库路线在该层结构性不可构建，与算法本身是否正确无关。

**受限链接集下的出路是手写 Mmad。** `AscendC::Mmad` 不需要 host `TCubeTiling`，分块参数由 kernel 侧或 host 侧手算。方向是换 kernel 写法，不用回头找 tiling 库塞进链接行。

**自管链接行时可以正常链接。** host 侧的 `MultiCoreMatmulTiling` 与 `TCubeTiling`（头文件 tiling/matrix/bmm_tiling.h）在自行编写 host 编译目标、独立链接的构建里编译链接正常，有一个算子（chunk_gated_delta_rule）122 个用例全部通过。两处结论不冲突，判据是 TCubeTiling 计算放在哪个目标、该目标的链接行是否含 tiling 库。

## 验证与边界

- 实测：Ascend 950（V351）、CANN 9.1.T500，一个 deformable_conv2d（modulated DCNv2）算子的移植。证据为 pybind 链接行探查加构建脚本源码阅读，属于结构性结论，没有运行期性能对比。
- 手工把 tiling 库加入启动库链接行能否走通，来源没有验证，不做断言。
- 自管链接行可正常链接的结论来自另一条构建流程的实测（同一 CANN 版本），构建脚本不同，换环境先复核。
- 手写 Mmad 有自己的静默错误模式（LoadData3D 形状限制、K 取真实 K 等），见关联卡片。

## 来源与关联

- 来源：ol_235_cube_tcubetiling_unbuildable_restricted_link.md（ops/ascendc/optimizations/），支持受限链接行的实测锚点、手写 Mmad 的结论与自管链接行的对照。
- 手写 Mmad 的静默错误见[手写 Mmad 的静默错误：LoadData3D 只对 16x16 正确，k 传真实 K，realM 覆写须限非转置分支](../../debugging/runtime-faults/manual-mmad-silent-corrupt.md)。
- `REGIST_MATMUL_OBJ` 必须在 kernel 入口调用且首参传 &pipe，见 [REGIST_MATMUL_OBJ 必须在 kernel 入口调用且首参传 &pipe](../../debugging/runtime-faults/regist-matmul-obj-entry-contract.md)。
