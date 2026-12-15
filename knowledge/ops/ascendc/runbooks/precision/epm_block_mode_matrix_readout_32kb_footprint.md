---
type: "Runbook"
title: epM MATRIX 读出实际写 32KB，垃圾尾会砸下一个 UB 槽
description: 本实测中 BLOCK_MODE_MATRIX 读出 16KB 数据却写 32KB（来源文档未定义该足迹）；统一缓冲别名后 16KB 垃圾尾落进相邻槽，破坏 tAT 读出，误差随运行变化。给 cbuf 预留“尾部落入死槽”的布局。
tags: [task.debugging, topic.memory, topic.attention]
status: stable
sources:
  - resource: cann-docs-raw/asc-devkit/docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/cube_compute_store/DataCopy_L0CToUB.md
    role: supporting
created_at: '2026-12-03T12:38:37Z'
updated_at: '2026-12-11T07:14:16Z'
platforms: ["310p"]
---

# epM MATRIX 读出实际写 32KB，垃圾尾会砸下一个 UB 槽

## 现象

把 NS 的 f32 主本与 f16 NZ 操作数改造成“常驻 UB/L1”的快道后，Lp=128 的 case23/36 精度失败，且**同一个二进制两次运行的总误差不同**（一次 0.476，一次 0.066 量级）——典型的“某块内存被踩、内容取决于上一次运行残留”的指纹。逐段 dump 显示 NS 的 inv/s3 探针都与基线一致，惟 tAT 的 mh0 读出被破坏。

## 适用场景

- 工程形态：kernel 直调（raw-launch），L0C→UB 读出用 `DataCopy` 的 `BLOCK_MODE_MATRIX`（epM）模式。
- API 路径：`DataCopy(dstUB, l0c, DataCopyParams{..., BLOCK_MODE_MATRIX})`；多个 `LocalTensor` 槽在同一个 `TBuf` 上按 offset 别名。
- 验证过的平台与 CANN 版本：Ascend 310P3（DAV_2002）+ CANN 9.1.0（上板实测）。
- 适用粒度：310P 上 `BLOCK_MODE_MATRIX` 读出的本实测形状；其他形状/平台未验证。
- 路线优先级：`recommended_fastpath`。
- 不适用/未验证：逐元素/普通 block 模式的读出不受影响；未在 A2/A3 验证。

## 根因

`BLOCK_MODE_MATRIX` 的读出对 `[64,64]` f32（16KB）在本实测中写入 **32KB**（16KB 逻辑数据 + 16KB 尾；来源文档只定义 16×16 fractal 与参数单位，未声明 2× 足迹）。原布局里 `cbuf`（读出目标）紧邻 `nsA`，而 `nsA` 在该相位之后会被重建，所以“垃圾尾踩 nsA”一直无害。把缓冲统一别名（为了 UB 常驻）后，`cbuf` 落到了 `shf` 前面：垃圾尾踩进 `shf`，而 `shf` 正是 mh0 的 tAT 读出要用的平面 → tAT 被污染。误差“随运行变化”是因为被踩内容取决于 UB 里上一次的残留。

## 解决配方

before（统一别名后 `cbuf` 落在会破坏 `shf` 的位置）：

```cpp
    LocalTensor<float> cbuf = nsMem[SL_UA * M64 * M64];       // slot 7
```

after（把 `cbuf` 放到 slot2，让 16KB 垃圾尾落到 slot3——读出相位已死亡/可重建的槽）：

```cpp
    // 临时别名只选对应相位已死亡/会重建的槽。epM 读出另带 16KB 垃圾尾：
    // cbuf 放 slot2，尾部落入 slot3（同原布局 cbuf→nsA 的安全关系）；
    // 快道 NS 内不使用 cbuf，NS 后只需 L1 的 INV f16，f32 slot2 可复用。
    LocalTensor<float> cbuf = nsMem[SL_INV * M64 * M64];      // slot 2 (+slot3 epM 尾)
```

## 设计决策

- 修“布局”而不是“缩小读出”：本实测足迹为 32KB；本卡未找到关闭该足迹的参数，未证明不可关闭。
- 选择 slot2/slot3 作为 cbuf/尾部落点：slot2 在该相位后只以 f16 形式驻 L1（f32 主本可复用），slot3 是读出相位已死亡的槽；两者都不被后续有效数据依赖。
- 属 `recommended_fastpath`。

## 系统信息

- 工具链：CANN 9.1.0 / Ascend310P3。
- 相关文件：`kernel/op75_nyst_a_310p.cpp`（NS 槽别名、L0C→UB 读出）。
- 探针：同二进制跑两次比较总误差（是否变化）；逐段 workspace dump 与基线对拍。

## 预防

- 在本平台该模式下，按实测 **2× 尺寸** 预留尾部空间；换形状/平台前先做足迹探针，把“尾部落点”写进缓冲布局注释。
- 改变 UB 槽别名关系时，逐槽重算“谁的尾部落到谁头上”；不要假设“之前无害”在别名后仍无害。
- 用“同二进制两次运行误差是否一致”快速区分竞态/踩踏与确定性数值偏差。

## 验证信号

来源：op75 第 1 轮 B 变体（NS UB/L1 常驻），Lp=128 例失败且误差随运行变化，定位后调整 cbuf 槽位。

- 修复前：case23 err 6.615e-02、case36 err 1.134e+01（门限 1.0e-3/1.051e-3），同二进制两次运行总误差不同（0.476 vs 0.066 量级）（来源平台：310p；证据等级：tool_observed + agent_reported 的重跑对比）。
- 修复后：定向 4 例 `==== 4/4 PASS ====`（来源平台：310p；证据等级：tool_observed）。
- 该变体最终全量主精度 50/50 PASS（来源平台：310p；证据等级：tool_observed）。

## 失效边界

- 只在用 `BLOCK_MODE_MATRIX` 读出且目标后方有活跃缓冲时出现；单槽独占/尾部留空的布局不受影响。
- 未验证场景：A2/A3 的该 block mode 足迹是否也是 2×（未验证）。
- 未决项：无。

## 坏实践

- 按“逻辑尺寸”给读出缓冲分配空间，忽略 block mode 的写入足迹。
- 改动 UB 别名关系后不重算尾部落点；靠“之前没问题”推断安全。

## 误诊

- 先怀疑“出口侧竞态”（因为误差随运行变化、unit 0 对其它错），交叉定位后才落到 epM 足迹（agent_reported）。
- 一度以为“L0B 槽 8KB/16KB 步长”是根因（记忆里确有类似律），排除后转向读出足迹（agent_reported）。
