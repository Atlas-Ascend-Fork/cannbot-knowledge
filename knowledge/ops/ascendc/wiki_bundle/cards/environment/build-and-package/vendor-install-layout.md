---
title: custom_opp 包的 vendors 布局：装对落点、核对 _custom 后缀、重装先清理
summary: custom_opp .run 以 CANN 根为 --install-path 时装到 <根>/vendors/<op>_custom，而查找方按 opp/vendors/<op>_custom 约定拼路径，目录名永远带 _custom 后缀。安装日志是逐子目录 create 加 copy new 的合并语义，旧 vendor 目录不会被清空，重装前先删除。
use_when:
  - 安装 .run 输出 SUCCESS，但 $ASCEND_HOME_PATH/opp/vendors/ 下 grep 不到本算子的 *_custom 目录
  - cmake 报 Custom operator include directory not found，或 find_path 命中的目录名少写 _custom 后缀
  - 重装后 arch35 目录出现本轮工程没有的 *_base.h 分支头，或已安装 .o 计数不等于 OpDef DataType 列表长度
platforms: [950]
exec_model: []
scope: [toolchain]
tags: [domain/package-install, domain/build, symptom/env-error, symptom/install-failure, mechanism/stale-artifact, technique/rebuild-clean, technique/pin-path, api/ASCEND_OPP_PATH, tool/cmake, tool/ld]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/cleanup_vendors_before_reinstall.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/custom_opp_install_path_vendors_layout.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/vendors_custom_suffix_path.md
---

# custom_opp 包的 vendors 布局：装对落点、核对 _custom 后缀、重装先清理

## 适用条件

- 用 build.sh + CPack 产出 `custom_opp_ubuntu_x86_64.run` 并交给 ops_custom 安装器的自定义算子包，落在 `$ASCEND_OPP_PATH/vendors/` 或 `<CANN根>/vendors/`。
- 落点与后缀的行为在 Ascend950（ascend950PR，arch35）上实测：安装布局与重装清理用 CANN 9.0.0-beta.2，--install-path 落点与 _custom 后缀用 CANN 9.1.0。其他 CANN 版本的安装器行为未验证。
- 首次安装（vendors 下无同名目录）不涉及清理；多算子共用同一 vendor 目录（package_name 撞名）未验证。

## 要点

**先记布局。** 一个 vendor 目录含 `framework`、`op_proto`、`op_impl`、`op_api`、`scripts` 五个子目录；常见产物是 `op_api/include/aclnn_*.h`、`op_api/lib/libcust_opapi.so`、`op_impl/ai_core/tbe/kernel/ascend950/<算子小写名>/*.o` 与 `.json`、`op_impl/ai_core/tbe/<OpType>_impl/dynamic/op_kernel/arch35/*.h`、op_tiling 侧的 `libcust_opmaster_rt2.0.so`，旧安装还自带 `scripts/uninstall.sh`。

**目录名永远带 `_custom` 后缀。** 安装日志形如 `[ops_custom] [INFO] create .../opp/vendors/bench_no_harness_cross_entropy_loss_custom.`，既有自定义算子目录也全部是 `*_custom`。CMake 的 `find_path`/`find_library` 与 run.sh 的 `LD_LIBRARY_PATH` 探测都必须用 `<op>_custom`，按算子名裸拼 `opp/vendors/<op>/...` 必然落空。后缀来自 ops_custom 打包名，打包名变化后缀随之变化。

**装完先核对落点再链接。** 两种落点并存：

| 安装命令 | 实际落点 | 查找方期望 |
| --- | --- | --- |
| `bash <pkg>.run --install-path=<CANN根>` | `<CANN根>/vendors/<op>_custom` | `opp/vendors/<op>_custom` |
| 安装进标准 OPP 树 | `<CANN根>/opp/vendors/<op>_custom` | 同上 |

