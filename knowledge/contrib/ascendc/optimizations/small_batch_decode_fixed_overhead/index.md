# 小批量 decode 固定开销削减

小批量 decode 形态下 Cube 与 Vector 混合 kernel 的固定开销削减经验：缩减 launch 规模、每核单轮 K 驻留 L1，并用 tilingKey 分流和回退。

## 知识卡

- [小批量 decode 的 Cube+Vector 混合 kernel：固定开销主导时缩减 launch 规模、每核单轮 K 驻留 L1（mhc_pre_sinkhorn 两个 decode 样例实测时延 -33.5%、-36.6%）](mhc_pre_sinkhorn_tiny_route.md)：mhc_pre_sinkhorn 在 Ascend 910B3 的 decode 形态上，把 launch 从 20 AIC+40 AIV 缩到 8 AIC+16 AIV 并让每核单轮 K 驻留 L1，两个 decode 样例的 kernel 时延分别降低 33.5% 和 36.6%。
