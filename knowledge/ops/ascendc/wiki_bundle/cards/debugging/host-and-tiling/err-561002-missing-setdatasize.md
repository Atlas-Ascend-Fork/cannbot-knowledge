---
title: TilingData 传到 kernel 被截断：host 缺 SetDataSize 或 default 档过小
summary: kernel 读 TilingData 后段字段得 0 或垃圾、搬运循环零次执行、输出保持初始值，是 tiling 数据在传递中被截断。两条链：host TilingFunc 填完字段没调 SetDataSize，框架按默认小 data_size 只传结构体头部；多档 TilingData 时 REGISTER_TILING_DEFAULT 取了小档，opParaSize 覆盖不了大档，须取最大档。
use_when:
  - ST 几乎全红，通过的只有 identity 类旁路用例，输出缓冲与未跑 kernel 时几乎一致
  - kernel 编译通过、.text 非空、能被 dispatch，但 GET_TILING_DATA 解析出的 perCoreCount 等字段是 0
  - 大 RANK 档输出全 NaN（预填 NaN 未被覆写），小 RANK 回归正常
  - 黑盒报 errno[561002] Check NnopbaseExecutorTilingAndUpdateBinInfo(executor) failed
platforms: [950]
exec_model: []
scope: [host, kernel]
tags: [domain/tiling-data, symptom/wrong-result, mechanism/tiling-data-layout, technique/probe, api/SetDataSize, api/REGISTER_TILING_DEFAULT, api/REGISTER_TILING_FOR_TILINGKEY, api/GET_TILING_DATA_WITH_STRUCT, tool/opbuild, error/561002]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/host_setdatasize_tilingdata.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/register_tiling_default_nan.md
---

# TilingData 传到 kernel 被截断：host 缺 SetDataSize 或 default 档过小

## 适用条件

- op_host 自定义 TilingData 结构体、op_kernel 用 GET_TILING_DATA 或 GET_TILING_DATA_WITH_STRUCT 解析的 aclnn 算子。使用框架内置 TilingData（无自定义结构体）的算子不涉及这条传递链。
- 缺 SetDataSize 一条在 Ascend950、CANN 9.1.0 实测；default 档过小一条在 Ascend950、CANN 9.0.0-beta.2 实测。机制是框架层与 opbuild 层的通用行为，跨平台与跨版本推断可迁移，未逐一验证。
- 不覆盖 TilingData 改布局后旧 kernel 读错偏移的问题，那种情况要重编 kernel 并清缓存。

## 要点

**先确认截断，再分两条链。** 共同机制是 kernel 收到的 tiling 字节数小于结构体实际大小：头部字段读出来是对的，靠后的字段是 0 或垃圾，kernel 用这些字段算出的循环边界失效（如 `end = start + perCoreCount` 中 perCoreCount=0，DataCopyPad 一次都不执行），输出保持框架初始化状态。两条链的信号与修复对照：

| 判别信号 | 成因 | 修复 |
| --- | --- | --- |
| host 文件里 grep SetDataSize 命中 0 次；所有档位全红 | TilingFunc 没声明 data_size | 填完字段后调 SetDataSize(sizeof(结构体)) |
| kernel json 的 opParaSize 小于最大档 sizeof；只有大档全 NaN，小档正常 | REGISTER_TILING_DEFAULT 取了小档 | default 改取最大档 struct |

**链一：host 缺 SetDataSize。** 框架按 rawTilingData 的 data_size 决定从 GM 搬给 kernel 的 tiling 字节数，未显式声明时沿用一个很小的默认值。实测例：240 字节的 BatchToSpaceTilingData 只有头部被传输，ST 765 个用例仅 6 个通过，且这 6 个全是 int64 identity（block_shape=[1,1] crops=0），走的是框架不依赖 kernel 输出的旁路。修复是在 TilingFunc 里字段填完、SetBlockDim 与 SetTilingKey 之前加一行：

```cpp
    td->outH = outH;
    td->outW = outW;
    rawTilingData->SetDataSize(sizeof(BatchToSpaceTilingData));
    context->SetBlockDim(realCoreNum);
```

