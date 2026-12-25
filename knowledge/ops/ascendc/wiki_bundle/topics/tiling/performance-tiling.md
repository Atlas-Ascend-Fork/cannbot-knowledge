# 算子 Tiling 建模输出清单

## Step 1 — Tiling 理论建模

**输入**：精确 SoC / DAV 分组、目标资源与来源、算子类型、Shape、dtype、计算流程

**过程**：根据算子 pattern 路由到对应的 Tiling 理论模型目录（详见 `tiling/`，入口为 `tiling/index.md`），输出理想 tiling data。

**MatMul 默认分析**：按 [MatMul 入口](tiling/matmul/index.md) 读取通用理论与目标架构参考，结合源码、Shape、dtype 和已有资料，给出几个可能的优化方向及简要依据即可。下列输出清单用于组织分析，不要求默认分析补齐完整 tiling data 或候选集；缺少实测证据时说明假设。只有用户明确要求执行实测，或接受已说明范围与预计耗时的实测方案后，才进入实测求解器，不因本步骤或后续流水分析需要验证而自动启动。

**输出**：
- [ ] 卡间切分方案（切分维度、通信内算子涉及）
- [ ] 多核切分方案（切分维度、单核任务量、核数）
- [ ] 单核切分方案：
  - Cube/融合类：L1 split（baseM/baseN/baseK、L1 ping-pong）+ L0 split（mL0/nL0/kL0）
  - Vec 类：UB split（block_size、repeat）
- [ ] Buffer 规划（各 buffer 用途与大小，区分 L1/L0/UB 层级）
- [ ] 融合算子内部计算单元清单；每个内嵌 MM 单独记录 `M/N/K`、dtype、layout 和 `mm_route`
- [ ] 内嵌 MM 的 L1/L0/输出流水：L1 → L0A/L0B → `asc_mmad` → L0C 写回 C API、双缓冲和事件配对
- [ ] 分支场景覆盖（dtype、shape 大小、对齐）
