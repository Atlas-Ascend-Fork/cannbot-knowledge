---
type: Runbook
title: bisheng -xasc 误抽取未链接 ET_REL 致 TPipe 析构 JTI0_0 零地址报错 507015 (errcode 259)
description: 排查 Ascend 950DT (dav-3510) 上通过 aclrtBinaryLoadFromData 加载 bisheng -xasc 产物时 AIC 触发 507015 / errcode 259 (scalar instruction abnormal) 的根因：-c 中间目标嵌入的是未链接 ET_REL，导致 ~TPipe() switch 跳转表 JTI0_0 与 g_cubeTPipePtr/g_vecTPipePtr 均为 0x0。
tags:
  - task.debugging
  - topic.implementation.error_handling
  - topic.implementation.kernel_launch
  - topic.programming_model.execution_unit.scalar
status: draft
sources: []
created_at: '2026-11-29T10:15:00Z'
updated_at: '2026-12-01T06:50:00Z'
platforms:
  - '950'
---

# bisheng -xasc 误抽取未链接 ET_REL 致 TPipe 析构 JTI0_0 零地址报错 507015 (errcode 259)

> **来源与复现边界（`draft`）**：故障与修复实测均源自 `Ascend950DT_9582` / `CANN 9.2.0` 团队记录（纯文本定位符，不含私有链接）：`ascend950-roofline-calibration`（`f43a5702` `Row 11 V3`）、`live_139_p5_r11_v3_20261129T0947Z`（Attempt 1 `ET_REL` 失败记录）与 `live_139_p5_r11_v3_20261129T0956Z`（Attempt 2 `ET_EXEC` 通过记录，`0c8ba02d…`）。

## 故障现象

在 Ascend 950DT (`Ascend950DT_9582`, `dav-3510`, `CANN 9.2.0 B201`) 上使用自定义 `bisheng -xasc --npu-arch=dav-3510` 编译并抽取设备 ELF、宿主侧经 `aclrtBinaryLoadFromData` + `aclrtLaunchKernelV2` 拉起含 `AscendC::TPipe` / `Matmul` 模板的 `MIX_AIC_1_2` 算子时：

- 运行期触发 `ACL_ERROR_RT_AICORE_EXCEPTION`（错误码 `507015`），device log 报告 AIC `errcode 259 (scalar instruction abnormal)`；
- 64 个 AIV 全部正常结束（`err=0`），AIC 也已跑完主体计算，却在函数尾声 `~TPipe()` 析构处崩溃。

> **与内置已知案例的区分**：内置 runbook `tpipe_eager_launch_507015_aivec_magic_patch` 处理的是拆分 `ccec` 编译 `AIV_ONLY` 算子时 `.so` stub 魔数（`0x43554245` CUBE vs `0x41415246` AIVEC）不匹配的问题；本案例是 `bisheng -xasc` 抽取的设备 ELF 处于未链接 `ET_REL` 状态导致跳转表和全局符号未重定位，两者根因与修复路径完全不同。

## 根因定位

1. 使用 `bisheng -xasc -c` 生成宿主中间 `.o` 文件时，其中内嵌的 `e_machine == 0x1029` 设备段是**未链接的可重定位对象（`e_type == 1`, `ET_REL`）**，而非已完成重定位的可执行镜像（`e_type == 2`, `ET_EXEC`）。
2. 当核函数仅由纯 RegBase 代码构成且 `.rela.text` 为 0（例如 `I22 DSA V21`）时，直接加载该 `ET_REL` 偶发不会暴露崩溃，从而掩盖了抽取脚本的缺陷。
3. 一旦核函数引入 `AscendC::TPipe` 或 `Matmul` 等依赖 `.rela.text` 重定位表的结构（在 Row 11 `MM candidate_v3` 中包含 `62` 条 `.rela.text` 记录），未链接的 `ET_REL` 中：
   - `~TPipe()` 内 switch 跳转表基址 `JTI0_0` 仍为未重定位的 `0x0`；
   - `g_cubeTPipePtr` 与 `g_vecTPipePtr` 符号偏移同时为 `0x0`；
   - AIC 执行到 `~TPipe()` 的间接跳转 `JUMP X7` 时跳往零地址区域，触发 `507015 / errcode 259`。

