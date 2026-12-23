---
type: Runbook
title: "dav-m200 count-block 重叠尾块双侧失配"
description: "count-block 重叠尾块会让 GM/UB 同时失去 32B 对齐；改用对齐 bulk 加精确标量尾，保留 end-anchored overlap 的独立适用边界。"
tags: [task.debugging, topic.data_movement, topic.alignment]
status: stable
sources: []
created_at: "2026-09-16T00:00:00Z"
updated_at: '2026-11-19T00:00:00Z'
platforms: ["310p"]
aliases: ["ragged tail"]
---

# dav-m200 count-block 重叠尾块双侧失配

## 现象

在 Ascend310P3 的 Router kernel 中，为处理不足一个 32B block 的尾部，初版从 `count-block` 起再做一次“重叠尾块” `DataCopy`。当整块长度不是 32B 倍数时，这个重叠块的 GM 地址和 UB 地址会同时失去对齐；运行没有报错，但末 chunk 的若干行保留旧值，表现为确定性的错误 TopK ID 和 stale value。尝试寻找 `DataCopyPad` 兜底时，dav-m200 头文件又明确给出 `ASCENDC_REPORT_NOT_SUPPORT`。

## 适用场景

- 工程形态：AscendC kernel 直调，GM↔UB count 形块搬运及张量尾块。
- API 路径：`DataCopy`、`GlobalTensor::GetValue/SetValue`、`DataCopyPad` 支持性检查。
- 验证过的平台与 CANN 版本：Ascend310P3（dav-m200）+ CANN 9.0.0。
- 适用粒度：`operator_family`，限相似连续行块及 count 形搬运。
- 路线优先级：`recommended_fastpath`：对齐 bulk 加精确头尾，避免重叠块双侧失配。这里只否定 `count-block` 回退造成的 GM/UB 双侧非 32B 对齐；不一概否决原卡中地址对齐、写集幂等的 end-anchored overlap 路线。
- 不适用/未验证场景：多核共享同一 32B 块的写所有权、stride/2D 搬运、其它 CANN 版本；这些需要另做所有权与对齐设计。

## 判别方法

先计算每个 copy 的两端地址，而不是只检查元素总数：`gm_byte_offset % 32` 与 `ub_byte_offset % 32` 都必须为零。尾部若采用 `count-block` 回退，要单独检查这个回退起点；它在普通块对齐时仍可能双侧失配。

安装头文件的直接观测为：

```text
ASCENDC_REPORT_NOT_SUPPORT(false, "DataCopyPad from GM to VECIN / VECOUT");
```

因此不能把 `DataCopyPad` 当作 dav-m200 的可执行替代方案。初版全量输出还同时出现尾行 ID 错误和 value stale；这比单纯浮点 mismatch 更指向搬运未写回。

## 解决配方

初版的尾块因果段如下。两个 `Copy*Block(...count-block...)` 调用就是双侧对齐被破坏的位置：

```cpp
        const int32_t inputBlock = 32 / static_cast<int32_t>(sizeof(T));
        const int32_t inputCount = rows * n_;
        const int32_t inputAligned = inputCount & ~(inputBlock - 1);
        const int64_t inputOffset = rowStart * n_;
        if (inputAligned > 0) {
            CopyInputBlock(inputOffset, 0, inputAligned, raw);
        }
        if (inputAligned != inputCount) {
            CopyInputBlock(inputOffset + inputCount - inputBlock,
                           inputCount - inputBlock, inputBlock, raw);
        }
```

```cpp
        const int32_t valueBlock = 32 / static_cast<int32_t>(sizeof(T));
        const int32_t valueAligned = outCount & ~(valueBlock - 1);
        const int64_t outputOffset = rowStart * k_;
        if (valueAligned > 0) {
            CopyOutputBlock(outputOffset, 0, valueAligned, selectedOut);
        }
        if (valueAligned != outCount) {
            CopyOutputBlock(outputOffset + outCount - valueBlock,
                            outCount - valueBlock, valueBlock, selectedOut);
        }
        const int32_t idAligned = outCount & ~3;
        if (idAligned > 0) {
            CopyIdsBlock(outputOffset, 0, idAligned, ids);
        }
        if (idAligned != outCount) {
            CopyIdsBlock(outputOffset + outCount - 4, outCount - 4, 4, ids);
        }
```

