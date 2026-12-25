---
title: 只有 bf16 失败：先按 dtype 分层统计，再用三签名判量化极限
summary: 黑盒跑批或全量 ST 出现零散 precision FAIL 时，先按输入 dtype 分层统计通过率：fp16/fp32 全过而 bf16 一批失败即锁定 bf16 特有精度问题，再按 shape 与输入范围聚簇证伪溢出类假设。bf16 算子 MERE 达标、不匹配率约 0、仅 MARE 略超阈且差异集中在极小 golden 处时，三签名齐备按量化极限上报，不放宽容差也不删用例。
use_when:
  - 黑盒跑批 total=520 pass=494 fail=26 这类零散 FAIL，失败散在多个用例名之间
  - 逐条提取失败明细后全是 bfloat16 输入，float16 与 float32 的用例一条不挂
  - bf16 算子 MERE 低于阈值两三个数量级、不匹配率约 0，仅 MARE 略超阈（如 1.24e-01 对 7.81e-02）
  - Mock 自洽比对里近零行 MARE 在 0.03 到 0.23 之间，怀疑 golden 或判定写错
platforms: [950]
exec_model: []
scope: [host, kernel]
tags: [domain/precision, domain/verification, symptom/precision-mismatch, symptom/test-false-pass, mechanism/cast-chain, mechanism/accumulator-precision, technique/dtype-stratify, technique/probe]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/blackbox_dtype_stratified_precision_triage.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/bf16_quantization_limit_three_signature_safety_fallback.md
---

# 只有 bf16 失败：先按 dtype 分层统计，再用三签名判量化极限

## 适用条件

- 多 dtype 黑盒跑批或全量 ST 的精度失败分流，以及 bf16 输出算子 MARE 略超阈的归类。单一 dtype 用例集无分层可言。
- 分层方法与三签名都在 Ascend 950PR 实测（CANN 9.1.0 的 softmax 算子跑批、9.2.0 的 MLA 前处理算子验收）。分层统计与 dtype 无关，跨平台按推断迁移；bf16 失败结论本身是该算子该实现的实测值，不跨算子外推。
- 不覆盖 fp16/fp32 自身的失败模式、NaN 或大 mismatch、MERE 也超阈的形态（这些继续按缺陷排查）；黑盒工具的 kernel 模式字段口径不同，不适用。

## 要点

**第一步：按输入 dtype 分层统计通过率。** 失败零散分布在多个用例名之间（整段整块失败先怀疑执行器或竞态）时，把结果 CSV 与用例 CSV 对齐，按输入 dtype 统计：

```python
import csv, ast
results = {r['testcase_name']: r for r in csv.DictReader(open('<pkg>/tests/blackbox/ttk/result.csv'))}
stats = {}
for name, case in all_cases.items():          # 用例 CSV 逐层读入，异常用例先剔除
    if 'exception' in name: continue
    dt = ast.literal_eval(case['tensor_dtypes'])[0]   # 首个才是输入 dtype
    p, t = stats.setdefault(dt, [0, 0])
    ok = results[name]['precision_status'].strip().upper() == 'PASS'
    stats[dt] = [p + ok, t + 1]
```

实测一轮：`bfloat16: 130/153 pass (85.0%) / float16: 192/192 / float32: 172/172`。fp16/fp32 全过即排除 golden 与跑批工具的系统性问题（同一 golden 服务全部 dtype），失败集中在单一 dtype 上指向 kernel 侧该 dtype 路径的精度特性。两个易错点：`tensor_dtypes` 形如 `('bfloat16','bfloat16',)`（输入加输出），取第一个元素才是输入 dtype；预期失败的异常用例（如 PARAM_COUNT_MISMATCH）必须与真实 precision FAIL 分开计数，否则通过率被污染。