判别时拿本仓已验证可跑的算子 host（如 TileWithAxis、AddCustom）与本算子做 diff，对照同一位置有没有这行调用。注意识别假改善：通过的 identity 用例是框架旁路而非 kernel 写对；调试中用 `context->SetTilingKey(0)` 绕过 tilingKey 分发能让通过数从 6 升到 24，那是把路由问题掩盖了，不触及截断根因。

**链二：多档 TilingData 时 default 取了小档。** 每档 RANK 一个 struct 加一个 TilingKey 的模板 kernel 里，`REGISTER_TILING_DEFAULT` 决定 opbuild 推导的 opParaSize 上界，`REGISTER_TILING_FOR_TILINGKEY` 不会把它抬到大档。当 default 写在 `if constexpr` 之外并取小档 struct 时，所有实例化共享小档的 opParaSize，大档 kernel 用 GET_TILING_DATA_WITH_STRUCT 读 220 字节，后段字段落在未初始化区间，输出全 NaN。探针是读安装目录 kernel json 的 opParaSize 与手算 struct 尺寸比对，实测规律为 opParaSize = default struct 尺寸 + 8：修复前 132（=124+8，小档），取大档后 228（=220+8，大档）。

```bash
for f in <安装目录>/op_impl/ai_core/tbe/kernel/ascend950/<op_dir>/*.json; do
  python3 -c "import json; d=json.load(open('$f')); print(d.get('opParaSize'))"
done
```

修复规则：一个翻译单元存在多档 struct 时，REGISTER_TILING_DEFAULT 必须取最大档，让 opParaSize 覆盖所有实例化。小档 kernel 只读 buffer 前段子集，host 写入的小档数据位于前段，后段虽是垃圾但小档不读，回归不退化。反例：把 default 移进两个 `if constexpr` 分支、每档各放一个，opbuild 直接报 `Only one default tiling structure can be configured.`，一个翻译单元只允许一个 default，此路不通。

**两条链的交叉信号。** 链二的黑盒全量跑还观察到 `errno[561002] ... Check NnopbaseExecutorTilingAndUpdateBinInfo(executor) failed`，与 tiling struct 注册尺寸不足同类；链一表现为几乎全红而黑盒错误码未必出现。见到 561002 先查 tiling 尺寸与声明，再考虑 kernel 计算链。

## 验证与边界

- 链一实测 Ascend950、CANN 9.1.0：765 用例 6 通过、TilingFunc 尾部逐字恢复确认缺 SetDataSize、对照算子同位置有该调用；插入后全量重跑通过，但重跑的原始记录未保存，通过率数字以转述为据。
- 链二实测 Ascend950、CANN 9.0.0-beta.2：修复前 opParaSize=132 对所有 kernel json 成立、大档全 NaN；取大档后 opParaSize=228 且小档回归不退化。
- opParaSize 的 +8 字节开销来源（tiling buffer 头还是 TilingKey 字段）未读框架源码确认，由 132/228 两点观测推断，换版本先重新核对。
- 链一"框架默认 data_size 很小、只传头部"由"头部字段正确、后续字段 0/垃圾"的运行表现推断，确切字节数未直接观测。
- 两类平台版本各只测了一个；`SetDataSize` 是框架层 API、`REGISTER_TILING_DEFAULT` 到 opParaSize 是 opbuild 通用推导机制，跨平台推断可迁移，a2/a3 未实测。

## 来源与关联

- 来源：host_setdatasize_tilingdata.md（`ops/ascendc/runbooks/precision/`），支持链一的判别探针、机制与 identity 旁路判读；register_tiling_default_nan.md（`ops/ascendc/runbooks/compilation/`），支持链二的 opParaSize 推导规律、探针与"只允许一个 default"反例。
- TilingData 定义与注册宏自身的编译报错见 [TilingData 定义与注册宏的编译错误](../compile-errors/tiling-data-macro-compile.md)。
- 改了 TilingData 布局后旧 kernel 读错偏移的同类问题见 [TilingData 改布局后须重编 kernel 并清理 kernel meta 缓存](tiling-layout-stale-meta.md)。
