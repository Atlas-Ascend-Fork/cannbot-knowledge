---
title: UT mock 平台参数怎么喂进 GetCoreNumAiv 与 UB：先 Init 再派生
summary: 让 Tiling UT 按指定核数与 UB 运行时，fe::PlatFormInfos 必须先 Init() 再 SetPlatformRes，否则写入被静默吞掉、查询返回 ok 但值为空。AIV 核数走 SoCInfo 的 vector_core_cnt 加 SetCoreNumByCoreType 派生，SetCoreNum 只喂 GetCoreNum；UB 读 AICoreSpec 的 ub_size，核数断言写不变式不写 faker 常量。
use_when:
  - "SetPlatformRes 之后 GetPlatformRes ok=1 但 val 是空串，GetCoreNumAiv 或 UB 查询返回 0"
  - "只调 SetCoreNum(N)，GetCoreNumAiv() 仍返回 0，怎么改标签拼写都不生效"
  - "UT 断言 blockDim 等于 faker 传入的核数常量，实际却是另一个值（设 48 得 34）"
  - "PlatformAscendC(nullptr) 构造后进程直接 Aborted (core dumped)，退出码 134"
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/tiling, domain/verification, symptom/wrong-result, mechanism/api-difference, technique/probe, api/PlatFormInfos, api/SetPlatformRes, api/SetCoreNumByCoreType, api/GetCoreNumAiv, api/GetLibApiWorkSpaceSize]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/ut_mock_platforminfos_socinfo_aicorespec_mapping.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/tilingut_corenum_invariant_not_faker_const.md
---

# UT mock 平台参数怎么喂进 GetCoreNumAiv 与 UB：先 Init 再派生

## 适用条件

- host 侧 tiling gtest 需要按用例控制核数与 UB（多核切分、容量钳制、少核平台场景），或任何要在本进程给 `PlatformAscendC` 喂平台参数的 host 程序。host UT 链接 PlatformAscendC 需静态库 libtiling_api.a 加 -lunified_dlog。
- 在 950 上实测（mock `Short_SoC_version=Ascend950`、`NpuArch=3510`）：键到查询的映射在 CANN 9.0.0-beta.2 与 9.1.0 用独立探针验证；核数断言的观测来自 9.2.0 的 faker 环境。全部结论为 host 侧 mock 语义，真机平台参数由框架注入，不经此路径。
- `GetUbBlockSize`/`GetCacheLineSize` 在该版本写死返回 32/256（platform_util.h 源码，无视 context 参数），mock 它们无效，oracle 直接钉死并注明出处。

## 要点

**先看映射表：写哪个键，控制哪个查询。**

| mock 写入 | 控制的查询 |
| --- | --- |
| SoCInfo 的 vector_core_cnt（配 core_type_list） | `GetCoreNumAiv()`、`GetCoreNumAic()`，经 SetCoreNumByCoreType 派生 |
| AICoreSpec 的 ub_size | `GetCoreMemSize(CoreMemType::UB)` |
| version 表（Short_SoC_version、NpuArch） | 按芯片类型取值的查询，如 `GetLibApiWorkSpaceSize()`（mock Ascend950 下恒 16777216，不随核数变） |

**顺序：先 Init() 再写。** `fe::PlatFormInfos` 默认构造不分配 impl，此时 `SetPlatformRes` 是静默 no-op，而 `GetPlatformRes` 仍返回 true、val 为空串。"查询成功但值为空"就是写入被吞的指纹，不要再对着返回值排查标签拼写。无 Init 状态下各种标签组合全部 coreNumAiv=0、ub=0。

**AIV 核数必须派生，直接塞值无效。** `SetCoreNum(N)` 只填 `GetCoreNum()`；`GetCoreNumAiv()` 读按 core type 派生的计数，要在 SoCInfo 设好 vector_core_cnt 与 core_type_list 之后调 `SetCoreNumByCoreType`。AICoreSpec 或 SoCInfo 里的 vector_core_cnt 不经派生不生效。派生入口跨版本有差异：CANN 9.0.0-beta.2 用 `core_type_list="AICore"` 加 `SetCoreNumByCoreType("AICore")` 即可控；9.1.0 实测需要 list 含 "VectorCore" 并 `SetCoreNumByCoreType("VectorCore")`。跨版本先跑探针重验派生入口。