以 CANN 根为 `--install-path` 时，包自带的 `bin/set_env.bash` 导出的 `ASCEND_CUSTOM_OPP_PATH` 与 `LD_LIBRARY_PATH` 指向 `<根>/vendors/` 落点；而 ST/模板工程按 `opp/vendors/` 约定 `find_path`，找不到直接 FATAL_ERROR。处理按问题类型分流：落点根不对时建符号链接对齐环境既有形态，并把算子追加进 `opp/vendors/config.ini` 的 `load_priority`；目录名少后缀时直接改工程里的查找路径，把 `_custom` 契约写进随仓库分发的 CMakeLists 与 run.sh，比环境侧 symlink 更可复现。标准安装下安装器会自动把 `<op>_custom` 写进 `config.ini` 的 `load_priority` 头部；非标准落点那次是手工追加，两个动作的必要性未做消融。

```bash
ln -s <CANN根>/vendors/<op>_custom <CANN根>/opp/vendors/<op>_custom
ls $ASCEND_HOME_PATH/opp/vendors/<op>_custom/op_api/include/aclnn_<op>.h
```

**重装前删除旧 vendor 目录。** 安装日志对每个子目录只打印 create 加 copy new ops，是合并升级语义，新包里不存在的旧文件没有证据会被删除。上一轮的旧产物（旧哈希 `.o`/`.json`、`*_base.h` 一类分支头、旧 `libcust_opapi.so`、旧 `libcust_opmaster_rt2.0.so`）会留在原地，干扰 `.o` 计数、安装树核对和 `ldd` 检查。

判别信号（任一命中即应清理）：arch35 目录里有当前工程没有的分支头；kernel 目录下 `.o` 文件名哈希与本次构建产物不一致；vendor 里 `aclnn_*.h`/`libcust_opapi.so` 的生成时间早于本轮构建。

```bash
find $ASCEND_OPP_PATH/vendors/<OpType> -type f | sort
rm -rf $ASCEND_OPP_PATH/vendors/<OpType>   # 放在 build.sh 之前，build.sh 末尾会安装 .run
```

装完核对安装树只含本轮产物：`.o` 计数等于 OpDef `DataType({...})` 列表长度，arch35 目录无上一轮分支头，`ldd` 解析到本轮 vendor 的 `libcust_opapi.so`。装完再清理会把刚装好的产物一并删掉；备选 `scripts/uninstall.sh` 语义上应等价，未对比实测。

## 验证与边界

- 清理与核对流程在 Ascend950 加 CANN 9.0.0-beta.2 上实测一轮：删除旧 vendor 后构建一次通过，安装树只剩本轮三头文件与 3 个 `.o`，冒烟用例全过。落点与后缀的结论来自 Ascend950PR 加 CANN 9.1.0 的两个独立的算子工程。
- "不清理会怎样"的失败形态是按合并语义推演的（旧 3 个 `.o` 加新 3 个 `.o` 计数 6），安装器对已存在目录的真实覆盖行为未实测；假设 `.run` 整体替换 vendor 目录与日志措辞不符。
- `--install-path` 直接给 `<CANN根>/opp` 的安装方式未测试；仅符号链接（不改 config.ini）是否已够用未单独验证。
- 符号链接与 config.ini 修改作用于共享 CANN 安装目录，CANN 升级或重装后需重做，多用户共享环境可能影响他人。

## 来源与关联

- 来源：cleanup_vendors_before_reinstall.md（`ops/ascendc/runbooks/compilation/`），支持重装清理的判别信号与合并升级语义。
- 来源：custom_opp_install_path_vendors_layout.md（同目录），支持 --install-path 落点与符号链接修法。
- 来源：vendors_custom_suffix_path.md（同目录），支持 `_custom` 后缀与查找路径契约。
- 多 vendor 并存时同名库互相遮蔽的判定见 [多 vendor 共存的加载源冲突](multi-vendor-library-conflicts.md)；只同步部分安装子目录留下的旧库见 [安装目录遮蔽新构建](stale-installed-artifacts-shadow-build.md)。
