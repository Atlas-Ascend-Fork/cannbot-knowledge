# SIMT 写穿 → AIV MTE 大块写重写

写出段由 SIMT 逐元素 `asc_stwt` 写 GM 主导（VEC issue-bound、写带宽撞 SIMT 写通路上限）时，
改用 AIV MTE 大块写（片上转置 + chunk 级三级软件流水 + `DataCopyPad`）的优化经验，
含机制、实测证据与不适用边界。

## 知识卡

- [SIMT 逐元素写穿（asc_stwt）写出段 → AIV MTE 大块写重写](simt_asc_stwt_to_aiv_mte_scatter_write.md)：写带宽约 1.7–2×、写出段 solo 约 −25%、端到端约 −17%；含触发判据、v1/v2 实施步骤、UB 预算与 dstStride 单位等失效边界。