## 修复步骤与 Stage-1 强制防线

1. **改用 `-shared` 触发完整设备链接**：
   - 将核函数编译命令从 `bisheng -xasc -c` 改为 `bisheng -xasc -shared`（生成含完整链接设备段的临时 `.so`），使 `bisheng` 内部工具链完成 `dav-3510` 设备端链接与重定位，同时保留 `-O3 -DNDEBUG` 等原有优化选项。
2. **在 ELF 抽取脚本中强制执行 Stage-1 硬校验门禁**：
   - 仅接受同时满足 `e_machine == 0x1029` 且 `e_type == 2 (ET_EXEC)` 的内嵌设备 ELF，遇到 `e_type == 1 (ET_REL)` 直接报错失败；
   - 校验 `.rela.text` 已清零，且 `JTI0_0 > 0`（对含 `TPipe` 的核函数）。**"是否含 `TPipe`" 这个谓词必须来自被检 ELF 之外**——用构建清单显式声明（如 `uses_tpipe=true`）或源码 AST / 预处理检出 `AscendC::TPipe`，再与符号表是否存在 `g_cubeTPipePtr` / `g_vecTPipePtr` **交叉比对**：源码声明含 `TPipe` 而 ELF 缺符号或 `JTI0_0 == 0` 即 FAIL。若改从待检 ELF 自身推断该谓词，坏产物就能让这项检查静默跳过；
   - 若核函数同时使用 Cube 与 Vector `TPipe`，校验 `g_cubeTPipePtr != g_vecTPipePtr`（且非同为 `0x0`）。

## 实测验证证据

- **测试平台与版本**：`Ascend950DT_9582` (`dav-3510`), 编译环境 `CANN 9.2.0 B234`（零设备编译）, 运行环境 `CANN 9.2.0 B201` (`driver 25.1.rc5`), 算子 Row 11 `MM` (`4096^3` INT8->BF16, `MIX_AIC_1_2`)。
- **修复前（Stage-2 Attempt 1，`live_139_p5_r11_v3_20261129T0947Z`）**：抽取到 `e_type == 1 (ET_REL)`，含 `62` 条未解析 `.rela.text`，`JTI0_0 = 0x0`，`g_cubeTPipePtr = g_vecTPipePtr = 0x0` -> 在本次记录的 Stage-2 Attempt 1 失败尝试中实测触发 `507015 / errcode 259`（AIV 全过、AIC 死于 `~TPipe()`）。
- **修复后（Stage-2 Attempt 2，`live_139_p5_r11_v3_20261129T0956Z`）**：切换 `bisheng -xasc -shared` 抽取 `ET_EXEC`（`e_type == 2`, `JTI0_0 = 0x5788`, `g_cubeTPipePtr = 0x8`, `g_vecTPipePtr = 0x18`, `0` 溢出）-> 双向配对实测 `10/10` 热调用全部通过（`168.9100 / 167.3788 µs`），精度 `16,777,216/16,777,216` 全匹配且与冻结基线 `V2` BF16 输出逐位一致。

## 适用场景

- **适用**：在 `dav-3510` 上通过 `bisheng -xasc` 自主抽取设备 ELF 并使用 `aclrtBinaryLoadFromData` 加载的纯 CANN / `ctypes` 算子工程。

## 失效边界

- **不适用**：使用 `opbuild` / `aclnn` 官方标准打包流程（其自动完成设备链接）或 `ccec` 拆分编译产生 `AIV_ONLY` 魔数不匹配的场景（后者请参考 `tpipe_eager_launch_507015_aivec_magic_patch`）。

**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`507015 errcode 259 JTI0_0 ET_REL`、`bisheng -xasc ET_REL TPipe 析构 507015`、`aclrtBinaryLoadFromData e_type ET_EXEC g_cubeTPipePtr`
