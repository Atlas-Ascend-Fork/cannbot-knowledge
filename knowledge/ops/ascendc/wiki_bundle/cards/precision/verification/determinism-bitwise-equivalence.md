---
title: 确定性用原始字节度量并带扰动对照；逐位等价与容差等价是两种合同
summary: 确定性要在张量原始 uint8 字节上比较，torch.save 的 zip 摘要会假阳性，测量必须配 +1 ULP 扰动副本作阳性对照；交付回归用 3 次连跑三对 memcmp。逐位等价是迁移场景的验收合同，容差等价是另一份合同，两者不能互相替代；换档影响用单变量对照量化。
use_when:
  - 三次独立运行 torch.save 的文件 sha256 各不相同，但怀疑输出其实是稳定的
  - 交付前要证明同一输入连跑多次输出 bit-wise 一致
  - 迁移验收要求与旧实现逐字节一致，rtol/atol 明显不适用
  - 算子里用了原子浮点累加，不确定该不该跑 bit-wise 回归
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/verification, symptom/nondeterministic, symptom/test-false-pass, mechanism/type-punning, technique/bit-exact-compare, technique/ab-compare, api/torch.save, api/np.array_equal, api/aclrtMemcpy, tool/acl]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/determinism_must_be_measured_on_raw_tensor_bytes.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/aclnn_determinism_3run_bitwise.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/guides/precision/migration_bitwise_equivalence_and_observability.md
---

# 确定性用原始字节度量并带扰动对照；逐位等价与容差等价是两种合同

## 适用条件

- 交付前确定性回归（同一输入连跑多次输出是否一致）与迁移场景逐位等价验收的测量方法，以及判别一份"确定性通过"结论的可信度。测量方法与 kernel 无关。
- 实测于 Ascend 950 系列（950DT_9582 与 950PR），CANN 9.1.0；3 次 bit-wise 配方只用标准 aclrt API 与 memcmp，平台无关成分按推断迁移。
- 不覆盖非确定性的根因定位（多核归约顺序、原子累加等成因见关联卡片）；不承诺逐位的算子要用统计确定性口径，memcmp 全等判据不适用。

## 要点

**确定性在张量原始字节上度量，不用文件摘要。** `torch.save` 的 zip 容器内嵌非确定性元数据：三次独立全量运行的 `.pt` sha256 各不相同，而其中每个张量逐位相同。文件摘要口径在逐位相同的数据上报"三次不同"，是实测到的假阳性；改在原始 uint8 张量视图上比较，50/50 逐位相同。同理，比较函数名叫 bitwise 不代表真按位比较：`np.array_equal` 是数值相等语义，+0.0 与 -0.0 相等、int8 的 [1] 与 int64 的 [1] 相等、字节相同的 NaN 默认不相等，把它称作 bitwise 会误导。

**3 次 bit-wise 回归的最小配方。** 独立可执行，选代表场景各连跑 3 次，输出经 `aclrtMemcpy`(DEVICE_TO_HOST) 读回后做三对 memcmp：

| 设计点 | 理由 |
| --- | --- |
| 3 次而不是 2 次 | 三对（01/12/02）能区分偶发一次漂移与稳定两态；只有一对时单次异常无法归因到哪一跑 |
| memcmp 字节级而非 allclose | 确定性语义就是 bit-wise 复现，容差口径属精度判定，两者不混 |
| FAIL 打印首差异字节 | 输出偏移加三次的字节值，把"不确定"变成可定位证据 |
| 场景覆盖分支 × dtype × 多核 × 非对齐 × 特殊值 × 标量 × 空 | 非确定性最常见来源是多核切分边界与非对齐尾块，这两类必选 |

PASS 行形如 `3-run bit-wise identical (0/67108864B diff)`（16M 元素 fp32 实测）。另一种已验证形态是把 FNV-1a 位滚动哈希内联进 ST 驱动：每条用例回读输出后按原始位折叠（memcpy 取 uint32 再做整数运算，NaN/Inf 位型差异全部纳入），summary 打印 16-hex，验收方一条 grep 即可跨 run 比对，覆盖全部用例而非抽样；代价是失去首差异定位，需定位时转独立可执行。两种形态都要求折叠覆盖全部输出产生路径，漏掉任一路径一致性结论就失真；哈希一致是位级一致性证据，不是正确性证据，错误但稳定的输出哈希也一致。

