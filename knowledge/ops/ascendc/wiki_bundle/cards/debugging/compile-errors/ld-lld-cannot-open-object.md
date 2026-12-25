---
title: ld.lld cannot open .o 是上游编译失败的链接噪声，过滤后找真错
summary: "构建末尾一长串 ld.lld: error: cannot open ..._mix_aiv_*.o: No such file or directory，看似链接器或路径问题，实为对应编译段（AIV 或 AIC）编译失败、.o 未生成。哪段 .o 缺失就是哪段失败；过滤 ld.lld 行重跑、清 kernel_meta 缓存或降为 -j1 串行重跑即可拿到真实 error 行。"
use_when:
  - 缺失对象全部是 _mix_aiv_*.o 或 _mix_aic_<N>.o，同段其余 .o 不在缺失列表
  - "顶层输出只有 python traceback 和 Exception: ... CompileStage.FATBIN，无任何 C++ error: 行"
  - stdout 与 kernel_meta 构建日志 grep error 全空，翻不到任何编译错误
  - -j8 并行构建失败，构建目录里 find *.log/*.err/*.mk 全部为空
platforms: [950]
exec_model: []
scope: [toolchain]
tags: [domain/build, symptom/build-failure, symptom/link-error, mechanism/stale-artifact, technique/rebuild-clean, tool/ld]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/ld_lld_cannot_open_mix_aiv.md
---

# ld.lld cannot open .o 是上游编译失败的链接噪声，过滤后找真错

## 适用条件

- 用算子仓 `build.sh` 构建且采用 cube/vec 双段编译的工程：AIC 段产 `_mix_aic_*.o`，AIV 段产 `_mix_aiv_*.o`，最后由 `ld.lld` 链接成 FATBIN。单段编译（无 AIV 阶段、不产 `_mix_aiv_*.o`）的仓不适用。
- 判别方法与四条探针在 Ascend 950 上实测命中（CANN 9.1.0 与 9.2.0 的多次独立构建）。其他 SoC 的双段编译模型相同，未上板验证。
- 清缓存后仍只见 .o 缺失的，属真实产物链问题（磁盘满、权限、链接器本身），不在本卡范围内。

## 要点

**判别：哪段 .o 缺失，就是哪段编译失败。** 缺失对象仅 `_mix_aiv_*.o` 是 AIV（vec）段编译失败，其 .o 未生成，链接阶段拿不到产物才报 cannot open；缺失对象是 `_mix_aic_<N>.o`（N 为核号，如 27、283）则是 AIC（cube）段失败。不在缺失列表里的同段产物说明那一段已编译通过。真实编译错误（undeclared identifier、no matching function 等）在 ld.lld 行之前的编译日志里，报错文本本身不含它。

**首选探针：过滤链接噪声重跑。**

```bash
bash build.sh --pkg --ops="<ops>" --soc=ascend950 2>&1 \
  | grep -E "error|Error|ERROR" \
  | grep -v "ld.lld" | grep -v "Traceback" | head -40
```

`grep -v "ld.lld"` 是关键，剥掉 cannot open 噪声后剩下的就是真实 error 行。无输出时改用不截断的全量重定向 `2>&1 | tee <log>` 后再检索，不要只看 `tail` 的顶层输出。

**探针无效时按形态升级。**

| 形态 | 探针 |
| --- | --- |
| 全量日志 grep error 仍无输出，错误被陈旧 kernel_meta 缓存吞掉 | 删 `operators/<pkg>/build/<Op>_<soc>/kernel_0/kernel_meta_<hash>_<hash>` 缓存目录后 `bash operators/build.sh <pkg>` 强制全量重编，真错直接出现在 stdout |
| 单 TU 多变体构建（`build/op_kernel/<OpType>_<soc>/kernel_N` + `bin_param/<OpType>-<op>-N.sh`），顶层只报 python 异常链 | 全量重建并 grep 错误行；或读 `<op>.make` 找到变体编译脚本手动执行 |
| `-j8` 并行构建下前端错误完全不被打印，失败产物不落盘 | `bash build.sh --soc=ascend950 -j1 2>&1 \| grep -i "error"` 串行重跑，失败发生在第一个编译单元，真实错误完整输出 |

手动执行 `bin_param` 脚本可能先撞 `ModuleNotFoundError: No module named 'impl.dynamic'`：该模块由完整构建流程生成并注入路径，独立执行上下文不可见。遇到它回到全量重建加 grep 的路线。

**拿到真错后按行修源码。** 实测过的真实错误样本：`no matching function for call to 'DataCopyPad'`、`use of undeclared identifier 'optiling'`、`no matching function for call to '<op>_0_tilingkey'`（自动生成 wrapper 的函数签名不匹配）、static assertion 失败。修复后 `-j8` 构建成功即完成闭环。

**不要绕开的弯路。** 把 cannot open .o 当成路径、权限或工具链未装去排查是最高频误诊；只 grep 现存 kernel_meta 目录里的日志就断定"没有编译错误"同样不可靠，缓存目录里的日志可能不对应本次失败。

## 验证与边界

- 四种形态均为 950 上的实测：初判形态（cube/vec 重构，`_mix_aiv_*.o` 缺失）；清缓存分支（CANN 9.2.0，清理后 stdout 出现 `no matching function for call to 'DataCopyPad'`）；单 TU 多变体分支（CANN 9.1.0，全量重建后 grep 出 `no matching function for call to '<op>_0_tilingkey'`）；并行掩盖分支（CANN 9.1.0，`-j8` 下 `_mix_aic_27.o/_mix_aic_283.o` 缺失且无源码错误，`-j1` 重跑输出 7 个源码级 error）。
- 修复源码后 `-j8` 构建成功并产出安装包，反证此前的 FATBIN 报错确由源码编译失败触发。
- 双段编译模型由报错命名与行为推断，未读构建系统实现源码；"陈旧缓存吞掉真错"是行为级结论，缓存跳过重编的确切条件未核实。
- `bin_param` 手动单跑时 `impl.dynamic` 导入失败的确切根因未追查，只确认了现象与绕过方式。
- 若构建系统未来改为某段失败即整体终止、不再进入 ld.lld 链接阶段，本判别失效。
- a2/a3 未验证，双段编译模型相同则判别可迁移；换 SoC 后先跑一次确认。

## 来源与关联

- 来源：ld_lld_cannot_open_mix_aiv.md（`ops/ascendc/runbooks/compilation/`），支持全部判别、四条探针与失效边界。
- 固定首错、签名判读的通用编译失败流程见 [编译失败诊断流程](../diagnosis-methods/compile-failure-diagnosis-flow.md)。
- kernel_meta 缓存的另一面（tiling 布局变更后须重编并清缓存）见 [TilingData 改布局后须重编 kernel 并清理 kernel meta 缓存](../host-and-tiling/tiling-layout-stale-meta.md)。
- 同为"ld.lld 缺 .o 次生噪声"入口的编译错误（arch22 禁 half 标量运算）见 [设备侧 bf16/fp16 标量的编译与运算限制](low-prec-scalar-cast.md)。
