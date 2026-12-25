---
title: golden 要复刻被测侧的数值语义：输入同源、输出量化、中间舍回与索引策略
summary: golden 比对失败而 kernel 对同源输入自洽时，先核对 golden 的数值模型是否复刻了被测侧语义：输入用与设备同源的 dtype 转换后数据，输出量化到输出 dtype，中间态取值点与逐 op 舍回链对齐参考，host 标量系数用 double 算单次转，严格逐元素门下归约与乘法顺序是硬契约，越界索引的 skip 与 clamp 两侧一致。
use_when:
  - 失配集中在 golden 近零或 denormal 边界，actual=0 是正确舍入，kernel 换 fp32 输出同数据全过
  - BF16 小归约规模的单个输出超 rtol，同用例其他输出全过，大 numCol 用例全过
  - fp16/bf16 用例整片超阈而 fp32 全过，dump 双方输入发现差一次 dtype 量化
  - 大索引用例 golden 与 kernel 差约 1e17，kernel 跳过越界索引而参考 clamp 到合法位置
platforms: [950, a2, 310p]
exec_model: []
scope: [host]
tags: [domain/precision, domain/verification, symptom/precision-mismatch, symptom/test-false-pass, mechanism/cast-chain, mechanism/rounding-mode, mechanism/accumulator-precision, technique/probe, technique/bit-exact-compare, api/SimulateDtype, api/DecodeData]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/golden_bf16_rstd_post_bf16.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/golden_quantize_to_output_dtype.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/golden_input_dtype_aligns_npu_input.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/st_golden_multi_dtype_bits_rne.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:contrib/ascendc/optimizations/evolution_strategies/cards/p166_bit_exact_reference_order_contract.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/ol_408_the_cpu_truth_reference_must_replicate_the_kerne.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/ol_550_host_derived_scalar_coefficients_compute_in_doub.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/ol_102_fp16_bf16_per_op_rounding_chain.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/optimizations/p_p50_bf16_intermediate_state_precision_matching_must.md
---

# golden 要复刻被测侧的数值语义：输入同源、输出量化、中间舍回与索引策略

## 适用条件

- golden 是 CPU 参考实现（PyTorch/numpy 或 C++ 手写），被测算子输出 fp16/bf16/int32。卡回答一个问题：比对失败且 kernel 对同源输入自洽时，golden 侧哪些语义没有对齐，以及反向情形（严格逐元素门下 kernel 复现参考 DAG）的边界。
- 输入同源与输出量化在 Ascend 950 上实测（CANN 9.1.0、9.2.0）；BF16 rstd 取值点在 Ascend 910B3（a2）实测（CANN 9.1.0 验收、9.2.0 编译）；逐 op 舍回链、host 标量与越界索引在 310P 上实测（CANN 9.0.0）。语义规则与平台无关，跨平台按机制推断。
- 不覆盖 golden 自身累加精度不足与多步累积误差预算，见[假精度失败先定责 golden](golden-error-budget.md)；比较器阈值与近零分母口径见[比较器阈值与相对误差口径](comparator-relative-error-caliber.md)。

## 要点

**先确认哪一侧是契约。** golden 的职责是复刻被测比对目标的数值语义，数值更准不等于正确：fp16/bf16 复合计算里"全程 fp32 累加、末尾一次 cast"比逐 op 舍回更精确，但与 CPU 逐 op 舍入的位模式不同，逐位或逐元素 MARE 门下判 FAIL。判定顺序：先用同源输入复算确认 kernel 对它实际收到的输入自洽，自洽则修 golden；只有当验收是严格逐元素 MARE 且参考本身是 fp32 多段流水线时才反过来，由 kernel 逐条复现参考的算子顺序与精度。

**输入侧：golden 输入与设备输入同源。** 脚手架常见"生成 fp32 随机数，转 fp16 喂设备，golden 用原始 fp32 计算"，两侧输入差一次舍入。最强口径是直接解码发往设备的字节流：

```cpp
auto quantizedInput = DecodeData(inputBytes.data(), inputElemCount, aclDtype);
ComputeGolden(quantizedInput.data(), ...);
```

