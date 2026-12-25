---
title: RegBase VF 编译错误按固定顺序修：先核对 MicroAPI 命名空间，禁止直接降级高层 API
summary: Ascend 950 上 RegBase/MicroAPI kernel 编译失败时，按四步顺序修复：确认 AscendC::MicroAPI 是 AscendC::Reg 的命名空间别名并核对实际头文件、对照 reg_compute 头文件适配 API 签名、修 include 路径、全部无效才降级对应分支。RegTensor/MaskReg 等模板结构原样保留；VF 舍入与高层 API 可能不同，精度用例须含边界值。
use_when:
  - 950 的 RegBase kernel 编译报 MicroAPI 类型或 API 找不到，工程里另有一套同名包装头
  - 固定版本 kernel_macros.h 声明的别名与工程内 symbols 对不上
  - VF 化改写后编译过了，精度用例在求逆一类函数上失败
platforms: [950]
exec_model: [regbase]
scope: [kernel, toolchain]
tags: [domain/compute-regbase, domain/build, symptom/compile-error, mechanism/namespace-lookup, mechanism/compile-support, technique/pin-path, api/MicroAPI, api/RegTensor]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/opstune/mechanisms/ascendc_regbase_vf.md
---

# RegBase VF 编译错误按固定顺序修：先核对 MicroAPI 命名空间，禁止直接降级高层 API

## 适用条件

- Ascend 950（编译目标 ascend950 / dav-3510）上的 RegBase/MicroAPI kernel：数据驻留 RegTensor、以 `__simd_vf__` 计算的多步融合链。适用场景是 UB 带宽已成约束、中间值生命周期短的向量算子把计算下沉到 VF 时遇到的编译问题。
- 本卡的机制与修复顺序只在 950 验证。A2/A3 必须保留原实现分支，不下沉此路径；实施前先确认编译目标。
- 不覆盖 RegBase 的运行期问题（掩码计数器、LocalMemBar 上下文等），也不覆盖寄存器压力的调优本身。

## 要点

**修复按固定顺序走，禁止一报错就降级。** 模板里的 RegTensor、MaskReg、LoadAsFp32、StoreFromFp32 等 MicroAPI VF 计算结构必须原样保留；遇到编译错误先按下面四步修，全部无效才降级**对应分支**，并记录尝试过的修复与失败原因：

1. 核对命名空间别名。`AscendC::MicroAPI` 是 `AscendC::Reg` 的别名：固定版本的 `impl/basic_api/kernel_macros.h` 在 `namespace AscendC` 内声明 `namespace MicroAPI = Reg;`。工程里常有自己的同名包装头，核对实际包含的是哪一份，别把两套定义混用。
2. API 签名适配。对照 `$ASCEND_HOME_PATH/.../reg_compute/` 下的实际头文件核对每个调用的参数形态，高阶 API 的习惯参数在 MicroAPI 下不通用。
3. include 路径修正。包装头与真实头文件的路径都可能引起"找不到类型"，先确认编译命令里的搜索路径。
4. 全部无效才降级对应分支。降级是分支级的回退，不是把整条 VF 链推倒。

**编译过不代表精度等价。** VF 计算的舍入行为与高层 API 可能不同，求逆类函数 VF 化后出现过精度用例失败。精度用例必须覆盖边界值与异常位型；判定改写收益时按 msprof 的 vec_ratio、vec_fp32_ratio 变化加 wall 时间收益复采。

**回滚条件。** 编译修复三步无效且降级后无收益，或精度位型失败，revert 整个 VF 分支并保留兼容分支；寄存器压力与 spill 是该范式的固有反证，中间值驻留与寄存器上限冲突时回到高层 API。

## 验证与边界

- 命名空间别名与修复顺序来自 950 上 RegBase 最佳实践与 `kernel_macros.h` 的实现核对；"MicroAPI = Reg 别名"绑定固定版本的 `impl/basic_api/kernel_macros.h`，其他版本先 grep 头文件确认别名仍在。
- VF 与高层 API 舍入不同为单点观测（求逆 VF 化案例），差异的具体舍入规则未定量刻画，只作"精度用例须加边界值"的依据。
- 平台边界（仅 A5、A2/A3 保留兼容分支）为该机制的适用声明；A2/A3 上下沉的行为未验证。
- `vec_ratio`/`vec_fp32_ratio` 是收益判定的伴随信号，本卡不给出具体数值口径。

## 来源与关联

- 来源：ascendc_regbase_vf.md（`ops/ascendc/optimizations/opstune/mechanisms/`），支持修复顺序、命名空间别名、精度风险与平台边界。
- RegBase 驻留计算链的写法见 [中间结果留在 RegTensor 的计算链](../../implementation/compute/regtensor-resident-compute-chains.md)。
- `AscendC::` 前缀用在全局命名空间符号上的另一类命名空间报错见 [AscendC 前缀致全局符号编译失败](ascendc-prefix-global-symbols.md)。
