---
title: A5_CANN_PATH 指到 toolkit 符号链接根：cmake 报 ascendc_kernel_cmake 不存在
summary: build_ascendc.py 在 cmake configure 阶段就失败，报 ascendc_kernel_cmake does not exist，编译一步都没跑。原因是 workspace/.ascendc_env 里 A5_CANN_PATH 指到了只含 latest 符号链接和 set_env.sh 的目录，改指完整的 .../ascend-toolkit/latest 即恢复。
use_when:
  - cmake 报 add_subdirectory given source ".../ascendc_kernel_cmake" which is not an existing directory
  - 构建日志里没有任何编译输出，失败发生在 configure 阶段
  - .ascendc_env 是手工填写的，A5_CANN_PATH 复制自 CANN 安装根而不是 toolkit 目录
platforms: [950]
exec_model: []
scope: [toolchain]
tags: [domain/env-toolchain, symptom/build-failure, mechanism/namespace-lookup, technique/pin-path, api/A5_CANN_PATH, tool/cmake]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/ec_75_ascendc_env_a5_cann_path_pointed_at_the_toolkit_sy.md
---

# A5_CANN_PATH 指到 toolkit 符号链接根：cmake 报 ascendc_kernel_cmake 不存在

## 适用条件

- 用 build_ascendc.py 做 verify-only（pybind/ACLRT_LAUNCH）构建的 AscendC 工程。构建入口按 workspace/.ascendc_env 里的 A5_CANN_PATH 解析 AscendC 的 cmake 模块。
- 在 Ascend950PR 与 CANN 9.0.0 上实测一次（改指完整 toolkit 目录后 configure 通过）。其余平台与版本未验证。
- 只覆盖 A5_CANN_PATH 指错目录这一类失败。ops-nn-build 流水线里 ASCEND_CANN_PACKAGE_PATH 未设置导致的 find_package(ASC) 失败会在报文里出现同一个 ascendc_kernel_cmake 字样，但出错变量和修法都不同。

## 要点

**判别：configure 阶段点名模块目录不存在，编译还没开始。** 报错形如：

```text
ascendc_kernel_cmake does not exist
add_subdirectory given source ".../ascendc_kernel_cmake" which is not an existing directory
```

构建入口期望在 A5_CANN_PATH 下找到 tools/tikcpp/ascendc_kernel_cmake。CANN 安装根（符号链接根）通常只有 latest 符号链接和 set_env.sh，没有 tools/ 子树，按它解析出的模块路径落空。一行命令核对取值是否为完整 toolkit：

```bash
ls "$A5_CANN_PATH/tools/tikcpp/ascendc_kernel_cmake" || echo "A5_CANN_PATH is not a complete toolkit"
```

**处理：把 A5_CANN_PATH 改指完整的 toolkit 目录。** 取值形如 .../ascend-toolkit/latest（解析后的 toolkit 本体，里面确实有 tools/tikcpp），而不是安装根目录。改完重新构建即可通过 configure。

**手填 .ascendc_env 时先跑上面的 ls 检查。** 符号链接根与 toolkit 目录看起来可以互换，实际只有后者带 tools/tikcpp，这是新机布置时 A5_CANN_PATH 最容易填错的形态。同一来源还记录过该文件另外两类手填错误：路径字段里填了主机 IP 或容器名，部署静默得到空目标。手工填写的环境文件逐字段核对取值类型，路径字段必须是本机存在的目录。

## 验证与边界

- 实测：Ascend950PR + CANN 9.0.0，单次观测。指到符号链接根时复现，改指 .../ascend-toolkit/latest 后 configure 通过。
- 报错文案可能随构建入口版本变化，判别以三个要素为准：configure 阶段、目录不存在、点名 ascendc_kernel_cmake。
- 未验证：其他 CANN 版本、非 verify-only 构建入口、ASCEND_CANN_PACKAGE_PATH 一类流水线变量的同类错误。

## 来源与关联

- 来源：ec_75_ascendc_env_a5_cann_path_pointed_at_the_toolkit_sy.md（ops/ascendc/runbooks/compilation/），支持本卡全部判别信号、检查命令与修法。
- 同为构建阶段失败：build 目录残留旧产物导致的打包失败见 [部分清理重建后 CPack 打包失败](../build-and-package/cpack-fails-after-partial-clean.md)；编译配置的静态预防规则见 [Ascend C 工程编译配置的静态预防规则](../build-and-package/build-config-prevention-rules.md)。