指纹：fp16/bf16 用例整片超阈而 fp32 全过；失配呈正常幅值 rel_err 约 1e-3（等于 fp16 输入 ulp 步长），或近零元素被相对误差分母放大。softmax 类归一化把输入量化差放大约 5 倍（输入差 1.83e-3 推到输出相对扰动 1.9e-3），可把中间值推过 fp16 舍入中点，任何正确 kernel 都无法同时匹配两个口径。对齐输入不掩盖真缺陷：一套 softmax 黑盒用例对齐后残余的 8 个失败是 pad 行未初始化的真实缺陷，同轮修复后 46/46。

**输出侧：golden 结果量化到输出 dtype。** kernel 是"升精度计算、末尾一次舍回"模型时，golden 保持 fp32 精度去比低精度输出，denormal 边界误报：golden=3.471549e-10、actual=0 的相对误差约 3.47e-3，超过 fp16 阈值 9.77e-4，而 3.47e-10 远小于 fp16 最小次正规 5.96e-8，正确舍入结果就是 0。处理：golden 逐元素过 `SimulateDtype(golden[i], dtype)` 再比对，阈值不动；fp32 输出跳过。前提是输出量化属于算子契约，kernel 本应 fp32 计算却落在低精度中间态时，量化 golden 会掩盖真退化，采用前先确认 kernel 计算模型。手写位级转换用 RNE 偏置 `0x7FFF + (bit16 & 1)` 实现凑偶，fp32 的 Inf/NaN（指数位 0xFF）先截断高 16 位，走 RNE 加偏置会把 Inf 舍成 NaN。

**中间舍回：对齐参考的取值点与舍入链。**

- 取值点分歧。BF16 归一化算子的 rstd 超差：kernel 归约用 pre-BF16 的 `x1.float()+x2.float()`，golden 却取 `(x1.float()+x2.float()).to(bf16).float()` 的 post-BF16 round-trip 值，2^-8 量化噪声注入归约输入；numCol 大（1024 以上）时正负误差在均值里抵消，numCol 小（16、64）时不抵消，rstd 偏约 1.7e-3 超 FP32 rtol 9.77e-4（实测 [2,16] max_error=1.703024e-03、[64,64] 1.691937e-03，同用例其他输出全过）。判别是读 golden 的 BF16 分支确认归约输入来源，修 golden 取 pre-BF16 和。FP16 路径两侧同源（都用 post-FP16 值）不受影响。
- 参考的 `.to(dtype)` 调用顺序决定中间态。参考写 `(a * b).to(fp32)` 是 bf16 中间态乘法，kernel 须先 `Mul(bf16)` 再 `Cast` 升 fp32；写成先升 fp32 再乘，单元素差异极小但被归约求和放大，反向算子 grad_gate 14/50 用例失败（最高 100% mismatch），镜像 bf16 中间态后 50/50 通过。前向同样适用：参考链 bf16 乘加逐 op 落 bf16，乘积留在 fp32 直接累加会差 1 到 2 个 bf16 ULP（58 例中 17 失败，逐乘积回 bf16 后 58/58）。参考在两个计算阶段之间插 `.to(native)` 时原样复刻该 cast，曾有一次把 bf16 中间升成 fp32 继续算，反而让一个用例从 PASS 变 FAIL。
- fp16 CPU 语义的逐 op 舍回。每个 mul、每个 add 各舍一次，4 乘 3 加共 7 个舍入点；"fp32 全程、末尾一次 cast"只有 1 个舍入点，位模式必然不同。golden 逐 op 落 bf16 时缺一个落点就把 matched 压到 0.7834，逐边界补舍回并保持 fp32 累加后 matched 依次升到 0.8672、0.9997（MERE=2.855e-05）；fp16 输出再转 bf16 是双舍入，Linear/bmm/softmax 要保持 fp32 累加与输出、只在边界落 bf16。
- host 推导的标量系数。torch 的 wrapped-scalar 语义把标量按 float64 计算后单次转 fp32，fp32 链式推导差 1 ULP：`float32(1.0-0.9) != float32(1.0)-float32(0.9)`。AdamW 偏置校正、动量衰减、1-momentum 这类 host 公式用 double 算、单次 cast 到 fp32，是 m/v 输出位级一致的关键。

