# MlaEpilogue 尾部融合

MlaEpilogue（MLA decode 尾部融合：partial interleave RoPE + 8 批 GEMM + B 转置 GEMM，arch22 单次 MIX launch）在 Atlas A3 上的调优经验，共 2 张知识卡。

- [两段 GEMM 之间中间结果 NZ 直连](intermediate_nz_direct_between_two_gemms.md)：第一段 GEMM 的 C 以 NZ 写 workspace、第二段按 A 直读，T=96/1024/4096 的 cold-L2 配对差为 −5.98/−18.64/−311.10 us。
- [权重 ND→NZ 每调用内核内转换的门控与 AIC/AIV 重叠](weight_nd_to_nz_per_call_gating.md)：转换成本与 T 无关、B 的重用随 T 增长，按 token 数门控（481 / 16385）并让 AIC 自转换与 AIV 重叠。
