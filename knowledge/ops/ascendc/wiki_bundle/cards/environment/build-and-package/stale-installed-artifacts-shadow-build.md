---
title: 安装目录遮蔽新构建：旧 op_tiling 库伪装 tiling 失败、autogen 头签名分叉
summary: 排查"改动无效"时先确认实际被消费的产物。aclnn DoTiling 从 op_tiling/lib/<arch>/ 加载 libcust_opmaster_rt2.0.so，构建只同步 op_api/lib 会留下旧 opmaster，GetTilingData 持续 null；vendors 下的 aclnn 头按 op_def 自动生成，与源码签名分叉时迁就安装头会把编译错变成运行期段错误。
use_when:
  - verify 持续报 GetTilingData returned null 或 do tiling failed (EZ9999)，TilingFunc 怎么改都不生效
  - 调用方编译报 aclnnXxxGetWorkspaceSize 签名不符或 cannot convert 'aclScalar*' to 'double'
  - 按安装头把标量参数改成原生类型后编译通过，NPU 首个用例就段错误
platforms: [950]
exec_model: []
scope: [toolchain, host]
tags: [domain/package-install, domain/aclnn-integration, symptom/build-failure, symptom/compile-error, symptom/crash, mechanism/stale-artifact, technique/probe, technique/pin-path, api/GET_TILING_DATA, api/OP_ATTR, error/EZ9999, tool/cmake]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/stale_op_tiling_opmaster_get_tiling_data_null.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/aclnn_exclude.md
---

# 安装目录遮蔽新构建：旧 op_tiling 库伪装 tiling 失败、autogen 头签名分叉

## 适用条件

- 自定义算子的构建、安装链里存在手工拷贝式的分步同步，或调用方（ST、PyTorch 适配层、aclnn 示例）直接引用 vendors 安装目录里的头文件与库。"改动无效、verify 报错不变、调用方编不过"都先查这一层。
- 头文件签名分叉在 Ascend950（arch35）上实测：属性参数变体 CANN 9.2.0，标量类型与属性类型改型变体 CANN 9.1.0。op_tiling 加载路径来自框架机制记录，来源未注明验证平台与版本，任何环境先按下面的 mtime 探针核实。
- 不覆盖 kernel 二进制未重编的构建期缓存问题，那类问题的指纹在构建日志里，见关联卡。

## 要点

**先核对框架实际加载的那份库。** aclnn DoTiling 阶段从 `op_impl/ai_core/tbe/op_tiling/lib/<arch>/` 加载 host tiling 库 `libcust_opmaster_rt2.0.so`，从 `op_api/lib/` 加载。构建工具只同步 op_api/lib（含 liboptiling.so 符号链接）时，每次重建后 op_api/lib 是新的，op_tiling/lib 里仍是第一次的旧 opmaster，框架加载的是旧的那份。后果是 host 侧 TilingFunc 的所有改动（加探针 printf、改 tiling 方案、增删 `GET_TILING_DATA` 宏）看起来全部无效，verify 持续报 `GetTilingData returned null` / `do tiling failed (EZ9999)`。

```bash
# 探针：安装前缀下框架实际加载的 opmaster，mtime 是否来自本次构建，新加的探针 printf 在不在
ls -la --time-style=full-iso $ASCEND_OPP_PATH/vendors/<vendor>/op_impl/ai_core/tbe/op_tiling/lib/<arch>/libcust_opmaster_rt2.0.so
strings <该 .so> | grep "<新加的探针字符串>"
```

mtime 陈旧即构建同步缺口，先修同步再查 tiling 注册；mtime 新而仍报 null 才转入 tiling 注册方式排查。修法是放弃手工拷贝，改用 `cmake --build --target binary` 之后再 `--target install`（指定 `-DCMAKE_INSTALL_PREFIX`），install 会同步 op_tiling/lib、liboptiling.so、op_api/lib、kernel binary 与 npu_supported_ops 全套。两个 cmake 细节：install 不会自动编 kernel binary，binary 要先跑；`ASCEND_PACK_SHARED_LIBRARY=True` 会让 cmake --install 挂在 libcustomize.a，用 False（package 模式）加 install。

