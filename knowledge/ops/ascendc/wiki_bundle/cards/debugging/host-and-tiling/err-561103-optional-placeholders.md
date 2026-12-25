---
title: 可选输入输出传 null 的占位约定：shape=[0] 占位、框架占位 tensor、校验假空指针
summary: 算子的可选输入输出运行时传 nullptr 有三种失败。可选输入直传 L0 宏注册失败报 561103 或静默输出全 0，要在 L0 建 shape=[0] 占位；可选输出被框架 gen_placeholder 填无效占位地址，辅助 op 访问即 507035，要在 L2 换真实 dummy tensor；判空辅助函数用 nullptr 占位凑签名则 OP_CHECK_NULL 恒触发 161001。
use_when:
  - 带可选输入的算子，凡传 nullptr 的用例 GetWorkspaceSize 失败: 561103，另一些组合静默输出全 0
  - 可选输出传 null 的用例统一 sync stream: 507035，非 null 用例全部通过
  - plog 里 161001 报 argument [workspaceSize] found nullptr，调用方实际传了合法地址
  - 复用判空辅助函数时，给没有的形参硬编码 nullptr 凑签名
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/aclnn-integration, symptom/device-error, symptom/wrong-result, mechanism/address-space, mechanism/uninitialized-memory, technique/guard-check, api/OP_CHECK_NULL, api/ADD_TO_LAUNCHER_LIST_AICORE, tool/plog, error/561103, error/507035, error/161001]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/561103_optional_input_nullptr_placeholder.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/optional_output_null_placeholder_507035.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/compilation/checknotnull_nullptr_placeholder_161001.md
---

# 可选输入输出传 null 的占位约定：shape=[0] 占位、框架占位 tensor、校验假空指针

## 适用条件

- aclnn 自定义算子带可选输入或可选输出（op 定义 ParamType(OPTIONAL)，L2 与 L0 分层结构），运行时存在传 nullptr 的路径。ST 用例表应覆盖每个可选输入单独为空和多个同时为空的组合，缺陷常只在部分组合暴露。
- 三个场景均在 Ascend 950PR、CANN 9.1.0 实测闭环。占位约定针对 aclnn eager 直调路径；GE 图模式对 nullptr 可选输入自动生成 placeholder 的行为未验证。
- 不覆盖 Tiling 不判可选性而直接读数据的算子；框架若提供关闭 gen_placeholder 的官方开关属更优解，本卡环境未找到。

## 要点

**先按报错分流。**

| 信号 | 场景 | 处理位置 |
| --- | --- | --- |
| GetWorkspaceSize 失败 561103，或某组合静默输出全 0 | 可选输入 nullptr 直传 L0 | L0 建 shape=[0] 占位 |
| 可选输出 null 用例统一 507035，plog errcode 95 | 框架为 null 可选输出生成无效占位地址 | L2 换真实 dummy tensor |
| 161001 报出参 found nullptr 而调用方传了合法地址 | 校验函数用 nullptr 占位凑签名 | 收缩形参，出参入口自查 |

**可选输入：L0 宏不接受 nullptr，占位 shape 必须是 [0]。** ADD_TO_LAUNCHER_LIST_AICORE 不支持 nullptr tensor：L2 的 l0op::Contiguous 对 nullptr 跳过后原样下传，L0 注册失败返回 nullptr，L2 的 CHECK_RET 触发 561103；另一类组合不报错但输出全 0。在 L0 里把 nullptr 可选输入替换为 0 元素占位 tensor，kernel 按 TilingData 的 hasXxx 标志跳过读取：

```cpp
auto createPlaceholder = [&executor](DataType dtype) -> const aclTensor* {
    Shape s;
    s.SetDimNum(1);
    s.SetDim(0, 0);   // shape=[0]，0 元素
    return executor->AllocTensor(s, dtype);
};
const aclTensor* skip1T = (skip1 != nullptr) ? skip1 : placeholderMain;
```

shape 用 [0] 不能用 [1]：Tiling 以 shape 元素数大于 0 判定输入存在，[1] 会让 kernel 去读未初始化的占位数据。dtype 按算子校验约定取主 dtype 或 int32，占位不参与计算。配套的 Tiling 判可选性不能只看 GetInputShape(i) 非 null，GE eager 模式本来就可能给空 shape 的 placeholder，要检查 shape 元素数大于 0。

