---
type: "Runbook"
title: "L0A 面预装数随 kw 缩放致第二 Mmad 读陈旧面"
description: "裸 Mmad 双片链里 A 面数按 kWidth/KCH 计算而不是固定每组槽位数时，kw=64 只装 1 面，第二个 Mmad 消费 l0a 陈旧数据；面数必须取 NW/KCH 与 kw 解耦。"
tags: [task.debugging, topic.precision, topic.programming_model.execution_unit.cube]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_load/LoadData_3D.md
    role: supporting
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/mmad_compute/Mmad.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-04T01:47:01Z'
platforms: ["310p"]
---

# L0A 面预装数随 kw 缩放致第二 Mmad 读陈旧面

## 现象

在 Ascend 310P3（dav-m200）上为一个稀疏注意力算子（QKᵀ→softmax→PV，Q/K/V 全在核内裸 `Mmad` 完成）写 v2 主核：Q 面用 `LoadData3D` 从 L1 预装进 L0A 双槽，K 以 kw=64 双片（每片 k=64）或 kw=128 单片两种 `kWidth` 形态累加。首次上板跑惰性单例探针（4 个代表用例 × 2 种 kw），**两种 kw 全部失败且误差量级相同**：`e_o≈8.8~9.8`（≈V 值域，即 PV 路径整体污染），而参考轨迹 `e_r≈3e-3~2e-2`，`nan=False`。例（c06 kw=128 dt=float32）：`e_o=9.108e+00 e_r=7.866e-03 FAIL`；c06 kw=64：`e_o=9.654e+00 FAIL`。改任何 kw 都不生效是第一指纹——初判共因为共享 A 面装载段（后被 kw=128 修复后仍失败否定，见 [dav-m200 kw=128 单片 Mmad 宽 Nd2Nz 不可用](dav_m200_k128_single_mmad_wide_nd2nz_banned.md)）。

## 适用场景

- 工程形态：kernel 直调（torch-extension raw-launch 裸 `Mmad`/`LoadData3D` 形态，非 Matmul 对象）。
- API 路径：`LoadData3D`（L1→L0A A 面预装）+ `Mmad`（同一 L0C 分组累加链）；参数 `kWidth`/`kw` 为可调 k 分片宽度。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002/dav-m200），CANN 9.1.0。
- 适用粒度（transfer_scope）：`operator_family`（一切"多 k 片共用 L0A 槽位分组累加"的裸 cube 内核）。
- 路线优先级：`recommended_fastpath`（面数与 kw 解耦是正确性修复，不增加成本）。
- 明确不适用/未验证：Matmul 对象（`REGIST_MATMUL_OBJ`）路线的槽位管理由框架接管，未验证同陷阱。

## 根因

预装 A 面的循环上界写成了随 k 分片宽度缩放的形式，导致 kw=64 时每组只预装 1 张 A 面，而 kc 链的第二个 Mmad 仍按双槽布局读 `l0a[M64*KCH]`（第二槽），读到上一单元残留的陈旧面：

- 错误推导链：`kFaces = kw / KCH` → kw=64 时 `kFaces=1`（只装槽 0），kw=128 时 `kFaces=2`；
- 但分组 Mmad 链的槽位消费由矩阵分组宽度 `NW` 决定，与 kw 无关：每组恒消费 `NW/KCH = 128/64 = 2` 张 A 面（kw=64 双片各自读一槽，kw=128 单 Mmad 跨两槽）；
- 第二槽未被本单元写入 → 第二片 Mmad 的 A 操作数是陈旧数据 → S=Q·Kᵀ 半边错 → softmax 后 PV 全错，误差量级自然落在 V 值域（≈9）。

判别探针（python 复刻 host staging 链，对拍 staged 域，见 companion 配方）：staged 域对 gold 误差 0.0078 正常（host staging 无辜），`vT layout ok: False` 直接指认 kernel 侧装载/布局。

## 判别方法

1. 双 kw 形态同错、误差量级相同 → 排除 kw 本身，锁定共享的 A 面装载段。
2. 用 python 按 host 相同步骤复刻 staging（index_select→pad→transpose），对拍 staged 域数值：staged 域干净则 host 无辜。
3. 检查 `LoadData3D` 预装循环上界与 `Mmad` 槽位消费是否同源：面数必须由分组宽度（`NW/KCH`）决定，不能由 k 分片宽度（`kw/KCH`）决定。

## 解决配方

before（错误，面数随 kw 缩放）：

```cpp
    const int32_t face = KCH;                             // LoadData3D 面宽恒 64
    const int32_t kFaces = kw / KCH;                      // 每 Mmad 的 A 面数
```

after（正确，面数与 kw 解耦、由分组槽位决定）：

```cpp
    const int32_t face = KCH;                             // LoadData3D 面宽恒 64
    const int32_t kFaces = NW / KCH;                      // 每组 A 面数恒 2（面预装与
    //   kw 无关: kw=64 双片各自读一槽, kw=128 单 Mmad 跨两槽）
```

## 设计决策

- 选"面数=NW/KCH 固定值"而不是"按 kw 重排槽位"：前者一处改动、两条 kw 路径共享同一不变量；后者要把 Mmad 槽位寻址参数化，扩大改动面。
- 该修复顺带证明 kw=128 单 Mmad 形态在本片仍数值错（另卡判负），本卡只闭合"陈旧面"这一根因。

## 预防

- 裸 Mmad 内核里，凡是"L0A/L0B 槽位消费数"一律以矩阵分组几何（m/n/k 分块宽度）计算，禁止用可调性能参数（kw、tile 宽）直接推导。
- code review 检查项：`for (kcg = 0; kcg < kFaces; ++kcg) LoadData(l0a[kcg*...])` 的上界来源是否与 `Mmad` 的 A 操作数偏移同源。

## 验证信号

- 修复后 kw=64 四例全过且 `e_o==e_r`（轨迹与参考逐位一致）：`c06 e_o=7.866e-03=e_r PASS；c32 7.754e-03 PASS；c33 3.030e-03 PASS；c12 2.083e-02 PASS`（来源平台：310p；证据等级：tool_observed）。
- 同一构建下 kw=128 四例仍 FAIL（`e_o≈8.8~9.8`），证明剩余错误属 k=128 形态自身的另一根因（来源平台：310p；证据等级：tool_observed）。
- 后续以该修复版本完成全量精度 50/50 PASS（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 本卡只覆盖"面预装数与槽位消费不一致"根因；kw=128 宽 k 形态的错误另见判负卡。
- 未决项：无（根因已到机制层并实测闭合）。

## 坏实践

- 用性能可调参数（kw）推导结构性槽位数量——性能开关改变的是每条 Mmad 的 k 宽，不应改变 L0 槽位布局不变量。

## 误诊

- 初步怀疑"P strip 收窄破坏 anz→l1aP 连续性"（旧布局 strip 间 1024 节距假设）并先改了逐 strip 拷贝——无效，e_o≈9 不变；该假设为误诊，真因在 A 面预装数。