**必须带扰动对照（阳性对照）。** 把一份故意 +1 ULP 的扰动副本喂给同一套比较，被检出才算比较器有效。缺扰动臂时"三次相同"与"比较器根本不会失败"不可区分，是实测到的假阴性；只报其中一臂的确定性结论不成立。

**逐位等价与容差等价是两种合同。** 逐位合同以既有实现的稳定输出为基线，要求有效输出字节、必要动态元数据与原地 after-state 全部一致，rtol/atol、平均误差、独立 golden 都不能替代字节比较；它是迁移场景的验收选择，不能提升为所有 Ascend C 算子必须逐位一致。按字节合同比较前先约定 dtype、shape、元素顺序、字节序、有效输出范围与是否要求相同物理布局，只比定义的有效输出，不比未定义 padding；逐位比较保留 +0/-0、NaN payload 与 Inf 的真实表示。动态 shape、length、index、count 与最终数据共同决定结果，不能只比固定最大 buffer；原地算子要比较修改后的对象，并在重复测量前恢复规定输入状态。确定性要求与误差要求分别确认：原始实现重复输出稳定只证明这些条件下的确定性，不证明数学正确，两侧同错也能逐字节相等。

**换档影响用单变量对照量化。** 从 MemBase 迁到 RegBase 时先记录两边实际的除法模式或近似算法、次正规清零（FTZ）、Cast 舍入与输出饱和；固定配置、分块与输入后逐 case 比有效输出，正确性差分与耗时分别核对。有意换档时在同一实现上只切换该设置，覆盖次正规值与量化舍入临界值，保存 Cast 前结果与最终编码。实测（RegBase 单次除法，固定 `--cce-ftz=true`）：`Reg::Div<float>` 的 INTRINSIC 档相对 PRECISION_0ULP_FTZ_TRUE 在普通组 4096 项中 393 项差 1 ULP，量化临界组 220 项差 1 ULP 且 14 项 int8 输出变化 ±1；FTZ 开关改变下溢组形态（TRUE 档 2840 个零，FALSE 档 216 个零加 2182 个非零次正规）。三档单次中位耗时 3.930、3.829、15.749 µs，计时含探针搬运、除法、量化与发射批次。

## 验证与边界

- 文件摘要假阳性、uint8 视图 50/50 与扰动臂检出为同一环境的成对实测（950DT_9582，CANN 9.1.0）；3-run 配方实测 9/9 场景全等、退出码 0；FNV-1a 哈希实测三次全量 549 条同为 2c273fe57f2cd231。
- 配方验证的是同进程同输入连跑的复现性，不覆盖跨进程、跨机器、驱动重载后的字节一致性（涉及内存分配布局等更多变量，未验证）。
- 算子设计上合法非确定（原子浮点累加、多核归约顺序敏感）时 memcmp 全等判据会失败，那是设计口径问题；dropout 类含真实随机性的算子不适用本配方。
- fp16 特殊值注入不用 `__fp16` 局部变量（GCC 13 连锁解析错），fp32 域生成加位级转换两段式可精确注入 NaN/Inf/0/阈值边界。
- 除法换档数据绑定该探针、固定 SDK 与负载，迁移到其他版本须以同版输入及实际制品复核；文档支持但基线失败的 case 仍暴露待定位问题，失败不能自动成为缩小公开支持域的依据。

## 来源与关联

- 来源：determinism_must_be_measured_on_raw_tensor_bytes.md（`ops/ascendc/runbooks/validations/`），支持原始字节度量与扰动对照双臂结论；aclnn_determinism_3run_bitwise.md（同目录），支持 3-run memcmp 配方与 FNV-1a 哈希形态；migration_bitwise_equivalence_and_observability.md（`ops/ascendc/guides/precision/`），支持逐位合同边界、np.array_equal 语义与换档对照实测。
- 非确定性的根因分类见 [同一程序两次运行结果不同：四类同步冒险](../../debugging/runtime-faults/nondeterminism-four-hazards.md)。
- 确定性输出的 kernel 侧写法（每核私有槽加定序归并）见 [确定性多核归约](../../implementation/compute/deterministic-multi-core-reduction.md)。
- 容差等价的口径设计见 [自建 MERE/MARE 比较器的口径](comparator-relative-error-caliber.md)。
