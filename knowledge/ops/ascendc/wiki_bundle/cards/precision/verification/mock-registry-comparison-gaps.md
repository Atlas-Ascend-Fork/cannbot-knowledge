---
title: Mock 模式与 CPU 仿真的证据边界：全绿证明什么，比较器漏检什么
summary: Mock 模式与 kernel CPU 仿真的通过各自只能证明 golden、框架与数值逻辑，证明不了 NPU 行为；Mock 全绿的正确性证据是组件自测、手算锚定加位级交叉验证。自建比较器有四种漏检形态：NaN 被 std::max 保留、FP64 降精度、判据与变量名不符、bf16 编码是 round-to-odd。执行有效性须独立报告，全部跳过也会退出 0。
use_when:
  - Mock 模式 L0/L1 全绿且 MERE=0.00e+00，要确认这能证明什么
  - 比对结果一直 PASS，怀疑比较器对 NaN 或异常值漏检
  - kernel CPU 仿真 UT 通过，准备据此判断 NPU 上的时序或性能
  - 自建 golden 自测莫名 FAIL，diff 只有 1e-4 量级
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/verification, symptom/test-false-pass, mechanism/nan-propagation, mechanism/rounding-mode, technique/ab-compare, technique/guard-check, api/USE_MOCK_ACLNN, api/ICPU_RUN_KF, tool/cmake, tool/acl]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/st_mock_mode_cpu_golden_harness.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/testing/registry_st_comparison_failures_and_coverage.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/testing/kernel_cpu_simulation_and_aicpu_test_boundaries.md
---

# Mock 模式与 CPU 仿真的证据边界：全绿证明什么，比较器漏检什么

## 适用条件

- 用 Mock 模式（CMake 的 `option(USE_MOCK)` 双模式构建，`USE_MOCK_ACLNN` 宏隔离 aclnn 调用，CPU golden 替代 kernel 输出）做无 NPU 前置验证的 ST 工程、kernel CPU 仿真 UT（tikicpulib 的 `ICPU_RUN_KF`）与 AICPU UT 的证据边界判断，以及自建 MERE/MARE 比较器的漏检排查。
- Mock 模式实测于 x86_64 主机（gcc 13.3，无 `__fp16`），目标平台 Ascend 950PR、CANN 9.1.0 起，多条算子链路从 Mock 到 Real 上板闭环；CPU 仿真与 AICPU UT 的结论提取自注册模板的静态审查，未宣称上板结果。
- 不覆盖 Real 模式的精度判定（见比较器口径卡）与 kernel 侧缺陷定位。

## 要点

**每种验证形态各自能证明什么。**

| 验证形态 | 能证明 | 不能证明 |
| --- | --- | --- |
| Mock 模式（CPU golden） | 测试框架闭环、golden 与属性约束（前提是 golden 过自测） | kernel 与 tiling 的任何行为：Mock 分支的 aclnn 调用被替换成 output=golden 拷贝 |
| Mock 的 MERE=0 全绿 | golden 与自身比较的恒零值，仅框架闭环证据 | golden 正确性；golden 移植有 bug 会在真机伪装成 kernel 精度缺陷 |
| kernel CPU 仿真 | 数值逻辑与 tiling 数据消费 | 目标 NPU 的流水时序、资源限制、性能与多核行为 |
| output=golden 直拷的冒烟 | 测试接线 | NPU 实现正确性 |

**Mock 全绿的正确性证据链是三道闸。** golden 移植要过组件级自测（每个数值组件用已知值小用例验证，覆盖退化路径）、手算期望值锚定加与官方 golden.py 的位级交叉验证、结构性属性校验（全排列、re-gather 回读一致、列和）。手算与交叉校验只用其一会漏一类错误：手算抓算法语义，交叉校验抓移植笔误。两处实战教训：零输入用例对"输出未写"类 bug 零检出（期望本来就是 0），必须配手算用例，实测抓出逐层循环后 yInternal 未回写致 y 全 0 而 hn 对的装配 bug，双输出一好一坏时先查两个输出的装配路径差异而不是怀疑共享计算；交叉验证两侧要统一"量化后比较"（期望值先过 bf16 量化域，uint16 位型终审），十进制文本往返会引入末位误差，且 C++ 与 torch 的随机数生成器不可复现同一序列，固定量化值文本是最小可靠通道。

**自测容差与用例阈值是两回事。** golden 自测的期望值是高精度手算值而 golden 按 fp16 存储时，自测容差必须覆盖存储量化（fp16 [0.5,1) 区间 ulp/2 约 2.44e-4，实测取 2e-3），否则必误报，实测 diff=1.02e-04 假 FAIL 并终止；判别法：实际值乘 2048 贴近整数即最近可表示值，是量化误差不是逻辑错误。该容差与用例的 MERE/MARE 阈值（fp16 2^-10）不能共用。

