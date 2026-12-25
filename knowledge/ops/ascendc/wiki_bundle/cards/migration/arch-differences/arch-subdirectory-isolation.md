---
title: 按架构子目录隔离专属 API：根目录只放跨架构代码，arch35 内核按四条剥离规则改
summary: 按 NPU_ARCH 派生架构子目录的 CMake 会把算子根目录 .cpp 对所有架构编译，只有 arch_<X>/ 子目录按架构编译；dav-3510 专属 API（RegTensor、get_aiv_num、aicpu tiling）留在根目录会让 dav-2201 全量构建因未定义符号 exit=2。修法是移入 arch_3510/、兼容版本放 arch_2201/、根目录只留共享头文件。arch35 内核从 V220 移植通常是四条剥离规则的删改而非重写。
use_when:
  - 全量构建 make 返回 exit=2，单算子构建却通过，不知道错误出在谁的代码里
  - 报错的 .cpp 是兄弟算子的根目录代码，未定义符号在当前架构后端找不到定义
  - 复制 V220 kernel 进 arch35/ 后编译报 ToFloat 类型受限或 reg 头冲突
  - arch35 文件行数与原文件差了一截，怀疑自己在重写而不是移植
platforms: [a3, 950]
exec_model: []
scope: [toolchain, kernel]
tags: [domain/build, domain/migration, symptom/build-failure, symptom/compile-error, mechanism/api-difference, technique/probe, api/ToFloat, api/ReinterpretCast, api/get_aiv_num, tool/cmake]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/cmake_arch_dav_3510_api.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/p_p90_v220_v351_a3_a5_arch35_surgical_strip_pattern_fo.md
---

# 按架构子目录隔离专属 API：根目录只放跨架构代码，arch35 内核按四条剥离规则改

## 适用条件

- 构建系统按 `NPU_ARCH` 派生架构子目录的工程（如 dav-3510/dav-2201 映射到 `arch_3510`/`arch_2201`），算子要同时在多架构上编译；或把 V220（arch22）kernel 移植成 arch35 kernel 的场景。
- 构建隔离行为在 Ascend950PR（dav-3510）上实测，CANN 版本未记录；剥离规则在 V220 到 arch35 的多个算子移植上验证。
- 不适用没有架构子目录派生机制的旧版 CMake 工程；那些工程要用编译宏手工隔离，注意别留下会编译的死分支。

## 要点

**全量构建失败先隔离错误来源。** 这类 CMake 的 `file(GLOB_RECURSE)` 把算子根目录 .cpp（排除 `arch_*` 子目录）当作跨架构代码对所有架构编译，只有当前架构的 `arch_<X>/*.cpp` 按架构编译。目标算子的 arch 子目录代码与兄弟算子的根目录代码混在一起报错时，用单算子构建切开：

```bash
cmake .. -DTARGET_DEVICE=ASCEND -DNPU_ARCH=dav-2201 -DOPERATOR_NAME=<算子名> && make -j64
```

单算子构建通过而全量构建报未定义符号，再看报错的 .cpp 文件名和符号（RegTensor、MicroAPI、get_aiv_num、aicpu tiling 一类）：符号是 dav-3510 专属而文件在算子根目录，即命中。实测案例：dequant_swiglu_quant 迁移后 dav-2201 全量构建 exit=2，失败来自兄弟算子根目录代码引用专属 API，目标算子的 `arch_2201/` 代码本身干净。

**布局规则：根目录只留跨架构共享代码。** dav-3510 专属的 kernel/layer 代码移入 `arch_3510/`，dav-2201 兼容版本移入 `arch_2201/`，根目录只保留跨架构共享的 struct 声明头文件。修完后 dav-3510 clean 构建与 dav-2201 单算子构建都应 exit=0。

**arch35 内核从 V220 复制后做四条剥离。** 移植主体是删改，不是重写：