```cpp
void PopulatePlatformInfo(fe::PlatFormInfos &info)
{
    info.Init();                       // 必须先分配 impl，否则写入被吞
    info.SetCoreNum(kCoreNum);
    std::map<std::string, std::string> soc;
    soc["ai_core_cnt"]     = "4";
    soc["vector_core_cnt"] = std::to_string(kCoreNum);
    soc["cube_core_cnt"]   = "4";
    soc["core_type_list"]  = "CubeCore,VectorCore";
    info.SetPlatformRes("SoCInfo", soc);

    std::map<std::string, std::string> spec;
    spec["ub_size"] = std::to_string(kUbSize);
    info.SetPlatformRes("AICoreSpec", spec);

    info.SetCoreNumByCoreType("VectorCore");   // 派生 GetCoreNumAiv 的计数

    std::map<std::string, std::string> ver;
    ver["Short_SoC_version"] = "Ascend950";
    ver["NpuArch"] = "3510";
    info.SetPlatformRes("version", ver);
}
```

**oracle 与被测实现各自查询同一张 mock 表。** 共享的平台量（如系统 workspace）让两边都查 mock，不复制数值：`GetLibApiWorkSpaceSize` 按芯片类型取值，version 表一旦改变，期望与行为同步漂移，比对的是公式而非常量。

**核数断言写不变式，不写 faker 常量。** 实测（950，CANN 9.2.0，faker 注入 48）`GetCoreNumAiv()` 返回 34 而非 48，映射机制未追明。tiling 按 `blockDim = min(任务数, 核数)` 截断本身正确，断言应校验设计语义：`blockDim > 0`、`blockDim <= batch`、`batchPerCore == CeilDiv(batch, blockDim)`。看到断言失败先分离框架行为与算子行为，不要改被测实现迁就测试值。需要精确控制核数的用例（如验证 batch 小于核数的边界），用上面的派生配方并探针确认后再写期望。

**边界行为可当负例用。** 空 impl 的 PlatFormInfos 下 `GetCoreNumAiv()` 与 `GetCoreMemSize(UB)` 安全返回 0，可构造"平台缺失"负例；`PlatformAscendC(nullptr)` 直接 Abort（退出码 134），构造参数必须非空。

## 验证与边界

- 映射（vector_core_cnt 到 GetCoreNumAiv、ub_size 到 UB）在 950、CANN 9.0.0-beta.2 与 9.1.0 探针实测；Init 缺失导致写入静默丢弃的机制经 libplatform.so 反汇编（impl 空指针直接跳过写入）加行为探针闭环。其他版本键名、优先级或派生入口可能变化。
- L1 对应 SoCInfo/memory_size、L2 对应 AICoreSpec/l2_size、HBM 对应 AICoreSpec/bt_size 等标签映射只有反汇编证据，未逐一探针验证，使用非 UB 内存类型前先跑探针。
- "设 48 得 34"的确切来源未定位；上板 blockDim 行为未在 UT 验证，faker 的核数常量与查询返回值不等价这一点正是不能硬编码的原因。
- SetCoreNumByCoreType 在 core_type_list 缺项时的回退行为未验证。

## 来源与关联

- 来源：ut_mock_platforminfos_socinfo_aicorespec_mapping.md（`ops/ascendc/runbooks/validations/`），支持映射表、Init 先行与派生语义；tilingut_corenum_invariant_not_faker_const.md（同目录），支持不变式断言写法与"设 48 得 34"观测。
- compileInfo 槽位引起的另一类 UT 段错误见 [Tiling UT 的 compileInfo 传 nullptr 无声段错误](tiling-ut-compileinfo-nullptr-segfault.md)。
