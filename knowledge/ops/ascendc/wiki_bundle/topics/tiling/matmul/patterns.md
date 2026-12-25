# MatMul 类算子场景路由

> 本文档用于平台判定与 C API 开发路径路由，不把低阶矩阵指令冒充 Host Tiling 生成器。

---

## 平台路由

| 目标平台 | NpuArch | 开发路径 | 查阅入口 |
|---|---|---|---|
| Atlas A2 / A3 | `DAV_2201` | Cube C API，显式 L1/L0 分块、同步和写回 | [MatMul](ascendc-api-matmul-tiling.md) / [GroupedMatmul](ascendc-api-gmm-tiling.md) |
| Ascend 950 | `DAV_3510` | Cube C API + 按需 VF，核实该架构分形和参数 | 同左，按平台重新核实原型与容量 |

---

## A2 / A3 路径（DAV_2201）

保留 MatMul 的 L2 / Block / BaseBlock 切分和 GroupedMatmul 的组间负载均衡；删除无等价 C 接口的高阶 Matmul 对象、Host GetTiling 生成器及框架 tiling 结构用法。`asc_mmad` 只承担 L0A/L0B→L0C 计算。

来源：`asc-devkit: docs/zh/api/SIMD-API/c_api/cube_compute/mmad_compute/asc_mmad.md`、`asc-devkit: docs/zh/api/SIMD-API/c_api/cube_datamove/cube_compute_load/`。

---

## A5 路径（DAV_3510）

3510 同样存在基础 Cube C API，不再要求必须走 C++ tensor 封装。不能照搬 2201 的参数、布局或 buffer 预算；`asc_mmad` 的 `disable_gemv` 不等同于 2201 的 `k_direction_align`。

来源与 supported_dtypes 选择见 Kernel API 查询（`skill:asc-harness-query-find-kernel-apis`） 返回的接口声明和限制。
