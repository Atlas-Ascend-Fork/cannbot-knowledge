---
title: arch35 上 UB 到 GM 的 DataCopyExtParams 写入静默失效：输出近零或大面积垃圾
summary: 950PR、CANN 9.1.0 上 DataCopyPad 从 UB 往 GM 搬运时用 DataCopyExtParams 形态，编译和 UT 全过、运行不报错，数据却没有写进 GM：输出近零（fp16 下 0.000061，是未初始化内存的特征），或者大面积垃圾，单核用例也失败，失配随张量变大而爆炸。TQue 配对正确也救不回来。改成 DataCopyParams 变体，或者退到 GetValue、SetValue 标量通路后恢复。
use_when:
  - 输出近零且没有任何报错，fp16 的实际值在 0.000061、0.000002 这一量级
  - 改成 TQue 流水后，原来通过的单核用例也开始失败，MARE 到 1e8 量级
  - arch35 上用 DataCopyExtParams{1, bytes, 0, 0, 0} 做 UB 到 GM 的整块拷贝
  - 编译通过、UT 全过，ST Real 里数据搬运的结果不对
platforms: [950]
exec_model: [simd]
scope: [kernel]
tags: [domain/data-movement, symptom/wrong-result, mechanism/platform-capability, technique/probe, technique/rebuild-clean, api/DataCopyPad, api/DataCopyExtParams, api/DataCopyParams, api/GetValue, api/SetValue]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/precision/arch35_ub_gm_datacopyextparams_write_fail.md
---

# arch35 上 UB 到 GM 的 DataCopyExtParams 写入静默失效：输出近零或大面积垃圾

## 适用条件

- Ascend 950PR（DAV_3510，arch35）、CANN 9.1.0，kernel 里用 `DataCopyPad(GlobalTensor, LocalTensor, DataCopyExtParams)` 从 UB 往 GM 写，例如 GM 到 UB 到 GM 的中转里 UB 到 GM 那一段。
- 结论来自一个 scatter 类算子两轮联调的实测，机制没有定位到指令层。
- GM 到 UB 方向用同样的参数实测正常，不因这条结论禁用。

## 要点

**两种失败形态。** 都没有编译报错和运行报错：

| 形态 | 写法 | 现象 |
| --- | --- | --- |
| 整块拷贝静默失效 | `DataCopyExtParams{1, bytes, 0, 0, 0}` | 输出近零：golden=2.964844、actual=0.000061，rel_err=1.00e+00 |
| TQue 管线下数据损坏 | TQue 配对正确，UB 到 GM 仍用 DataCopyExtParams | 全量失败，单核用例也失败，MARE 最大 9.92e+07 |

第一种形态里 `0.000061` 约等于 2 的 -14 次方，是 fp16 最小正规数，输出基本是未初始化内存，说明数据没有写进 GM。`--make_clean` 干净重建排除缓存二进制后现象不变；单元素的 DataCopyPad（同样 DataCopyExtParams 形态）同样不落盘。

**判别口径。** 编译通过加 UT 通过不等于搬运正确，UT 只测 Tiling。失败模式是关键信号：跨核可见性问题表现为小张量失败、大张量通过；搬运 API 损坏表现为全量失败、失配随规模爆炸、单核也失败。第二种形态用 TQue 队列语义排除了“MTE2 到 MTE3 顺序没保证”，单核用例失败排除了缓存一致性的解释。

**两条出路。**

- 标量通路：这一段改成 `GlobalTensor::GetValue`、`SetValue` 逐元素读写，不再经 UB 中转。它是单核、千级元素规模下的正确性兜底；多核场景下标量写 GM 有跨核可见性限制。
- `DataCopyParams` 变体加向量桥接：对齐 tile 上实测 bit-exact。

