---
title: 改了 kernel 却测旧行为：增量构建沿用旧二进制、裸 make 不编 kernel 且默认 910b
summary: 修改 kernel 源码后构建"成功"、包生成、安装成功，ST 结果却与改前逐位相同，是修复无效的高发根因：增量构建不重编被 include 的实现头甚至吞掉编译错误，裸 make 的默认 all 不含 kernel binary 且裸 cmake 配出的 kernel 目标按 ascend910b 编译。先核对产物时间戳与全量日志，再下"修复无效"的结论。
use_when:
  - 连续几轮修改 kernel 后 ST 结果与修改前逐位相同，连 SetValue 调试探针都不可见
  - 构建日志同时出现 error: 行与 [INFO] Build completed successfully!
  - make help 里 kernel 目标前缀是 ascend910b，而目标芯片是 ascend950
platforms: [950]
exec_model: []
scope: [toolchain]
tags: [domain/build, symptom/test-false-pass, symptom/build-failure, mechanism/stale-artifact, technique/rebuild-clean, technique/probe, api/ASCEND_COMPUTE_UNIT, tool/cmake, error/361001]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/incremental_build_stale_kernel_binary.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/bare_make_no_kernel_binary_soc_910b.md
---

# 改了 kernel 却测旧行为：增量构建沿用旧二进制、裸 make 不编 kernel 且默认 910b

## 适用条件

- CANN custom_opp 算子工程（CMake 加 opc/bisheng kernel 编译加 CPack `.run` 包）的"改码、构建、安装、ST 验证"循环；kernel 实现主要在被 `*_arch35.cpp` 包含的 `op_kernel/arch35/*.h` 头文件里。
- 两个根因在 Ascend 950 上多轮独立复现：增量沿用旧二进制横跨 CANN 9.1.0 与 9.2.0（多个算子工程），裸 make 不编 kernel 且默认 910b 在 CANN 9.1.0 同一流水线用四种构建方式对照复现。其他 CANN 版本可能已修复，未验证。
- 不覆盖运行期 device binary 缓存与"重编了但没重装"两类相邻问题；判别都用下面的产物对账先行分流。

## 要点

**先怀疑产物，再怀疑修复。** ST 结果与改前完全一致（连失败集合都逐条相同）时，第一怀疑对象是陈旧产物而非修复思路错误。按序跑四个秒级探针：

```bash
# 1) 静态可编译性自检：新改的成员名在源码里有声明吗
grep -n "<刚改的成员名>" op_kernel/arch35/<kernel>.h
# 源码根本无法编译而上一轮日志却显示编译成功 → 该轮结果来自旧 binary 的铁证

# 2) 产物时间戳对账：源码 mtime 应早于 kernel .o；.json 新而 .o 旧是陈旧二进制的指纹
ls -la build/op_kernel/ascendc_kernels/binary/ascend950/<op>/
find build -name "*.o" -newer op_kernel/arch35/<kernel>.h | head -5

# 3) 全量日志 grep，不只看 tail：kernel 子构建的错误不会改变退出码与尾部提示
bash build.sh --soc=ascend950 -j8 2>&1 | grep -iE "error:|error generated|completed|Package"
# kernel 编译失败的话术是 "N error generated."，不含 fatal error，只 grep fatal 会漏

# 4) make help 看 kernel 目标的芯片前缀
cd build && make help | grep -i ascendc
```

**三类根因的指纹。**

| 现象 | 根因 |
| --- | --- |
| 增量构建跳过 kernel 编译，或吞掉编译错误照常打包 | kernel binary 是独立目标，增量依赖不覆盖被 include 的实现头；编译失败不传播 |
| `make`/`make all` 只有 host 目标 Built，无任何 kernel 编译行 | cmake 默认 all 不含 binary（工程 CMakeLists 注释原文：`cmake 'make' does NOT build kernel binary by default. Use: bash build.sh --soc=<soc>`） |
| `make help` kernel 目标带 ascend910b 前缀，包内路径 `kernel/ascend910b/<op>/` | 裸 `cmake ..` 配置的 kernel 编译目标默认 910b，与目标芯片 ascend950 脱节 |

**处理：kernel 改动一律干净重建，统一走 build.sh。**

