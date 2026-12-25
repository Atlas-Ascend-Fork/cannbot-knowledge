---
title: op_api UT 起不来或链不过：驱动库缺路径用 set_env.sh，缺 libacl_rt 补链接清单
summary: op_api UT 二进制报 libascend_hal.so 打不开，因为它是 NPU 驱动库、又是 CANN 运行库的间接依赖，RUNPATH 不传递，只有 set_env.sh 注入的 LD_LIBRARY_PATH 覆盖得到。UT 新引入 aclrtMemcpy 等 runtime API 时链接期报 DSO missing from command line，要在 CMakeLists 补链 libacl_rt.so。
use_when:
  - "运行 op_api UT 报 error while loading shared libraries: libascend_hal.so: cannot open shared object file"
  - 把 libascend_hal.so 拷到二进制旁或 LD_PRELOAD 后仍然找不到
  - "cmake 链接阶段报 error adding symbols: DSO missing from command line，且报错指认 libacl_rt.so"
platforms: [950]
exec_model: []
scope: [toolchain]
tags: [domain/build, domain/verification, symptom/env-error, symptom/link-error, mechanism/namespace-lookup, technique/pin-path, api/LD_LIBRARY_PATH, api/aclrtMemcpy, tool/cmake, tool/ld]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/libascend_hal_runpath_indirect_dep_set_env.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/op_api_ut_link_libacl_rt.md
---

# op_api UT 起不来或链不过：驱动库缺路径用 set_env.sh，缺 libacl_rt 补链接清单

## 适用条件

- 自定义算子仓的 op_api 层 gtest UT（链接 libcust_opapi、libopapi、libnnopbase、libplatform 等），在装了 NPU 驱动的宿主机上直接运行或构建。
- 两条结论均在 Ascend950PR 加 CANN 9.1.0 的 x86_64 宿主机上实测。库路径以标准安装布局为准，定制安装路径的机器以 set_env.sh 展开结果为准；容器内无驱动的环境库物理缺失，不适用。
- UT 用 dlopen 或 mock 隔离 runtime 符号的构建方式未验证。

## 要点

**起不来先分清"库不存在"还是"搜不到"。** `libascend_hal.so` 不在 CANN 安装树的 lib64 里，物理位置是 NPU 驱动目录：

```bash
find $ASCEND_HOME_PATH -name "libascend_hal.so"          # 只有 devlib/device/ 与 lib64/device/lib64/ 的拷贝，主 lib64 没有
find /usr/local/Ascend/driver/lib64 -name "libascend_hal*"   # 真正被加载的：driver/lib64/driver/libascend_hal.so
```

它是 libplatform 等 CANN 运行库的间接依赖，而二进制的 RUNPATH（如 `$ORIGIN:<CANN根>/lib64`）只解析直接依赖、不传递给间接依赖。已实测无效的三条路：把 devlib 下的拷贝件放到 `$ORIGIN` 旁、对只读权限拷贝件 `chmod 755`、`LD_PRELOAD` 该拷贝件（ld.so 报 cannot be preloaded）。库权限和 RUNPATH 都不是根因，缺的是搜索路径里的驱动目录。

**处理是 source 官方环境脚本。** set_env.sh 会把 `/usr/local/Ascend/driver/lib64`、`.../common`、`.../driver` 三个驱动目录追加进 `LD_LIBRARY_PATH`：

```bash
cd operators/<op>/tests/ut && source "$ASCEND_HOME_PATH/set_env.sh" && ./build/op_api/<op>_op_api_ut
```

run.sh 里也放在执行二进制之前 source。驱动层库（`libascend_hal.so`、`libdrvdav*` 等）缺失一律先查驱动目录，不在 CANN 安装树里找。

**链不过时看报错指认的库。** UT 的 CMakeLists 此前只链 metadef 系（libmetadef、libregister、libgraph、libplatform 等），op_api 层元数据操作够用；一旦 op_api 源码新增 `aclrtMemcpy` 这类 `acl/acl_rt.h` runtime API，新式链接默认（`--as-needed` 加 DSO 校验）直接失败：

```text
/usr/bin/ld: ...aclnn_<op>.cpp.o: undefined reference to symbol 'aclrtMemcpy'
/usr/bin/ld: <CANN>/lib64/libacl_rt.so: error adding symbols: DSO missing from command line
```

报错已指认符号所在库，改 `LD_LIBRARY_PATH` 没有用，那是运行期搜索路径。修法是在 `tests/ut/op_api/CMakeLists.txt` 的 `target_link_libraries` 清单末尾补一行，重新 `cmake .. && make`：

```cmake
$ENV{ASCEND_HOME_PATH}/lib64/libacl_rt.so
```

引入其他 runtime 域的 API 时按报错指认逐个补：aclrtMalloc 系同属 libacl_rt.so，msprof 系是别的库。

## 验证与边界

- `libascend_hal.so` 的诊断链与 source 修复在 950 加 CANN 9.1.0 实测：修复前无论 `LD_LIBRARY_PATH` 怎么指都报同一错误，source 后 23 个 op_api 用例全过，整包 run.sh 干净重建 55/55（op_host 32 加 op_api 23）通过。
- 补链 libacl_rt.so 在同版本实测：补库重新配置构建后 `Built target <op>_op_api_ut`，UT 可运行。
- set_env.sh 同时改写 LD_LIBRARY_PATH、ASCEND_HOME_PATH、PATH 等多个变量；只取驱动目录手工拼最小 `LD_LIBRARY_PATH` 的集合（common 与 driver 子目录哪些必需）未逐项验证。
- RUNPATH 不解析间接依赖是链接器行为，跨版本成立，但未在其他 CANN 版本复测本场景。

## 来源与关联

- 来源：libascend_hal_runpath_indirect_dep_set_env.md（`ops/ascendc/runbooks/compilation/`），支持驱动库位置、RUNPATH 不传递与 source 修复。
- 来源：op_api_ut_link_libacl_rt.md（同目录），支持 DSO missing 的根因与补链修法。
- op_host 直连 libruntime 内部符号导致的另一类安装后 undefined symbol 见 [op_host tiling 直连 libruntime 内部符号：构建能过、安装拒装 undefined symbol](ophost-libruntime-internal-symbol.md)；kernel 二进制未重编造成的链接噪声见 [ld.lld cannot open .o 是上游编译失败的链接噪声，过滤后找真错](../../debugging/compile-errors/ld-lld-cannot-open-object.md)。
