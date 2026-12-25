# 设计参考查找与构建契约

先完成目标代际与能力筛选，再按 [C API 实施契约](c_api_implementation.md) 实现。不匹配的模板只能作为算法参考。

## 查找链路

从 `index.md` 的算子分类表进入目标族 `guide.md`，在方案表选择算法，读取说明及源码分析材料。落地位于目标工程，保留数据流和数值语义，基础接口统一改为 C API；历史摘录的张量、队列或整算子调用不能直接复制。

1. 在目标工程的 `op_kernel/` 实现所选方案，在入口按分支条件派发。
2. 对比源/目标构建契约，调整 VF 入口、include、C API 签名和 TilingData；逐项记录原因并做最小编译验证。不能修改 SDK。
3. 显式规划片上地址、双缓冲槽位及事件；保留寄存器热链、mask/tail、Cast/Pack、累加和运算顺序。

## VF 实施门禁

arch35 的寄存器 VF 实施先查询本库 [VF 范例库](arch35/regbase/README.md) 和 Wiki 优化专题 的开源算子表，命中后实际读取算法代码；两边均无时记录 `no_matching_reference_implementation`。旧接口只用于理解算法，使用目标 SDK 的 C API 重建实现。

本地条目的 `reference_only` 只表示算法和 shape/layout 可参考，不代表已有可编译的 C API 模板。所有候选须建立目标工程真实构建契约，并完成编译、精度、性能验证。

运行 `.agents/skills/asc-harness-query-find-samples/scripts/vf_preflight.py --project <candidate> --output <candidate>/vf-preflight.json --strict`，逐项核对 `vf_translation_units` 的最终后端命令和 include 闭包。采用 `__VEC_SCOPE__` 或 VF 调用时追加 `--expect-vf`；C API 的转换不使用旧 `CastTrait`，不要为满足旧探针而引入该类型或 `--expect-cast`。

## 编译失败时

保存真实编译命令和首错，对照目标 SDK 的 `c_api/asc_simd.h` 与被调用接口声明，核验架构、dtype、地址空间、重载和 VF 可见域。声明存在却在 combined host pass 报错时，先检查 host/device 边界，不推断为设备不支持。

[CANN / Reg VF 编译问题 FAQ](arch35/regbase/cann_version_compat_faq.md) 中的旧命名空间、CastTrait 和探针是历史兼容性证据；用于分析既有源码，不能作为 C API 实施步骤。C API 转换选择目标重载要求的舍入与位置模式，不复制旧 trait。

辅助探针失败不能替代真实候选构建结论。不能退回高阶接口，也不得修改 SDK；接口能力缺失时记录缺口与证据。
