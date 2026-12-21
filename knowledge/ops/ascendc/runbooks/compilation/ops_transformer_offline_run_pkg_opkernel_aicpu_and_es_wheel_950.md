---
type: Runbook
title: "ops-transformer 离线构建：AICPU 过滤与包解包陷阱"
description: "在离线容器中执行 cann/ops-transformer 的 Ascend 950 算子包构建（bash build.sh --pkg --soc=ascend950）时，默认已开启 ENABLE_AICPU=ON 同时打包 AI Core .o 与 libtransformer_aicpu_kernels.so，误传 --opkernel_aicpu 会覆盖目标集导致静默漏编 AI Core 核函数；同时给出 generate_es_package.cmake 离线补 --no-build-isolation 与 .run 包 --noexec --extract=<dir> 静态核验方法。"
tags:
  - task.debugging
  - topic.compilation
  - topic.implementation.operator_registration
status: draft
sources: []
created_at: "2026-11-26T11:45:00Z"
updated_at: "2026-11-26T11:45:00Z"
platforms:
  - "950"
aliases:
- --opkernel_aicpu
- generate_es_package.cmake
- libtransformer_aicpu_kernels.so
- es_math no-build-isolation
---

# ops-transformer 离线构建：AICPU 过滤与包解包陷阱

> **适用平台与版本**：Ascend 950（`ascend950` / `arch35`）、CANN 9.2、`cann/ops-transformer` 算子仓离线容器构建与 `.run` 自定义包核验。
>
> **来源说明（2026-11-26）**：构建参数行为、CMake 离线打包现象与 `.run` 解包命令来自 `Ascend 950` 算子包重构实测，因原始容器构建日志暂无法匿名公开获取，本卡按治理规范以 `draft` 收录。

## 适用场景

- 在无外网（Air-Gapped / `PIP_NO_INDEX=1`）构建容器中，基于 `cann/ops-transformer` 源码编译 `Ascend 950`（`--soc=ascend950`）全量或定向算子 `.run` 安装包，且目标算子同时依赖 **AI Core 核函数二进制（`.o` / `.json`）** 与 **AICPU 元数据算子库（`libtransformer_aicpu_kernels.so`，如 `quant_flash_attn_metadata`）**。
- 在不执行安装脚本污染宿主/容器全局 `$ASCEND_OPP_PATH` 的前提下，需静态解包 `.run` 产物核验 `.o`、`.json` 与 `.so` SHA-256 及字节完整性。

## 三类构建与解包陷阱机制

1. **误传 `--opkernel_aicpu` 导致静默漏编 AI Core `.o` 核函数**：
   在 `ops-transformer` 的默认构建配置中，执行 `bash build.sh --pkg --soc=ascend950` **默认已启用 `ENABLE_AICPU=ON`**，会在同一次构建中产出并打包 AI Core `.o / .json` 与 `libtransformer_aicpu_kernels.so`。若开发者为“确保编入 AICPU 元数据算子”而额外追加 `--opkernel_aicpu` 标志，脚本会将 CMake 构建目标集**覆盖收敛为仅编译 AICPU 目标（AICPU-only）**——最终 `build.sh` 退出码仍为 `0` 且成功产出 `.run` 包，但包内缺失全部 AI Core `.o` 核函数二进制！
2. **离线容器内 `generate_es_package.cmake` 构建 `es_math` wheel 联网失败**：
   `--pkg` 阶段会触发 `generate_es_package.cmake` 对 `es_math` 调用 `pip wheel`。该脚本默认未传 `--no-build-isolation`，导致 `pip` 尝试新建隔离构建虚拟环境并联网拉取 `setuptools` / `wheel` 构建依赖；在禁网容器或设置了 `PIP_NO_INDEX=1` 的环境中直接报错中断打包，即便容器基础 Python 环境已预装齐全所需构建包。
3. **自解压 `.run` 包不支持 `--target`，静默提取须用 `--noexec --extract=<dir>`**：
   `ops-transformer` 生成的 CANN 自解压 `.run` 封装脚本拦截了命令行参数解析，直接传入部分旧版归档工具习惯的 `--target <dir>` 会报参数非法或触发非预期安装分支；仅解包不执行安装脚本的标准参数组合为 **`--noexec --extract=<dir>`**。

## 标准离线构建与产物静态核验配方