**顺序：严格逐元素门下是硬契约。** 逐元素 MARE 门在近零元素上分母极小，1 到 2 ulp 的差异被放大成任意大，"数值更优"的改写直接失败。attention backward 的实测边界：fp32 路径 chunked-K 重写 MARE 最差 4.5e-2 对 gate 1.2e-3；P、G 面板量化到 fp16 全 21 例 FAIL、bf16 全 19 例 FAIL（MARE 2 到 14）；scale 折进归约前的面板会在近零输出留 MARE 尾巴，必须归约后乘；dterm 归约交给 torch 自身，D=128 时 kernel 内自建归约树无法复现 torch 的求和序。fp16/bf16 路径 40 例全过，fp32 的 10 例被锁在全 K 单段，这是契约的性能上限。全局 MERE 门下这些约束可以解除。

**越界索引：两侧策略一致。** scatter/index 类 kernel 跳过越界索引时，参考必须同样 mask，clamp 到 [0, N-1] 会把 kernel 从不写的索引映射到合法位置，int32/int64 边界数据的大索引（约 1e17）上表现为假精度错。skip 与 clamp 都是合法策略，前提是两侧一致，具体策略从 kernel 源码读；参考改 validity mask 后大索引用例 9/9 通过。

## 验证与边界

- 输入同源：两套算子修复后 13/13 逐位一致（950，CANN 9.1.0）；softmax oracle 对齐后 29/46 升到 38/46，残余 8 个为真实缺陷。输出量化：mismatches 459 降到 152，残余是独立的转换舍入差异（950，CANN 9.1.0）。rstd 取值点：结论来自 golden 代码与 kernel 数据流比对（a2，Ascend 910B3，CANN 9.1.0），修复后的数值闭环未完整复验。逐 op 舍回：matched 0.7834 到 0.9997 的三步实测（310P，CANN 9.0.0）。越界索引：scatter_elements 9/9（310P，CANN 9.0.0）。
- 输入对齐与 golden 量化只消除 golden 侧口径差；kernel 与同源输入不自洽时对齐后仍失败，这正是该方法不掩盖回归的原因。
- 逐 op 舍回的 fp16 载体写法依赖 bf16 值落在 fp16 表示范围内（上限 65504），超范围需换 fp32 载体；`torch.bmm(..., out=fp32)` 在 torch_npu 上报 ERR01002，只能操作数升 fp32。
- torch 高层 API（conv2d/softmax）的归约顺序随版本与后端可能变化，golden 保留高层 API 时升级 torch 可能改变比对结果。
- RNE 转换假设硬件 Cast 同为 round-to-nearest-even；kernel 换 CAST_TRUNC 等模式时 golden 的量化函数同步换。

## 来源与关联

- 来源：golden_input_dtype_aligns_npu_input.md、golden_quantize_to_output_dtype.md（`ops/ascendc/runbooks/validations/` 与 `ops/ascendc/runbooks/precision/`），支持输入同源与输出量化两节。golden_bf16_rstd_post_bf16.md（`ops/ascendc/runbooks/precision/`），支持 pre/post-BF16 取值点判别。st_golden_multi_dtype_bits_rne.md（`ops/ascendc/runbooks/validations/`），支持 RNE 位级转换与 Inf/NaN 保护。p166_bit_exact_reference_order_contract.md（`contrib/ascendc/optimizations/evolution_strategies/cards/`），支持顺序硬契约与面板量化、chunked-K 负结果。p_p50_bf16_intermediate_state_precision_matching_must.md（`ops/ascendc/optimizations/`），支持 bf16 中间态镜像与 `.to(native)` 边界。ol_102_fp16_bf16_per_op_rounding_chain.md（`ops/ascendc/runbooks/precision/`），支持逐 op 舍回链与 fp16 载体边界。ol_550_host_derived_scalar_coefficients_compute_in_doub.md（`ops/ascendc/runbooks/precision/`），支持 host 标量 double 算单次转。ol_408_the_cpu_truth_reference_must_replicate_the_kerne.md（`ops/ascendc/runbooks/precision/`），支持越界索引策略一致。
- golden 自身精度不足、归约顺序与误差预算的判别见[假精度失败先定责 golden](golden-error-budget.md)。
- 阈值按输出 dtype 取、近零改绝对误差等比较器口径见[比较器阈值与相对误差口径](comparator-relative-error-caliber.md)。
- 对齐后仍失败、需要定位 kernel 侧问题时走[上板精度失败的二分流程](../../debugging/diagnosis-methods/device-precision-failure-bisection.md)。