```bash
bash build.sh --soc=ascend950 --make_clean -j8   # 清理
bash build.sh --soc=ascend950 -j8                # 重建，期望输出 [INFO] Compile for SoC: ascend950 与逐条 Generating <Op>_<hash> ... Done
bash build/custom_opp_ubuntu_x86_64.run --quiet --force
```

手工路径必须显式 `cmake .. -DASCEND_COMPUTE_UNIT=ascend950` 并 `cmake --build . --target all binary package`，漏 binary 目标时 CPack 报 INSTALL 找不到文件。想保留增量时可用定向清理：`cmake --build . --target ascendc_kernels_copy_kernel_srcs --clean-first` 后 touch 改动的 `.h` 与对应 `.cpp` 再全量构建，成功标志是输出出现大量 `Generating ... Done` 行。怀疑构建目录与外部缓存叠加污染时，三处一并清：build 内 `op_kernel/ascendc_kernels`、`~/.cache/ascend/kernel_cache`、`/tmp/atc_data`。重装前跑旧 vendor 的 `scripts/uninstall.sh --quiet`，装后 `md5sum` 双端对比 kernel `.o`。

**判定以产物与行为为准，不以退出码为准。** `.o` 文件名里的哈希由 TilingKey 决定，源码改了文件名也不变；判断是否重编看 mtime 与 md5。md5 一致只能证明安装拷贝了构建产物，不能证明构建包含源码改动。决定性验证：kernel 里临时 `SetValue` 一个不可能正确的常量，干净重建后跑一条用例，输出不变就还是旧二进制。"修复无效"的结论必须在干净构建、强制重装、复测仍不变之后才能下；装好的目录也可能遮蔽新构建，见关联卡。

**两个专门的变体核对。** 图模式（geir）的 TBE 现场编译以安装包内源码为输入，安装包陈旧时会把源码里早已修复的编译错误再报一遍，报错路径直接带 `opp/vendors/...`，此时先查包内容。改 TilingKey 模板维度（ASCENDC_TPL 声明）后增量构建可能只生成部分变体，用例报 361001，跑测试前先数 `kernelList`：

```bash
for f in build/op_kernel/ascendc_kernels/binary/ascend950/<op>/*.json; do
    echo "=== $(basename $f) ==="
    python3 -c "import json; d=json.load(open('$f')); print(d.get('kernelList'))"
done
# kernelList 数量必须等于预期变体数（每 dtype 的变体齐全）
```

## 验证与边界

- 干净重建暴露被吞编译错误并用例随后改变的对照在 950 上多轮复现（CANN 9.1.0 的 cummin、scatter、conv3d、roi_align 与 CANN 9.2.0 的 GRU、稀疏 top-K）；裸 make/裸 cmake/make binary package/build.sh 四方式对照确认默认 910b 与 all 不含 binary（CANN 9.1.0）。
- "裸 cmake 默认 910b"的配置来源（为何工程 CMakeLists 的 ascend950 默认值未生效）未定位；`make binary` 在显式配好 soc 变量后的行为未验证，但 build.sh --soc 的处方不受影响。
- 定向清理（copy_kernel_srcs 目标名）取自一个工程的 CMake 生成结构，其他算子或版本的目标名会不同；增量构建何时可信（如仅改 op_host）未系统验证，保守做法是 kernel 侧任何改动都 clean。
- 变体缺失报 361001 的判读来自 CANN 9.2.0 一轮实测（kernelList 每 dtype 2 个、应 4 个），clean 重建补齐变体后 24/24 通过。
- kernel 子构建错误不传导退出码的底层机制（python 子进程返回值被吞）未追根，不妨碍用全量 grep 判别。

## 来源与关联

- 来源：incremental_build_stale_kernel_binary.md（`ops/ascendc/runbooks/compilation/`），支持增量沿用旧二进制的指纹、探针链与三处清理位置。
- 来源：bare_make_no_kernel_binary_soc_910b.md（同目录），支持裸 make 不编 kernel 与默认 910b 的判别。
- 安装目录里的旧 op_tiling 库与 autogen 头同样会遮蔽新构建，见 [安装目录遮蔽新构建](stale-installed-artifacts-shadow-build.md)；TilingData 改布局后的重编与缓存清理见 [TilingData 改布局后 kernel 按旧偏移读：重编 kernel 并清动态编译缓存](../../debugging/host-and-tiling/tiling-layout-stale-meta.md)。