```bash
# 1) 离线容器前置修复：若处于无外网 / PIP_NO_INDEX=1 环境，确保 generate_es_package.cmake 中
#    针对 es_math 的 pip wheel 调用附带 --no-build-isolation（复用容器已装 setuptools/wheel）：
grep -n "pip.*wheel" cmake/generate_es_package.cmake || grep -rn "es_math" cmake/
# 将对应 pip wheel 命令补充 --no-build-isolation 标志后再启动打包构建。

# 2) 同时需要 AI Core (.o/.json) 与 AICPU (libtransformer_aicpu_kernels.so) 时，
#    直接运行默认 --pkg（ENABLE_AICPU 默认已为 ON），切勿追加 --opkernel_aicpu！
export PIP_NO_INDEX=1
bash build.sh --pkg --soc=ascend950

# 3) 固定单一目标 .run 安装包，打印包身份（SHA-256），再用 --noexec --extract=<dir> 纯静态解包并逐项验收：
shopt -s nullglob
pkgs=(build_out/*.run)
test "${#pkgs[@]}" -eq 1 || { echo "Expected exactly 1 .run package, found ${#pkgs[@]}"; exit 1; }
RUN_PKG="${pkgs[0]}"
sha256sum "$RUN_PKG"

# 解包到一次性临时目录：原写法的 `rm -rf ./run_inspect` 会删掉调用者同名目录，属破坏性副作用
INSPECT_DIR="$(mktemp -d)"
trap 'rm -rf "$INSPECT_DIR"' EXIT
bash "$RUN_PKG" --noexec --extract="$INSPECT_DIR"

# 逐项核验目标算子 AI Core .o / 同名 .json / binary_info_config.json 及 AICPU .so 均存在且非空（-s）：
TARGET_OP="<op_snake_name>"  # 例如 quant_flash_attn
mapfile -t op_objs < <(find "$INSPECT_DIR" -type f -path "*ascend950*/${TARGET_OP}/*.o" -size +0c)
test "${#op_objs[@]}" -ge 1 || { echo "Missing non-empty AI Core .o for ${TARGET_OP}"; exit 1; }
for obj in "${op_objs[@]}"; do
    test -s "${obj%.o}.json" || { echo "Missing/empty companion .json for ${obj}"; exit 1; }
done
# binary_info_config.json 必须是【有效 JSON 且含目标算子条目】：仅 `-size +0c` 会让 `{}` 通过
bic="$(find "$INSPECT_DIR" -type f -path "*ascend950*/binary_info_config.json" -size +0c | head -n 1)"
test -n "$bic" || { echo "Missing binary_info_config.json"; exit 1; }
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if sys.argv[2] in json.dumps(d) else 1)' \
  "$bic" "$TARGET_OP" || { echo "binary_info_config.json invalid or has no ${TARGET_OP} entry"; exit 1; }
aicpu_so="$(find "$INSPECT_DIR" -type f -name "libtransformer_aicpu_kernels.so" -size +0c | head -n 1)"
test -s "$aicpu_so" || { echo "Missing/empty libtransformer_aicpu_kernels.so"; exit 1; }
sha256sum "${op_objs[0]}" "${op_objs[0]%.o}.json" "$aicpu_so"
```

## 验证信号

- 在 `ops-transformer` `ascend950` 构建中传入 `--opkernel_aicpu` 时，产物仅含 AICPU 库而省略 AI Core `.o`；移除 `--opkernel_aicpu` 直接执行 `bash build.sh --pkg --soc=ascend950` 后，`ENABLE_AICPU=ON` 默认生效，单次构建完整产出目标算子 `.o / .json` 与 `libtransformer_aicpu_kernels.so`（含 `quant_flash_attn_metadata`）（来源平台：Ascend 950；证据等级：artifact_verified）。
- 在禁网构建容器中为 `generate_es_package.cmake` 的 `es_math` `pip wheel` 步骤补加 `--no-build-isolation` 后，离线 wheel 打包一次通过，并通过 `--noexec --extract=<dir>` 解包完成二进制 SHA-256 对账（来源平台：Ascend 950；证据等级：tool_observed）。

## 失效边界

1. **纯 AICPU 增量调试例外**：若开发任务明确**只修改了 AICPU 算子源码**且仅需快速验证 `libtransformer_aicpu_kernels.so` 编译通过（无需生成完整可部署 AI Core + AICPU 合包），此时单独使用 `--opkernel_aicpu` 属于符合预期的定向加速手段，但严禁将该增量产物当作全量 `.run` 包覆盖安装到测试环境。
2. **容器基础依赖前提**：`--no-build-isolation` 生效的前提是当前构建 Python 环境中已安装匹配版本的 `pip`、`setuptools` 与 `wheel`；若极简镜像连基础构建工具都未预装，仍需先从本地 wheel 缓存目录（`--find-links`）离线安装构建工具。
3. **仓间脚本差异**：本卡结论基于 `cann/ops-transformer` 的 `build.sh` 与 `generate_es_package.cmake`；其他独立算子仓（如纯 Ascend C 单算子模板工程或不含 `es_math` 的仓）未必包含 `ENABLE_AICPU=ON` 默认值或 `generate_es_package.cmake` 阶段，迁移前应先 `grep` 对应仓的 `build.sh` 默认开关。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`build.sh --pkg --soc=ascend950 --noexec --extract`

## 相关知识

- 内置知识卡 `ops/ascendc/runbooks/compilation/ol_158_phase_c_build_register_exit_code`：`build.sh --pkg` 在扁平源码树下因框架插件 `git rev-parse` 返回非零退出码时的 `.o / .json` 产物判读，与本卡 `rc=0` 但因 `--opkernel_aicpu` 静默漏编 `.o` 的反向假阳性互补。
- 内置知识卡 `ops/ascendc/runbooks/compilation/readonly_cann_opp_install_redirect`：拿到校验完好的 `.run` 包后，在只读共享 CANN 环境中通过预创建 `ASCEND_CUSTOM_OPP_PATH` 完成非 root 重定向安装。
- 内置知识卡 `ops/ascendc/runbooks/compilation/ascend950pr_soc_version_ascend950`：`--soc=ascend950` 计算单元命名与板卡型号的对应关系。