**可选输出：框架占位 tensor 的地址无效，只能 L2 兜底。** kernel config JSON 配置 `optionalOutputMode: "gen_placeholder"` 时，null 可选输出被框架填一个形似合法的占位地址，但内存未分配；框架在 kernel 前后插入的 MemSet、NonFiniteCheck 等辅助 op 访问该地址即 errcode 95（The DDR address of the MTE instruction is out of range），流同步报 507035。排除法可确认崩溃在框架侧：kernel 里对未启用分支直接 return 仍崩，L0 条件 OP_OUTPUT 也仍崩。处理是在 L2 进 L0 之前把 null 换成内存真实有效的 dummy tensor，框架就不再生成占位：

```cpp
aclTensor* inverseTensor = inverse;
if (inverseTensor == nullptr) {
    int64_t numel = x->GetViewShape().GetShapeSize();
    void* invDev = nullptr;
    aclrtMalloc(&invDev, static_cast<size_t>(numel * sizeof(int64_t)),
                ACL_MEM_MALLOC_HUGE_FIRST);
    inverseTensor = aclCreateTensor(invShape.data(), invShape.size(), ACL_INT64,
                                    invStrides.data(), 0, ACL_FORMAT_ND,
                                    invShape.data(), invShape.size(), invDev);
}
```

判别证据链：非 null 用例全部 PASS 而 null 用例统一 507035；plog 的 GetArgsInfo 里该参数位是个占位地址而非 0；config JSON 里有 optionalOutputMode。已知代价：两段式接口里 dummy 的设备内存无法在执行段释放，存在泄漏；按上界分配在大 numel 时吃设备内存。

**校验函数：nullptr 占位凑签名让 OP_CHECK_NULL 恒触发。** 复用参数更多的判空辅助函数时，把没有的形参（workspaceSize、executor）硬编码 nullptr。OP_CHECK_NULL 检查的是传入值是否为空，占位等于主动喂空指针。阻断形态让 GetWorkspaceSize 恒返 161001；噪声形态只打错误日志不中断调用，ST 照样全过，plog 高度误导。修复：辅助函数形参收缩为实际持有的张量，出参在 GetWorkspaceSize 入口用 OP_CHECK_NULL 自查。读 plog 时先区分"记了错误日志"与"调用失败返回"，161001 日志不必然意味着失败。

## 验证与边界

- 三个场景的修复都在 950PR、CANN 9.1.0 实测闭环：可选输入占位后同批用例 PASS（一例 MERE=2.40e-08，其余 0.00e+00），全量 57/57；可选输出换 dummy 后 int32 用例 32/32、UT 13/13；校验收缩后 161001 消失且 23/23 无回归。
- shape=[1] 占位的实际危害（kernel 读占位数据是否出错或越界）未上板验证，仅静态推断；不要带 [1] 版本上板。
- 可选输入占位依赖 Tiling 以 shapeSize>0 判存在的契约；用专用属性等其他方式判定可选性的算子需重新核对占位语义，且 kernel 必须按 TilingData 标志跳过读取，否则仍会出错。
- gen_placeholder 的占位地址为何无效只追到行为层（地址形似合法、内存未分配），机制层未查；其他 CANN 版本的占位行为未验证。
- 噪声形态修复后 plog 是否清净未复查，确认成本是一次调用加一次 grep；CHECK_COND 在 bool 返回路径只记日志不中断属运行观测，宏展开语义未源码级验证。
- 输出全 0 用例与 561103 同根因，被占位修复一并解决；kernel 内组合逻辑的假设已被修复结果证伪。

## 来源与关联

- 来源：561103_optional_input_nullptr_placeholder.md、optional_output_null_placeholder_507035.md、checknotnull_nullptr_placeholder_161001.md（均在 `ops/ascendc/runbooks/compilation/`），分别支持可选输入占位配方、框架占位输出的判别与 L2 兜底、校验占位 nullptr 的两形态。
- OP_CHECK 校验宏的另两类高频写错见 [OP_CHECK 的两类高频写错](../compile-errors/err-161002-op-check-macro.md)；errcode 95 的另一类成因（workspace 保留区）见 [写 workspace 就报 507035 errcode 95](err-507035-workspace-reserved.md)；plog 的打开与判读见 [507035 向量核异常排查](../runtime-faults/err-507035-plog-triage.md)。
