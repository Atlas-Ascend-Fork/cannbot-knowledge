---
title: 部分清理重建后 CPack 打包失败报 file INSTALL cannot copy binary/dynamic：全清重建
summary: 只清一部分构建产物再重建，编译链接显示成功，CPack 却报 file INSTALL cannot copy ... binary/dynamic ... Success.，.run 包不生成。build 目录里新旧产物并存所致，rm -rf build 全量清理重建即可恢复；报文末尾的 Success. 是误报，不要被它迷惑。
use_when:
  - build.sh 走完编译阶段却没有产出 .run 包，安装验证被卡住
  - kernel 编译显示 [100%] Built target binary，失败只在打包阶段
  - 刚做过部分清理（只删了 build 下 kernel 产物或 kernel_cache）再重建
platforms: [950]
exec_model: []
scope: [toolchain]
tags: [domain/build, symptom/build-failure, mechanism/stale-artifact, technique/rebuild-clean, tool/cmake]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/cpack_partial_clean_rebuild_package_failure.md
---

# 部分清理重建后 CPack 打包失败报 file INSTALL cannot copy binary/dynamic：全清重建

## 适用条件

- CANN 自定义算子仓的构建打包链：build.sh → cmake → CPack External 打出 custom_opp_ubuntu_x86_64.run。经历过部分删除的 build 目录上重建后打包失败。
- 实测在 Ascend950PR 加 CANN 9.1.0 完成一次闭环（失败复现与全清重建恢复）。其他 CANN 版本未验证。
- 不覆盖干净 checkout 的首次构建（未见此错），也不覆盖报错形态不同的磁盘满、权限类失败。

## 要点

**判别：编译成功、打包失败、报文指向 binary/dynamic。** 一轮只清 kernel 产物（删 build/op_kernel/ascendc_kernels 与 kernel_cache）后的重建里，kernel 编译链接全部成功（[100%] Built target binary，各 TilingKey 变体 Generating ... Done），CPack 阶段报：

```text
CMake Error at .../build/op_kernel/cmake_install.cmake:46 (file):
  file INSTALL cannot copy file
  ".../build/op_kernel/ascendc_kernels/binary/dynamic"
  to ".../build/_CPack_Packages/Linux/External/custom_opp_ubuntu_x86_64.run/packages/vendors/<算子>_custom/op_impl/.../dynamic/":
  Success.
CPack Error: Error when generating package: <算子>_op_prj
gmake: *** [Makefile:71: package] Error 1
```

两个特征：复制失败的"文件" binary/dynamic 是目录而非单个文件；报文末尾是 Success.，复制失败被误报成功。此时 .run 包不生成，无法安装验证。编译已通过说明问题不在 kernel 代码，不必回头查算子实现。

**处理：rm -rf build 全量清理重建。**

```bash
rm -rf <算子工程目录>/build
cd <算子工程目录> && bash build.sh --soc=<soc> -j8
```

实测全清重建后打包恢复：Self-extractable archive "custom_opp_ubuntu_x86_64.run" successfully created，随后安装成功、用例正常执行。对 build 目录只做"全清"或"不动"两种操作，尤其混过 kernel 缓存清理之后不要只删其中一部分子目录；打包失败且报文指向 binary/dynamic 时直接全清重建，不在旧目录里反复增量重试。

**根因与边界。** 部分清理后 build 目录内新旧产物并存，binary/dynamic 的目录状态与 CPack 的 install 规则不一致，复制失败且错误等级被误报为 Success.；确切成因未追到机制层，本卡只保证全清重建能确定性恢复。若全清后仍失败，属于磁盘、权限或路径等其他根因，另查。

## 验证与边界

- 实测：失败报文与全清重建的恢复在同一次排障中前后对照完成（Ascend950PR，CANN 9.1.0，CPack 加 gmake）；随后安装成功且全量 ST 通过。
- 全清的代价是多一轮完整编译（分钟级）；是否只需删 binary/dynamic 或 _CPack_Packages 即可恢复，来源未验证最小清理集。
- 被 Success. 字样迷惑而跳过打包失败、继续安装旧包，会拿旧二进制做验证。

## 来源与关联

- 来源：cpack_partial_clean_rebuild_package_failure.md（ops/ascendc/runbooks/compilation/），支持报文形态、全清恢复步骤与预防原则。
- 同属构建产物残留：增量构建沿用旧二进制见 [修复无效的高发根因：旧二进制](stale-kernel-binary-after-rebuild.md)；安装目录旧产物遮蔽新构建见 [安装目录旧产物遮蔽](stale-installed-artifacts-shadow-build.md)。
