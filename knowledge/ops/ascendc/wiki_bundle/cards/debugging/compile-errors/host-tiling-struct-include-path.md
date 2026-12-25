---
title: host 编译找不到 op_kernel 下的 TilingData 头：三个 host 编译目标都要补 include 路径
summary: 打包构建 libascend_all_ops.so 时解析不到 <op>_tiling_struct.h。TilingData 头放在 op_kernel/arch35/ 而 host 侧用裸文件名 include 时，HOST_OPS_CXX_FLAGS、cust_optiling_obj、cust_proto_obj 三个 host 编译目标的 include 路径都要补上该目录；只补一个，换构建入口还会失败。
use_when:
  - "构建日志报 fatal error: <op>_tiling_struct.h: No such file or directory，出错行在 op_host 侧头文件"
  - arch35 glue 文件用相对路径能找到头，失败的是它 include 的 op_host 侧公共 tiling 头
  - 只给一个编译目标补了 include 路径，换一个构建入口（打包或 opbuild）又报同一个错
platforms: [950]
exec_model: []
scope: [toolchain]
tags: [domain/build, domain/tiling-data, symptom/compile-error, mechanism/namespace-lookup, technique/pin-path, tool/cmake, tool/opbuild]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/host_compile_tiling_struct_include_path.md
---

# host 编译找不到 op_kernel 下的 TilingData 头：三个 host 编译目标都要补 include 路径

## 适用条件

- 算子仓（ops-registry 风格 `operators/<Op>_package`）用 `./build.sh <Op>_package` 打包构建，host tiling 与 kernel 共享同一份 TilingData 结构体头，头放在 `op_kernel/arch35/`。
- Ascend 950（arch35）与 CANN 9.2.0 上实测闭环，host 编译器 GNU 13.3.0。其他 CANN 版本的 CMake 目标名与变量名可能不同，机制相同。
- 不覆盖报错落在 kernel 侧编译（ascendc_kernels 目标）的场景；TilingData 头与 host 源码同目录的工程不会触发。

## 要点

**判别。** 打包构建立即失败，报错形如：

```
-- Opbuild: compiling libascend_all_ops.so ...
CMake Error at CMakeLists.txt:143 (message):
  Failed to compile libascend_all_ops.so: In file included from
  .../op_host/arch35/<op>_tiling_arch35.cpp:30:
  .../op_host/arch35/../<op>_tiling_host.h:31:10:
  fatal error: <op>_tiling_struct.h: No such file or directory
```

三个特征同时成立即命中：报错在 host 侧 `libascend_all_ops.so` 编译阶段；出错行是共享 TilingData 头的裸文件名 include；该头实际位于 `op_kernel/arch35/`。arch35 glue（`op_host/arch35/<op>_tiling_arch35.cpp`）用相对路径能找到头，但它 include 的 `op_host/<op>_tiling_host.h` 在 host 编译单元里解析不到。

**处理。** 算子包 CMakeLists 里三个 host 编译目标都要补 `-I ${CMAKE_CURRENT_SOURCE_DIR}/op_kernel/arch35`：构建 `libascend_all_ops.so` 的 `execute_process` 所用的 `HOST_OPS_CXX_FLAGS`、`cust_optiling_obj`、`cust_proto_obj` 两个 OBJECT 库：

```cmake
set(HOST_OPS_CXX_FLAGS
    -g -fPIC -shared -std=c++17 -D_GLIBCXX_USE_CXX11_ABI=0 -O0
    -I ${CMAKE_CURRENT_SOURCE_DIR}
    -I ${CMAKE_CURRENT_SOURCE_DIR}/op_kernel
    -I ${CMAKE_CURRENT_SOURCE_DIR}/op_kernel/arch35
    -I ${CANN_INC}
    ...
)
```

只补一个目标不够：换一个构建入口（打包或 opbuild）仍会在没补的目标上失败。头文件放在 kernel 侧、host 裸文件名 include 是有意的设计：host tiling 纯计算层、TilingUT 与 kernel 测同一份结构体定义，拆成两份或复制一份会引入漂移，不推荐。同理不要在公共头里写 `../op_kernel/arch35/...` 这类相对路径绕过，glue 里可行，公共头会随 include 位置漂移。

## 验证与边界

- 修复后同一命令重跑：打包构建 SUCCESS，构建日志 grep `do not registe tiling struct` 零命中，同源 TilingUT 17/17 通过，aclnn 冒烟 3/3（fp32/fp16/bf16 两段式调用）。
- `cust_optiling_obj`、`cust_proto_obj` 与 `HOST_OPS_CXX_FLAGS` 是该算子包模板的命名；其他模板目标名不同，按"三个 host 编译入口都要补"的机制找对应目标（迁移推断，未逐模板验证）。
- 把 tiling_struct.h 移回 `op_host/` 后这些 include 路径变成多余但无害。

## 来源与关联

- 来源：host_compile_tiling_struct_include_path.md（`ops/ascendc/runbooks/compilation/`），支持判别特征、三目标修复与验证结论。
- TilingData 定义与注册宏自身的编译错误见 [TilingData 定义与注册的编译错误判别表](tiling-data-macro-compile.md)。
- 构建配置的静态预防规则见 [Ascend C 工程编译配置的静态预防规则](../../environment/build-and-package/build-config-prevention-rules.md)。
