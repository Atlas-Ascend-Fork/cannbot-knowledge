# 来源清单

由 `scripts/build_docs.py` 根据数据库里的来源登记生成，不要手工修改。登记在 `data/provenance/source_document.csv`。

共 44 份来源，支撑 2212 条事实（规格、核内指令吞吐、规格分档及其归属、SoC 版本号的编号规则、通路、约束、数据类型支持、队列深度、特性、架构变更和文档分歧）。

## 取数时固定的版本

| 来源仓库 | 固定到的版本 |
| --- | --- |
| AscendNPU-IR | d2a6661365ef65ca738cb66299449b2740c857eb |
| asc-devkit | f0163f918570fe7d3d63c034ce28b80ade33bf08 |
| cannbot-knowledge | 963f942962c3bcbd6d9d20adc13e4b1b8d3b8260、c35b8957034a7918db296cbd1ddd1bb3e3557a87 |
| mind-cluster | e57d767583221b88b0b71a2d92ec3537f01d1f45 |
| whitepaper | 01854763ca49998f8b6fceb6133e0e724463216c670141041ed0dded7e4e50cb |

仓库文档按提交号固定，在线地址也指向同一个提交。核对时先检出这个提交，再用 `query.py sources --verify-root`。

## 清单

### AscendNPU-IR（昇腾编译器的目标规格表）

| 来源编码 | 标题 | 类型 | 架构 | 事实数 | 路径 |
| --- | --- | --- | --- | --- | --- |
| `ir-target-spec` | AscendNPU-IR 目标芯片规格表（NPUTargetSpec.td） | compiler-target-table | 跨架构 | 141 | bishengir/include/bishengir/Dialect/HACC/Targets/NPUTargetSpec.td |

### asc-devkit（昇腾官方开发文档）

