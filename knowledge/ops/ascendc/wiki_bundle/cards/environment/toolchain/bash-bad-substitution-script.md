---
title: 310P 环境脚本报 bad substitution：bash 变量名不能以数字开头
summary: 部署或环境脚本按目标名拼接变量、展开 ${310P_EXTRA_LD_LIBRARY_PATH:-} 时直接报 bad substitution。bash 标识符不能以数字开头，310P、310B 这类目标名拼进变量名必然非法，与 :- 默认值语法无关。变量名加字母或下划线前缀，或改为按发现解析库路径。
use_when:
  - 执行到某一行 export 或变量赋值时 shell 直接退出，只打印 bad substitution
  - 变量名由目标名加固定后缀拼成，目标名取自配置（如 310P、310B）
  - 报错后下游找不到 libtorch_npu.so，本来正确的构建被拒收（INDEPENDENT_BUILD_ERROR）
platforms: [310p, 310b]
exec_model: []
scope: [toolchain]
tags: [domain/env-toolchain, symptom/env-error, symptom/build-failure, mechanism/macro-expansion, technique/guard-check, api/310P_EXTRA_LD_LIBRARY_PATH]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/ec_120_bash_bad_substitution_310p_extra_ld_library_path.md
---

# 310P 环境脚本报 bad substitution：bash 变量名不能以数字开头

## 适用条件

- 部署或环境脚本按目标模板化环境变量名，形如 ${<目标>_EXTRA_LD_LIBRARY_PATH}，并在本地加载环节展开它。目标名以数字开头时触发，310P、310B 按构造必然如此。
- bash 的标识符规则与平台无关；实测记录来自 Ascend310P3 上的一轮部署脚本排障（症状复现与修复同轮完成），310B 同理。
- 不覆盖变量名合法但取值错误、或引号拼接引起的其他展开错误。

## 要点

**判别：bad substitution 在含该展开的那一行解析期即报。** bash 变量名只能以字母或下划线开头，数字开头的目标名让 ${310P_EXTRA_LD_LIBRARY_PATH:-} 在该行解析时非法；写成 ${VAR:-默认} 还是 ${VAR} 无关紧要，默认值语法救不了非法标识符。按报错行号对应到脚本里含目标名展开的行即可确认：

```bash
# 触发形态
export LD_PATH="${310P_EXTRA_LD_LIBRARY_PATH:-}"
# 该行报 bad substitution
```

**处理：数字开头的目标名不做逐目标展开。** 已验证的做法是加标识符守卫：目标名不以字母或下划线开头时跳过逐目标变量求值，工具链库路径改为按发现解析，对齐构建链接目录去查找，不再依赖逐目标环境变量。自己写新脚本时同理：要么给变量名加字母或下划线前缀（如 _310P_...），要么不把目标名拼进变量名。

**同源风险：多点拼接改动后跑 bash -n。** 同一轮排查还发现过四处拼接点让脚本在 done/EOF 处语法损坏。部署前对改过的 shell 脚本跑一遍 bash -n，当场暴露这类损坏。

## 验证与边界

- 实测：Ascend310P3，症状复现与守卫修复在同一轮完成。bad substitution 对数字开头标识符是 bash 解析器行为，可推断适用于所有把这类目标名拼进变量名的脚本，不限于 310P。
- 守卫代码本身在未随卡迁移的部署脚本里，本卡只记录做法。
- INDEPENDENT_BUILD_ERROR 是当时上游检查给出的拒收标记，用于识别这一连锁；换了检查环境后拒收标记可能不同，判别以 bad substitution 报错为准。

## 来源与关联

- 来源：ec_120_bash_bad_substitution_310p_extra_ld_library_path.md（ops/ascendc/runbooks/compilation/），支持判别、机制与两条处理做法。
- 同属环境脚本与库路径问题：CANN 路径配置错误见 [A5_CANN_PATH 指到 toolkit 符号链接根](cann-path-symlink-layout.md)；LD 路径选错库的排查见 [多 vendor 共存库冲突](../build-and-package/multi-vendor-library-conflicts.md)。