**第二步：按 shape 与 input_data_range 聚簇。** 上述 23 条 bf16 失败聚成两簇：大范围 (-100,100) 18 条、小范围 (-0.01,0.01) 5 条。小动态范围也失败可以证伪溢出类假设：softmax 稳定实现先减行最大值，正负 0.01 的输入 exp 无溢出可能，于是指向更底层的数值口径差异（kernel 内 fp32 累加后回写 bf16，对 golden 在原生 bf16 下逐级舍入）。只看 shape 不看输入范围会把两簇混为一谈。

**第三步：判是不是 bf16 量化极限，三签名须同时满足。** 中间通路已全 fp32 的 bf16 输出算子，8 条用例仅 query 的 MARE 略超阈（1.24e-01 对阈值 7.81e-02）时核对：

| 签名 | 实测值 |
| --- | --- |
| MERE 低于阈值 2 到 3 个数量级 | 同批通过用例 MERE 0 到 1.35e-05，最大裕度 578 倍 |
| 不匹配率约 0 | 33/1048576 |
| 最大差异集中在极小 golden 处 | golden 约 3.07e-04，diff 约 40 ulp（bf16 尾数 8 位，ulp 约 9.5e-07）|

三签名齐备后按量化极限上报"功能正确性已验证，MARE 阈值需评估"：不放宽容差、不删用例、不在 kernel 里无方向追精度（常规手段已穷尽：内积法、跨流水线同步、标量 1/sqrt、fp32 中间 workspace）。任一签名不满足就继续按缺陷排查。

**Mock 自洽比对另有一套读数。** actual 取 golden 经低精度写入读回的 round-trip 时，近零行 MARE 0.03 到 0.23 属理想舍入的指标伪影；Mock 判定以 MERE 小于阈值且无 NaN 为准，MARE 仅参考打印，golden 数值正确性由手算用例独立锚定。反例：MARE 恒约 0.5 且纯 gather 用例也失败，是系统性倍差，去查位级转换实现，与"离散 0.03 到 0.23 且集中在近零行"的伪影同貌不同因。真实 NPU 对 golden 的比对保持严格双指标，不套用分流。

## 验证与边界

- 40 ulp 的机制解释（fp32 累加顺序差异在量化前的残余加末端一次 bf16 舍入）未严格验证，单元素差分归属未定。
- 三签名的统计稳健性未验证：MERE 恰在阈值边缘、mismatch 极少量但随机分布的极限情形没有实证。
- 黑盒跑批用默认比较口径，23 条 bf16 FAIL 在宽松口径（np.isclose 类）下是否仍失败未对照；口径差异与真实精度差异要区分时先换口径复跑。
- 85% 的 bf16 通过率是该算子该实现单次运行的实测值；fp16/fp32 的失败模式未在该轮出现，本卡判别只覆盖"其他 dtype 全过、单一 dtype 一批失败"的形态。
- Mock 分流只适用于 actual 与 golden 无实现级差异的自洽比对；真实比对出现近零 MARE 超阈时先做判别信号分析再归类。

## 来源与关联

- 来源：blackbox_dtype_stratified_precision_triage.md（`ops/ascendc/runbooks/precision/`），支持 dtype 分层统计与 shape/range 聚簇证伪；bf16_quantization_limit_three_signature_safety_fallback.md（同目录），支持三签名归类、Mock 分流与处置边界。
- MARE 超阈的度量口径与近零分母病态见 [自建 MERE/MARE 比较器的口径：阈值按输出 dtype 取，近零改绝对误差](comparator-relative-error-caliber.md)。
- golden 自身精度模型与 kernel 不一致导致的假失败见 [golden 要复刻被测侧的数值语义：输入同源、输出量化、中间舍回与索引策略](golden-must-replicate-kernel-semantics.md)。
- Mock 模式的证据边界与比较器漏检盲区见 [Mock 模式与 CPU 仿真的证据边界：全绿证明什么，比较器漏检什么](mock-registry-comparison-gaps.md)。
