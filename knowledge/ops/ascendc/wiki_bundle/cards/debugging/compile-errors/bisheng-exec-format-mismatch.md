---
title: bisheng 包装脚本缺 shebang：构建报 Exec format error 或 errno 8
summary: bisheng 构建链在执行新生成的包装脚本时失败，shell 报拒绝执行、Python 构建驱动报 errno 8，被拒文件是 build/gen_bisheng_dir 下缺首行解释器声明的 shell 脚本。补上首行即可继续；每次 clean build 都重新生成坏文件，修复要重做或固化成 cmake 之后的自动步骤。
use_when:
  - "shell 侧报 Exec format error: bisheng，Python 驱动侧报 OSError: [Errno 8]，被拒路径是 build/gen_bisheng_dir/bisheng"
  - rm -rf build 重新 cmake 后同一错误再次出现
  - 该文件首行没有 #! 开头
platforms: [950]
exec_model: []
scope: [toolchain]
tags: [domain/build, symptom/build-failure, mechanism/stale-artifact, tool/bisheng, tool/cmake]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/ec_48_exec_format_error_bisheng_oserror_errno_8_bisheng.md
---

# bisheng 包装脚本缺 shebang：构建报 Exec format error 或 errno 8

## 适用条件

- Ascend 950PR（CANN 9.0.0）上的单次观测，bisheng 编译链；错误来自构建产物，与算子代码无关。
- 报错文本有两个变体：shell 报 `Exec format error: bisheng`，Python 构建驱动报 `OSError: [Errno 8]`，都指向 `build/gen_bisheng_dir/bisheng`。

## 要点

**判别。** 构建在调用编译器一步失败时，先看被拒执行的文件本身：

```bash
head -1 build/gen_bisheng_dir/bisheng
```

首行不是 `#!` 开头即命中：该文件是构建生成的 shell 包装脚本，缺 shebang 时多数 Linux 加载器拒绝 exec，于是 shell 侧报 Exec format error、Python 驱动侧报 errno 8。文件内容本身是正常脚本，问题只在首行那一个声明。

**处理。** 首行补上 shebang：

```bash
sed -i '1i#!/bin/bash' build/gen_bisheng_dir/bisheng
```

补完直接重跑构建命令即可继续，不需要重新 cmake。脚本其余内容通常没有问题，不要顺手改脚本逻辑。

**它会反复出现。** 每次 clean build（`rm -rf build && cmake ...`）都会重新生成这个坏脚本，sed 修复只对当前产物有效。要么每轮 clean 后重做，要么把这条 sed 固化成 cmake 之后的自动步骤，一劳永逸。排障时如果发现"上一轮修过又坏了"，先确认中间是否做过 clean，再怀疑别的根因。

## 验证与边界

- 单次观测（Ascend 950PR，CANN 9.0.0）：来源把它列为该环境常见编译错误速查的第一条；clean 后复现、补 shebang 后恢复的循环被多次走通。
- 生成器为何产出缺 shebang 的脚本未深挖；换 CANN 版本后若不再复现，可跳过此修复。
- 错误发生在执行 bisheng 包装脚本这一步，与 kernel 源码和编译参数无关；同期存在的其他编译错误在脚本修复后照常暴露，不要把后续错误当成这次修复引入的回归。

## 来源与关联

- 来源：ec_48_exec_format_error_bisheng_oserror_errno_8_bisheng.md（`ops/ascendc/runbooks/compilation/`），支持判别、sed 修复与 clean 后复发的结论。
- bisheng 编译链的另一个包含顺序问题见 [aic_obj 编译报 half 未定义](half-macro-undefined-aic-obj.md)。
- 增量构建沿用旧产物造成的"修复无效"见 [修复"无效"的高发根因：增量构建沿用旧二进制](../../environment/build-and-package/stale-kernel-binary-after-rebuild.md)。