| 来源编码 | 标题 | 类型 | 架构 | 事实数 | 路径 |
| --- | --- | --- | --- | --- | --- |
| `devkit-api-alloc-event-id` | AllocEventID | api-reference | 跨架构 | 5 | docs/zh/api/SIMD-API/basic_api/resource_management/TPipe/AllocEventID.md |
| `devkit-api-builtin-dtypes` | 内置数据类型 | api-reference | 跨架构 | 81 | docs/zh/api/SIMD-API/basic_api/data_structures/builtin_data_types.md |
| `devkit-api-crosscore-setflag` | CrossCoreSetFlag | api-reference | 跨架构 | 20 | docs/zh/api/SIMD-API/basic_api/sync_control/inter_core_sync/CrossCoreSetFlag_ISASI.md |
| `devkit-api-cube-perf` | Cube指令理论性能汇总 | perf-appendix | 跨架构 | 151 | docs/zh/api/appendix/cube_instruction_theoretical_perf_summary.md |
| `devkit-api-hf32` | HF32 | api-reference | 跨架构 | 4 | docs/zh/api/SIMD-API/basic_api/cube_compute_ISASI/mmad_compute_key_features/HF32.md |
| `devkit-arch-2002` | NPU架构版本2002 | arch-spec | 2002 | 36 | docs/zh/guide/programming_guide/advanced_programming/hardware_implementation/architecture_spec/npu_arch_2002.md |
| `devkit-arch-2201` | NPU架构版本2201 | arch-spec | 2201 | 102 | docs/zh/guide/programming_guide/advanced_programming/hardware_implementation/architecture_spec/npu_arch_2201.md |
| `devkit-arch-3002` | NPU架构版本3002 | arch-spec | 3002 | 61 | docs/zh/guide/programming_guide/advanced_programming/hardware_implementation/architecture_spec/npu_arch_3002.md |
| `devkit-arch-3510` | NPU架构版本3510 | arch-spec | 3510 | 155 | docs/zh/guide/programming_guide/advanced_programming/hardware_implementation/architecture_spec/npu_arch_3510.md |
| `devkit-arch-guide` | Ascend NPU 架构指南 | arch-guide | 跨架构 | 18 | .agent/skills/asc-npu-arch/references/npu-arch-guide.md |
| `devkit-basic-architecture` | 基本架构 | architecture-overview | 跨架构 | 65 | docs/zh/guide/programming_guide/advanced_programming/hardware_implementation/basic_architecture.md |
| `devkit-capi-set-atomic-add-3510` | asc_set_atomic_add（DMA 原子累加配置） | api-reference | 3510 | 1 | docs/zh/api/SIMD-API/c_api/atomic/datamove_atomic/asc_set_atomic_add.md |
| `devkit-capi-set-gm2l1-nz-para-3510` | asc_set_gm2l1_nz_para（GM 到 L1 ND2NZ 参数配置） | api-reference | 3510 | 1 | docs/zh/api/SIMD-API/c_api/cube_datamove/cube_load_aux_config/asc_set_gm2l1_nz_para.md |
| `devkit-capi-sync-block-wait-3510` | asc_sync_block_wait（C API 核间同步等待） | api-reference | 3510 | 1 | docs/zh/api/SIMD-API/c_api/sync/inter_core_sync/asc_sync_block_wait.md |
| `devkit-capi-vec-perf-3510` | C API Reg矢量计算接口理论性能汇总 | perf-appendix | 3510 | 199 | docs/zh/api/appendix/c_api_reg_vector_compute_theoretical_perf_summary.md |
| `devkit-constraints-2002` | NPU架构版本2002 · 硬件约束以及解决方案建议 | hardware-constraints | 2002 | 2 | docs/zh/guide/programming_guide/advanced_programming/hardware_implementation/hardware_constraints/npu_arch_2002.md |
| `devkit-constraints-2201` | NPU架构版本2201 · 硬件约束以及解决方案建议 | hardware-constraints | 2201 | 41 | docs/zh/guide/programming_guide/advanced_programming/hardware_implementation/hardware_constraints/npu_arch_2201.md |
| `devkit-constraints-3510` | NPU架构版本3510 · 硬件约束以及解决方案建议 | hardware-constraints | 3510 | 58 | docs/zh/guide/programming_guide/advanced_programming/hardware_implementation/hardware_constraints/npu_arch_3510.md |
| `devkit-dtype-summary-3510` | Ascend C数据类型汇总（MX矩阵与L0A_MX/L0B_MX规格） | arch-spec | 3510 | 2 | docs/zh/guide/technical_appendix/floating_point_computation/ascendc_data_type_summary.md |
| `devkit-facts-json` | Ascend NPU 架构事实表（npu-arch-facts.json） | facts-json | 跨架构 | 5 | .agent/skills/asc-npu-arch/references/npu-arch-facts.json |
| `devkit-migration-2201-3510` | 2201到3510架构变更 | migration-guide | 3510 | 56 | docs/zh/guide/cross_gen_migration_guide/3510_arch_migration/2201_to_3510_arch_changes.md |
| `devkit-reg-issue-3510` | Reg矢量计算接口指令单双发汇总 | perf-appendix | 3510 | 5 | docs/zh/api/appendix/reg_vector_compute_interface_instruction_single_dual_issue_summary.md |
| `devkit-reg-vec-perf-3510` | Reg矢量计算接口理论性能汇总 | perf-appendix | 3510 | 369 | docs/zh/api/appendix/reg_vector_compute_interface_theoretical_perf_summary.md |
| `devkit-reg-vector-3510` | Reg矢量计算编程（语言扩展C API） | api-reference | 3510 | 1 | docs/zh/guide/programming_guide/programming_model/ai_core_simd_programming/c_pointer_programming/reg_vector_computation.md |
| `devkit-simd-keywords-3510` | SIMD BuiltIn关键字（地址空间限定符） | api-reference | 3510 | 1 | docs/zh/guide/programming_guide/language_extension/simd_builtin_keywords.md |
| `devkit-simt-keywords-3510` | SIMT内置关键字 | api-reference | 3510 | 1 | docs/zh/guide/programming_guide/language_extension/simt_builtin_keywords.md |
| `devkit-simt-perf-3510` | SIMT指令理论性能汇总 | perf-appendix | 3510 | 299 | docs/zh/api/appendix/SIMT_instruction_theoretical_perf_summary.md |
| `devkit-ssbuffer-3510` | 使用SSBuffer实现核间通信 | arch-spec | 3510 | 5 | docs/zh/guide/programming_guide/advanced_programming/inter_core_communication/ssbuffer_inter_core_memory_feature.md |
| `devkit-ub-bank-conflict-3510` | 避免bank冲突（NPU架构版本3510） | hardware-constraints | 3510 | 5 | docs/zh/guide/operator_practice/simd_operator_optimization/memory_access/avoid_ub_bank_conflict/avoid_bank_conflict_npu_arch_3510.md |

### cannbot-knowledge（社区知识卡）