```cpp
DataCopyParams copyParams;
copyParams.blockCount = 1;
copyParams.srcStride = 0;
copyParams.dstStride = 0;
copyParams.blockLen = static_cast<uint16_t>(tileElem * sizeof(D_T_DATA));
DataCopyPadParams padParams{false, 0, 0, 0};

LocalTensor<D_T_DATA> inLocal = copyInQueue_.template AllocTensor<D_T_DATA>();
DataCopyPad(inLocal, dataGm_[offset], copyParams, padParams);
copyInQueue_.EnQue(inLocal);

LocalTensor<D_T_DATA> midLocal = copyInQueue_.template DeQue<D_T_DATA>();
LocalTensor<D_T_DATA> outLocal = copyOutQueue_.template AllocTensor<D_T_DATA>();
Adds(outLocal, midLocal, static_cast<D_T_DATA>(0), static_cast<int32_t>(tileElem));   // 加 0，等效拷贝
copyOutQueue_.EnQue(outLocal);
copyInQueue_.FreeTensor(midLocal);

LocalTensor<D_T_DATA> gmLocal = copyOutQueue_.template DeQue<D_T_DATA>();
DataCopyPad(yGm_[offset], gmLocal, copyParams);
copyOutQueue_.FreeTensor(gmLocal);
```

`Adds` 这类向量操作要求元素数按 32B 除以 sizeof(T) 对齐（fp16 是 16 的倍数），非对齐尾部另行处理。

**另一份记录的成立条件。** 同一个知识库里另有 950 上的记录，用多块、带 stride 的 DataCopyExtParams 做 UB 到 GM 的写回，并在 CANN 9.0.1、9.2.0 上验证通过，见 [DataCopyExtParams 步距单位随方向变](../../implementation/data-movement/datacopyextparams-stride-tail-round.md)。两边各自成立。合起来的做法是：arch35 上第一次用 UB 到 GM 的 DataCopyExtParams 时，先用已知非零的数据做一次拷贝加比对的冒烟，不默认它落盘。

**排查手段。** 逐通路替换：把可疑的那一段换成标量访存，看输出是否从近零变成真实数据。本例换成 SetValue 后 actual 变成 -3.166016、2.796875 这类真实值，说明替换前 MTE3 的块写没有落盘。加 `PipeBarrier<PIPE_ALL>` 补 MTE3 屏障无效，UB 预算核对无超限。排查前先做一次干净构建。

## 验证与边界

- 第一种形态修复后，全标量通路的 4 个用例 `MERE=0.00e+00, MARE=0.00e+00`（1024、8192、8192、80 个元素，float16）。
- 第二种形态：编译成功、UT 17 个通过，ST Real 全量失败，单核用例 PIERCE3 `MERE=2.75e+00`、`MARE=1.64e+02`，PIERCE2_2 `MERE=2.71e+03`、`MARE=9.92e+07`。改回标量拷贝后恢复“大张量过、小张量挂”的跨核可见性失败模式，说明 DataCopyExtParams 的损坏是独立叠加的根因。
- `DataCopyParams` 加 TQue 加 Adds 的版本，大张量用例（2M 到 4M 元素）MERE、MARE 全为 0。
- 结论限定在 950PR、arch35、CANN 9.1.0，其他平台和版本没有验证。
- `DataCopyParams` 替代路线只在对齐 tile 上验证（fp16，tileElem 为 16 的倍数），非对齐尾部没有单独验证。`DataCopyParams` 与 DataCopyPad 的可用重载组合按调用形态而异，一轮替换曾报 `no matching function for call to 'DataCopyPad'`，采用前按头文件核对目标调用形态。
- 另一个 ROIAlign 类算子实测 `GlobalTensor::SetValue` 逐元素写 GM 也有“kernel 内读回正确、host 侧尾部丢写”的形态。标量通路与 DMA 通路在 arch35 上各有失效面，写 GM 的选型要双向核对。
- 换了搬运写法后，跑一组覆盖单核与多核、小与大张量的 ST Real 用例再下结论。

## 来源与关联

- 来源：arch35_ub_gm_datacopyextparams_write_fail.md（`ops/ascendc/runbooks/precision/`），支持两种失败形态、判别口径、两条出路与全部实测数字。
- UB 到 GM 的 stride 单位、尾块取整与多核写回的边界覆盖见 [DataCopyExtParams 步距单位随方向变](../../implementation/data-movement/datacopyextparams-stride-tail-round.md)。
- 纯搬运 kernel 里 GM 到 GM 无重载、需要 UB 中转时的桥接写法见 [纯搬运 kernel 的桥接](../../implementation/data-movement/pure-copy-vec-bridge.md)。
- 增量编译沿用旧二进制造成的假象见 [改了 kernel 却测旧行为](../../environment/build-and-package/stale-kernel-binary-after-rebuild.md)。