**再核对调用方命中的那份头。** vendors 安装目录里的 `aclnn_<op>.h` 是按 `op_host/*_def.cpp` 的 `OP_ATTR` 属性声明自动生成的，与源码 `op_api/aclnn_<op>.h` 的手写签名可能分叉，实测三种形态：安装头多出属性参数（8 参对 10 参）；`aclScalar*` 标量被展开为原生 `double`；属性类型改动（String 改 Int）只改了 `_def.cpp` 时安装头反而是新签名、源码头是旧的。判别探针：

```bash
diff operators/<op>/op_api/aclnn_<op>.h $ASCEND_HOME_PATH/opp/vendors/<op>_custom/op_api/include/aclnn_<op>.h
nm -C $ASCEND_HOME_PATH/opp/vendors/<op>_custom/op_api/lib/libcust_opapi.so | grep GetWorkspaceSize   # 库由源码编译，符号形态以它为准
```

迁就安装头把参数改成原生类型后编译能过，但 ABI 已错位：`double` 走 XMM0 浮点寄存器，库实现按 `const aclScalar*` 指针读 RCX，后续指针参数整体后移，库里把输出指针当标量解引用，首次调用 GetWorkspaceSize 即段错误。正确修法是调用方的 `target_include_directories` 把源码 `op_api/` 目录排首位（与库一致的头优先解析），标量参数按源码签名用 `aclCreateScalar` 创建传递。

**属性类型改动必须全链同步。** 只改 `_def.cpp` 会造成"实现按旧签名编译、安装头按新签名声明"的半改状态；同步顺序是 `_def.cpp` 的属性声明、`op_graph/*_proto.h` 的 `.ATTR`、源码 L2 头与实现、L0 头与实现、tiling 的取值方式、UT faker 属性、ST 调用点，改完 clean 构建加 `--force` 重装。禁止手改 build/autogen 或安装目录里的头文件救急，每次重建都会被覆盖并掩盖真实不一致。

## 验证与边界

- 头分叉的三个变体均在 Ascend950 上闭环实测：属性参数变体（CANN 9.2.0）diff 定位；标量类型变体按安装头改 double 后 NPU 首用例段错误、源码 include 首位修复后 11/11 PASS（CANN 9.1.0）；String 改 Int 半改态被 ST 编译期拦下，全链同步后 UT 8/8 通过。
- op_tiling 加载路径与 mtime 探针来自框架机制的运行记录，未注明验证平台；`ASCEND_PACK_SHARED_LIBRARY=True` 挂起与 install 不含 binary 的行为是同记录的实操结论。
- 安装头的展开规则（哪些 CANN 版本、哪些参数类型会展开为原生类型）未追到机制层，版本升级后重新 diff 两套头。
- ABI 错位分析基于 x86_64 System V 调用约定；arm64 寄存器映射不同，签名分叉到运行期崩溃的机制相同，未验证。
- 错配参数不参与首批解引用时可能表现为垃圾输出而非崩溃，不能以"没崩"推断签名一致。

## 来源与关联

- 来源：stale_op_tiling_opmaster_get_tiling_data_null.md（`ops/ascendc/runbooks/compilation/`），支持 op_tiling 加载路径、mtime 探针与 cmake 同步修法。
- 来源：aclnn_exclude.md（同目录），支持安装头生成机制、三种分叉形态与 ABI 错位后果。
- 构建期增量缓存同样造成"改动无效"，判别指纹在构建日志，见 [改了 kernel 却测旧行为](stale-kernel-binary-after-rebuild.md)；属性或输入类型改动的联动清单见 [新增输入 dtype 的五处联动清单：def、模板注册、tiling、kernel、aclnn 白名单](../../debugging/host-and-tiling/err-561103-dtype-linkage-check.md)。
