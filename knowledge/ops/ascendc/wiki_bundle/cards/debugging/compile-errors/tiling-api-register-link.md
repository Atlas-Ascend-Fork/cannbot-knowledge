---
title: libtiling_api 报 undefined symbol CheckAlignAndGenPlaceHolder
summary: 独立编译 host .so 只链 -ltiling_api 时，ctypes.CDLL 加载报 undefined symbol: optiling::TilingDef::CheckAlignAndGenPlaceHolder。libtiling_api.a 依赖 libregister.so 导出 TilingDef 实现，须在 -ltiling_api 后补 -lregister。
use_when:
  - ctypes.CDLL 导入 .so 报 CheckAlignAndGenPlaceHolder 未定义而编译无错
  - nm 见 TilingDef::CheckAlignAndGenPlaceHolder 或 SaveToBuffer 为 U
platforms: [950]
exec_model: []
scope: [host, toolchain]
tags: [domain/build, domain/tiling-data, symptom/link-error, mechanism/namespace-lookup, api/TilingDef, api/CheckAlignAndGenPlaceHolder, api/libtiling_api, api/libregister, tool/ld]
status: stable
sources:
  - cannbot-knowledge@39655da8997dbb75c9a124205cd2eaaa2616fc24:knowledge/ops/ascendc/apis/utils_api/tiling_data_structure_register/tiling_data_struct_definition.md
  - cannbot-knowledge@39655da8997dbb75c9a124205cd2eaaa2616fc24:knowledge/ops/ascendc/apis/simd_api/general_description_and_constraints.md
  - cannbot-knowledge@39655da8997dbb75c9a124205cd2eaaa2616fc24:knowledge/ops/ascendc/runbooks/validations/op_host_ut_gcov_cov_so_swap.md
---

# libtiling_api 报 undefined symbol CheckAlignAndGenPlaceHolder

## 适用条件

- Ascend 950（dav-3510）与 CANN 9.x（含 9.3.0）手工 `build.sh`/CMake 构建 host `.so`（`ctypes.CDLL`）或二进制且使用 `optiling::TilingDef` / 高阶 API Host Tiling。

## 要点

文档确认 `TilingDef` 含内部对齐接口 `CheckAlignAndGenPlaceHolder`/`SaveToBuffer`，高阶 API 需链 `libtiling_api.a`，且 host UT 配方将 `libtiling_api.a` 与 `libregister.so` 成对链接。静态库在链接 `.so` 时默认允许未解析符号，至 `ctypes.CDLL` 加载阶段才暴露；本地环境可用 `nm` 直接核验符号归属：

```bash
# 修复：-lregister 置于 -ltiling_api 之后
bisheng -shared -fPIC op.asc -o libop.so -L"$ASCEND_HOME_PATH/lib64" \
  -lascendcl -lplatform -ltiling_api -lregister
# 复现与核验（本机 CANN 工具链）：
nm -C "$ASCEND_HOME_PATH/lib64/libtiling_api.a" | grep CheckAlignAndGenPlaceHolder
nm -D -C "$ASCEND_HOME_PATH/lib64/libregister.so" | grep CheckAlignAndGenPlaceHolder
nm -D -C libop.so | grep "U optiling::TilingDef"
```

| 报错/现象 | 根因 | 修复 |
| --- | --- | --- |
| `ctypes.CDLL` 报 `CheckAlignAndGenPlaceHolder` 未定义 | 漏链 `libregister.so` | `-ltiling_api` 后补 `-lregister` |
| 加 `-lregister` 仍未解析 | 写在 `-ltiling_api` 前 | 改为 `-ltiling_api -lregister` |
| `libregister.so: cannot open` | 未配 CANN 环境 | 先 `source "$ASCEND_HOME_PATH/set_env.sh"` |

## 验证与边界

- 证据边界：接口归属与双库并链见来源文档；`U`/`T` 具体符号分布为 CANN 9.3.0 本地实测（950 GroupedMatmulSwigluQuant 补 `-lregister` 后加载及 20/20 全过），跨 CANN 版本须用上述 `nm` 命令复核。不用高阶 Tiling 则移除 `-ltiling_api`。

## 来源与关联

- 来源：tiling_data_struct_definition.md、general_description_and_constraints.md、op_host_ut_gcov_cov_so_swap.md 及 CANN 9.3.0 `nm` 复核。
- 关联：[op_api UT 链接库](../../environment/build-and-package/opapi-ut-link-libraries.md)、[op_host 直连 libruntime](../../environment/build-and-package/ophost-libruntime-internal-symbol.md)。