| 来源编码 | 标题 | 类型 | 架构 | 事实数 | 路径 |
| --- | --- | --- | --- | --- | --- |
| `card-910b` | Ascend 910B2/910B3 硬件规格 | knowledge-card | 2201 | 7 | knowledge/common/platforms/concepts/ascend_910b.md |
| `card-910b-target` | Ascend910B 目标平台（A2） | knowledge-card | 2201 | 5 | knowledge/common/platforms/concepts/target_ascend910b.md |
| `card-910c-target` | Ascend910C 目标平台（A3） | knowledge-card | 2201 | 1 | knowledge/common/platforms/concepts/target_ascend910c.md |
| `card-9362-die-memory` | Atlas A3 推理 runbook：减 batch_size 缓解 warmup prefill OOM | knowledge-card | 2201 | 1 | knowledge/model/inference/runbooks/runtime/batch_size_deepseek_v32_exp_warmup.md |
| `card-950-mixed-die` | Ascend 950PR 混 die 主机上的 MatMul 性能诊断 | knowledge-card | 3510 | 4 | knowledge/model/inference/runbooks/performance/normal_samples_x163840_x67584_shared_x12288.md |
| `card-950-per-core-memory` | Ascend950 每核存储容量与 UB 分配边界 | knowledge-card | 3510 | 7 | knowledge/common/platforms/concepts/ascend950_per_core_memory.md |
| `card-950dt-vs-pr` | Ascend950DT 与 950PR 差异 | knowledge-card | 3510 | 3 | knowledge/common/platforms/concepts/ascend950dt_vs_pr_overrides.md |
| `card-950pr-target` | Ascend950PR 目标平台规格 | knowledge-card | 3510 | 4 | knowledge/common/platforms/concepts/target_ascend950pr.md |
| `card-a3-die-memory` | vLLM Ascend dots3 模型内存 | knowledge-card | 2201 | 4 | knowledge/model/inference/guides/models/vllm_ascend_dots3_modal_memory.md |

### 单核核内微基准实测（RegBase）

| 来源编码 | 标题 | 类型 | 架构 | 事实数 | 路径 |
| --- | --- | --- | --- | --- | --- |
| `microbench-regbase-3510` | 3510 单核 RegBase 指令稳态发射微基准实测（GetSystemCycle） | microbench | 3510 | 4 | regbase-microbench (block_dim=1, 320000 ops) |

### mind-cluster（昇腾集群调度开源项目的文档）

| 来源编码 | 标题 | 类型 | 架构 | 事实数 | 路径 |
| --- | --- | --- | --- | --- | --- |
| `mindcluster-vnpu-templates` | 虚拟化模板（mind-cluster） | opensource-doc | 跨架构 | 1 | docs/zh/scheduling/04_usage/02_virtual_instance/00_virtual_instance_with_hdk/03_virtualization_templates.md |

### 平台配置汇总（platform_config）

| 来源编码 | 标题 | 类型 | 架构 | 事实数 | 路径 |
| --- | --- | --- | --- | --- | --- |
| `cann922-platform-config-950` | CANN 9.2.2（V100R001C12SPC003B201）Ascend950 平台配置与实机接口读数 | platform-config | 3510 | 95 | aarch64-linux/data/platform_config/Ascend950*.ini |
| `platform-config-ini` | NPU 硬件参数汇总（platform_config） | platform-config | 跨架构 | 46 | platform_config/*.ini |

### 厂商规格（白皮书）

| 来源编码 | 标题 | 类型 | 架构 | 事实数 | 路径 |
| --- | --- | --- | --- | --- | --- |
| `whitepaper-ascend950` | 昇腾950 NPU架构白皮书 | whitepaper | 3510 | 139 | 昇腾950 NPU架构白皮书.pdf |

## 来源等级与采信程度

来源等级（`tier`）描述文档本身，采信程度（`evidence`）描述模型对某一条事实的信任，两者不是一回事。官方文档里口径不全的数字，采信程度同样记为 `partial`。

| 来源等级 | 含义 |
| --- | --- |
| official-doc | 官方文档 |
| vendor-spec | 厂商规格（白皮书） |
| knowledge-card | 社区知识卡 |
| community-derived | 社区按芯片配置整理 |

## 怎样复核

```bash
python3 query.py sources                                           # 只列清单
python3 query.py sources --verify-root asc-devkit=/path/to/asc-devkit
python3 query.py sources --verify-root whitepaper=/path/to/dir-with-the-pdf
python3 query.py sources --verify-root AscendNPU-IR=/path/to/AscendNPU-IR --verify-root mind-cluster=/path/to/mind-cluster
```

复核会先比对文件哈希，再逐条到登记的行里找原文摘录。白皮书是 PDF，需要 `pdftotext`，或者用环境变量 `ASC_PDFTOTEXT` 指定它的路径。