1. 删 `#include "impl/dav_c220/kernel_operator_reg_others_impl.h"`。V220 专属头；arch35 的寄存器式原语由默认 `kernel_operator.h` 提供，显式 include 在 arch35 上冲突。
2. 删 BF16 条件编译块。`#if defined(__CCE_AICORE__) && __CCE_AICORE__ == 220` 的 V220 分支删掉，保留 `#else` 里的通用分支主体；arch35 的寄存器式向量运算无条件支持 BF16/FP16/FP32。
3. 审计 `ToFloat<>`。arch35 把 `ToFloat<T>` 限制在 T 为 bfloat16_t、fp8_e5m2_t、fp8_e4m3fn_t；half 源要先 reinterpret：

```cpp
// V220：float v = ToFloat(logProbTensor.GetValue(0));          // T = half
// arch35：
float v = ToFloat(logProbTensor.template ReinterpretCast<bfloat16_t>().GetValue(0));
```

4. 头文件不动。保留 `kernel_operator.h` 与 `kernel_tiling/kernel_tiling.h`，arch35 文件一般不需要新增 include。

**四条反模式。** 不要删算法主体，只改平台接插件；不要在 arch35/ 文件里再加 `__CCE_AICORE__ == 300` 之类包装，目录本身已限定架构；不要显式 include `impl/dav_v300/*` 头，除非某个原语确实需要；不要拿 V220 条件编译当插入点翻转宏，那会留下能编译的死分支。

**用行数差做完成度自检。** 机械移植的行数差通常小于 10 行（实测一个算子 831 行变 830 行，只是删 include 和条件编译）；arch35 文件与原文件行数差超过约 10% 时，多半已经在重写而非移植，回头核对改动范围是否该升级到重写层级。另一种做法是从算法说明全新编写 arch35 文件（实测一个算子全新编写后 8 个用例逐 bit 通过，审计 grep 零残留）：

```bash
grep -nE "dav_c220|__CCE_AICORE__ == 220|ToFloat<|__NPU_ARCH__" <算子>/op_kernel/arch35/*.h <算子>/op_kernel/arch35/*.cpp
```

期望零匹配。走复制剥离还是全新编写：算法说明独立权威、维护得起两份并行 kernel 时选全新编写；只有 V220 源码权威时选剥离。

## 验证与边界

- 构建隔离：dav-2201 全量构建 exit=2、单算子构建 exit=0（.so 1.29MB）、移目录后双构建 exit=0，均在 Ascend950PR（dav-3510）实测；CANN 版本未记录，换版本先确认 GLOB_RECURSE 的排除规则没变。
- 剥离规则：V220 include 冲突、BF16 无条件支持、ToFloat 类型限制均来自 arch35 移植实测；831 到 830 行与 8 用例逐 bit 通过分别对应两个算子。
- 行数差小于 10 行是这两个算子的经验值，不是硬阈值；结构复杂的算子剥离后行数差会更大，此时看 diff 内容而不是行数。
- ToFloat 的完整类型限制以目标 SDK 的头文件为准，新增 dtype 后范围可能变化。
- 根目录代码引用专属 API 的错误有时被报错输出的重定向掩住，grep 失败输出里的文件名比看退出码更可靠。

## 来源与关联

- 来源：cmake_arch_dav_3510_api.md（`ops/ascendc/runbooks/compilation/`），支持 GLOB_RECURSE 隔离机制、单算子构建探针与目录移动修法；p_p90_v220_v351_a3_a5_arch35_surgical_strip_pattern_fo.md（`ops/ascendc/optimizations/`），支持四条剥离规则、反模式清单、行数自检与全新编写做法。
- 哪些 API 属于架构专属、要移入子目录的清单见 [2201 到 3510 差异对照](diff-a2-950-api-hardware.md)。
- 动手前定改动层级见[迁移分级决策树](porting-tier-decision-tree.md)。
- 编译配置的静态预防规则见[构建配置预防规则](../../environment/build-and-package/build-config-prevention-rules.md)。