实际修复后的完整输入与输出 helper（逐字恢复）。bulk 只覆盖对齐前缀，余下元素用 `GlobalTensor` 标量访问精确写读，不再回退到重叠块：

```cpp
    __aicore__ inline void LoadInput(int64_t srcOffset, int32_t count, LocalTensor<T> raw)
    {
        const int32_t block = 32 / static_cast<int32_t>(sizeof(T));
        const int32_t bulk = count & ~(block - 1);
        if (bulk > 0) {
            DataCopy(raw[0], xGM_[srcOffset], bulk);
            PipeBarrier<PIPE_ALL>();
        }
        for (int32_t j = bulk; j < count; ++j) {
            raw.SetValue(j, xGM_.GetValue(srcOffset + j));
        }
    }

    __aicore__ inline void StoreOutputs(int64_t dstOffset, int32_t count,
                                        LocalTensor<T> values, LocalTensor<int64_t> ids)
    {
        const int32_t valueBlock = 32 / static_cast<int32_t>(sizeof(T));
        const int32_t valueBulk = count & ~(valueBlock - 1);
        if (valueBulk > 0) {
            DataCopy(valuesGM_[dstOffset], values[0], valueBulk);
        }
        for (int32_t j = valueBulk; j < count; ++j) {
            valuesGM_.SetValue(dstOffset + j, values.GetValue(j));
        }
        const int32_t idBulk = count & ~3;
        if (idBulk > 0) {
            DataCopy(idsGM_[dstOffset], ids[0], idBulk);
        }
        for (int32_t j = idBulk; j < count; ++j) {
            idsGM_.SetValue(dstOffset + j, ids.GetValue(j));
        }
        PipeBarrier<PIPE_ALL>();
    }
```

## 设计决策

选择“对齐 bulk + 标量尾”而不是重叠读写，因为后者虽然避免越界，却没有解决两端地址对齐。末 chunk 按真实 `rows` 处理，删除为了凑块而回延伸行的做法。该方案优先保证单写者与精确尾语义；多核场景仍须保证一个 32B 块只有一个写者。

## 系统信息

- kernel：`kernel/op_kernel/router.cpp` 的输入、value 和 ID 搬运路径。
- SDK：`dav_m200/kernel_operator_data_copy_impl.h` 的 `DataCopyPad` 支持性实现。
- 验证：冻结 CPU golden 的 ID 严格相等和 value eco 比对。

## 预防

- 审查所有尾块公式时，同时写出 GM/UB 的字节地址取模。
- 在 m200 上先检查头文件支持性，不把其它平台的 `DataCopyPad` 经验直接移入。
- 给末行使用独立 sentinel，能区分 stale 未写与计算错误。

## 验证信号

- 初版全量比对工具汇总为 `PASS=9`、`FAIL=41`，严格 ID 相等仅部分成立；失败包含末行索引损坏和 value 异常（来源平台：310p；证据等级：tool_observed）。
- 改成对齐 bulk 与标量尾、并完成另外两个独立数值修复后，全量精度为 `PASS=50`、`FAIL=0`，ID 严格相等全部通过（来源平台：310p；证据等级：artifact_verified）。本卡的对齐归因由失配地址公式和实际尾行信号绑定，终态不作为单变量消融。

## 失效边界

当前标量尾路径在单写者场景验证；多核并发写同一 32B 块时不应直接复制。二维 stride、非连续 layout、其它 CANN 版本未验证。未决项：对多核尾块采用 UB 组块后单核写回，并补对齐参数化测试。

## 坏实践

- 只看 count 是否覆盖所有元素，不看 copy 两端地址。
- 用重叠尾块掩盖越界，却引入 GM/UB 双侧失配。
- 在 m200 上继续调用已标记 `REPORT_NOT_SUPPORT` 的 `DataCopyPad`，或删除尾用例让错误消失。

## 误诊

将尾行错误归为 TopK tie 处理不稳定，会误导修复方向。tie 逻辑不能解释错误集中在搬运尾块以及 stale value；应先验证内存写回，再审查选择算法。
