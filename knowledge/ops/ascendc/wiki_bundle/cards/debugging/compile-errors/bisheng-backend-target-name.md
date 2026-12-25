---
title: 310P bisheng 拒绝命名空间作用域的裸 constexpr：加 static 变内部链接
summary: 310P（dav-m200）的 bisheng 后端不接受 aicore 代码里命名空间作用域的裸 constexpr 常量，下游报错是连锁失败，不会提示缺 static。namespace 下常量一律写成 static constexpr；需要存续于宏展开上下文时可用 #define 宏替代。
use_when:
  - kernel 头里 namespace 下写了 `constexpr int32_t` 常量，310P 构建报 global constant not allowed in aicore
  - 常量块是从 host 侧或 950 侧模板原样拷进 dav-m200 kernel 头的
  - 同一声明加 static 后编译通过，去掉又失败
platforms: [310p]
exec_model: []
scope: [toolchain, kernel]
tags: [domain/build, domain/migration, symptom/compile-error, mechanism/compile-support, tool/bisheng]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/ec_290_bisheng_310p_dav_m200_backend_rejects_plain_name.md
---

# 310P bisheng 拒绝命名空间作用域的裸 constexpr：加 static 变内部链接

## 适用条件

- Ascend310P3（dav-m200）上 bisheng 310p 编译 lane 的 aicore 翻译单元约束，CANN 9.1.0；bisheng 版本未记录。
- 典型触发：从 host 侧或 950 侧模板原样拷贝 constexpr 常量块进 dav-m200 的 kernel 头。
- 950、a2 等其他平台未观察也未验证；该约束是否随 bisheng 版本变化未知。

## 要点

**判别。** kernel 设备代码里命名空间作用域的 `constexpr int32_t X = ...`（不带 static）在 310p lane 编译失败；同一声明加 `static`（内部链接）即编过。下游 fatal 常是 `global constant not allowed in aicore` 一类的连锁报错，不会提示缺 static，容易把排查引向模板实参或头文件包含方向。

**处理。** 310p lane 的 aicore 翻译单元里，命名空间作用域常量统一写 `static constexpr`，这也是该 lane 早期 kernel 沿用的既有约定：

```cpp
namespace op_ns {
static constexpr int32_t S2_MAX = 512;
static constexpr int32_t C8_MAX = 512;
static constexpr int32_t LANE_UNIT = 64;   // VSEL/Compare 粒度
}
```

**宏替代。** 另一个算子用预处理器 `#define` 宏替代命名空间常量，同样编过并随 kernel 上板跑通。常量必须存续于宏展开上下文时用宏，其余场景首选 `static constexpr`。

**高发场景。** 任何新的 dav-m200 kernel 头从 host 侧或 950 侧模板逐字拷贝 constexpr 常量块，都会命中该约束；拷完先补 static 再构建。

## 验证与边界

- 实测一：某算子 310p 构建在第 3 轮迭代拒绝了裸 constexpr 形态；改 static 后的形态随 kernel 上板，各阶段用例全部通过（CANN 9.1.0）。
- 实测二：swi_glu_quant 310p 的命名空间 `constexpr float` 命中同一报错，改宏形态修复后上板 35/35 通过。
- 两个形态都是单点实测；950 上未观察到该约束，但"950 允许裸 constexpr"没有专门验证，跨平台拷代码时以目标平台构建为准。

## 来源与关联

- 来源：ec_290_bisheng_310p_dav_m200_backend_rejects_plain_name.md（`ops/ascendc/runbooks/compilation/`），支持报错形态、static 修复与宏替代两条实测。
- 同为 bisheng 编译期问题的 half 类型未定义见 [aic_obj 编译报 half 未定义](half-macro-undefined-aic-obj.md)。
- 编译失败的整体排查顺序见 [编译失败诊断流程](../diagnosis-methods/compile-failure-diagnosis-flow.md)。