**比较器的四种漏检形态。**

| 形态 | 机制 | 判别与处置 |
| --- | --- | --- |
| NaN 漏检 | 累加器只更新 max/maxRel 时 `std::max(0, NaN)` 保留 0，最终阈值判断误报 PASS；或通过条件遇 NaN 为 false，但错误定位的逐元素打印不输出该元素 | 显式检查预期与新增非有限值，是比较器正确性的一部分 |
| FP64 参考降精度 | C++ 用 double 计算、eps=1e-7，Python 先 flatten().float() 再用 finfo.tiny，并非同一指标；FP64 转 FP32 可能丢掉差异或令极小 eps 下溢为 0 | 两语言口径分开核对，NaN/Inf 按显式合同分类 |
| 判据与变量名不符 | 声明 RTOL 与 ATOL 双门限，实际只检查 maxRel<ATOL | 判据以代码为准，不以变量名为准 |
| bf16 编码语义漂移 | FloatToBf16 截高 16 位后低位有残余时 OR 1，是 round-to-odd 式编码，非最近偶数舍入；golden 最终也用此函数，输入输出数值合同一起变 | 确认舍入模式，需要 RNE 时改位级实现 |

**执行有效性要独立报告。** Python 测试全部用例被跳过时总失败数为 0 仍退出 0；C++ golden 自测结果只打印、不影响退出码，两者都会让"全绿"掩盖"根本没测"。交付口径必须独立报告有效执行数与跳过原因；失败后不能拿旧输出或未初始化缓冲作比较；资源创建半途失败要回收已取得的对象，不能以最后输出存在替代所有阶段成功。

**CPU 仿真 UT 的构造陷阱。** 手工 TilingData 须初始化所有消费字段，并使 tilingKey、blockNum、workspace 与分区一致；走 ExecuteTiling 路线时检查调用成功、workspaceSizes 非空、tilingDataSize 与目标缓冲容量，不能无条件索引 workspaceSizes[0]。GmAlloc 容量按真实 dtype、storage 与 padding 需求计算，输入要初始化、输出要逐元素或按合同比较，最后释放全部资源；只分配、运行、释放而没有输出比较，不能称已测试正确性，32 字节对齐也不修复错误索引、容量不足或未初始化访问。被测实例随 SoC 目标、AIV_MODE 与 `-DDTYPE_X` 等编译特化变化，结论不能跨实例推广；链接缺 `-lpem_davinci` 应查依赖与路径，缺库不是删测试的理由。AICPU UT 的 NodeDef 输入输出、形状、类型、数据指针与属性必须符合真实签名，宏只写一个输入输出却传两个元素的数组时不能原样当有效用例。

## 验证与边界

- Mock 证据链实测于 x86_64 主机：四个算子工程的自测双保险（手算期望漏算 padding tap 被抓出、比对函数扰动验证、量化容差假 FAIL），Mock L0 全过后零改动切 Real 上板 20/20、最高 MARE 1.80e-07 闭环。
- Mock 可跑规模上限与算法复杂度相关：逐元素与旋转路径 12.8M 元素可跑通，单缓冲约 2GB 的 gather 类超时；判据用"宿主逐元素成本乘元素总量，加单缓冲字节数"估算，不是元素数单指标。
- 比较器漏检形态与覆盖缺口提取自注册模板静态审查，未在模板上板复现；来源本身标注为其配置口径，阈值是来源配置，不是所有算子的统一验收标准。
- CPU 仿真与 AICPU UT 结论为机制提取，未执行仿真或设备测试；op_kernel 与 op_kernel_aicpu 目录在不同后端可共存，不能从单一模板推广为互斥。
- 交叉校验用例绑定 golden.py 的具体版本输出，golden.py 更新后需重新生成嵌入数据。

## 来源与关联

- 来源：st_mock_mode_cpu_golden_harness.md（`ops/ascendc/runbooks/validations/`），支持 Mock 证据链、自测双保险与容差分离；registry_st_comparison_failures_and_coverage.md（`ops/ascendc/guides/testing/`），支持比较器漏检形态与执行有效性；kernel_cpu_simulation_and_aicpu_test_boundaries.md（`ops/ascendc/guides/testing/`），支持 CPU 仿真与 AICPU UT 的证据边界。
- Mock 通过替代不了 Real 的实例（空张量用例只在 Real 暴露）见 [空张量用例的 0 字节守卫](st-empty-tensor-guards.md)。
- 比较器的阈值与口径设计见 [自建 MERE/MARE 比较器的口径](comparator-relative-error-caliber.md)。
- 全绿与用例有效性（哨兵、dummy 输入、代算入参）见 [红基线必须失败](red-baseline-must-fail.md)。
