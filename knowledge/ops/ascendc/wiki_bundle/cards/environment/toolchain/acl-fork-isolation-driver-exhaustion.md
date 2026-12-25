---
title: 多用例 aclnn ST 单进程即崩、fork 约 35 例后驱动耗尽：每用例子进程加分批父进程
summary: CANN 9.1.0 上单进程顺序跑第二条 aclnn 用例即崩：销毁 executor 报 double free，不销毁则第二条段错误。每用例 fork 子进程并完整走 aclInit 到 aclFinalize 可隔离，但循环约 35 次后驱动拒绝分配并挂起。稳定形态是每用例一个子进程，全量按批用独立父进程执行。
use_when:
  - 第一条用例 PASS，第二条报 free(): double free detected in tcache 2 或直接段错误
  - fork 子进程跑全量回归，中段 aclrtMalloc 连 2KB 都失败，随后 SIGSEGV、后续用例挂起
  - 失败用例抽成独立单用例程序，在全新进程复跑完全正常
platforms: [950]
exec_model: []
scope: [host, toolchain]
tags: [domain/env-toolchain, symptom/crash, symptom/hang, mechanism/stale-artifact, technique/probe, api/aclInit, api/aclFinalize, api/aclrtMalloc, api/CommonOpExecutorRun]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/fork_isolation_acl_driver_accumulation.md
---

# 多用例 aclnn ST 单进程即崩、fork 约 35 例后驱动耗尽：每用例子进程加分批父进程

## 适用条件

- aclnn 两段式接口的 C++ ST 或回归工程，NPU 上一个进程循环执行多条用例，或 fork 进程隔离跑全量。单条用例的独立进程不受影响。
- 实测在 Ascend950PR（CANN 9.1.0）上完成；其他 CANN 版本未验证，若新版本修复了 executor 析构的堆污染则无需此模式。
- 用例间需要共享设备状态（stream 复用、持久 workspace）时不适用 fork 模式；Python、PyACL 侧是否有同类问题未验证。

## 要点

**先认两个限制。** 限制一：单进程第二条用例必崩。显式调 `aclDestroyAclOpExecutor(executor)` 时首用例 PASS 后立刻 `free(): double free detected in tcache 2`，进程 EXIT 134；不显式销毁（交给 CommonOpExecutorRun 内部析构）时第二条用例直接段错误，EXIT 139。`MALLOC_CHECK_=0` 与 `MALLOC_CONF_=tcache_count=0` 都压不住，是真实堆损坏，机制归因为 executor 析构污染堆（推断，未做 valgrind 或 ASAN 级定位）。限制二：fork 隔离有累积上限，见下文第三步。

**处理第一层：每用例 fork 子进程，子进程完整走 ACL 生命周期，父进程不预初始化。**

```cpp
pid_t pid = fork();
if (pid == 0) {
    aclInit(nullptr);
    aclrtSetDevice(deviceId);
    aclrtCreateStream(&stream);
    bool ok = RunTestReal(tc, stream);
    fflush(stdout);
    aclrtDestroyStream(stream);
    aclrtResetDevice(deviceId);
    aclFinalize();
    _exit(ok ? 0 : 1);      // 子进程退出用 _exit
} else {
    waitpid(pid, &status, 0);  // 用 WIFEXITED/WTERMSIG 区分崩溃与断言失败
}
```

两个实测前提：设备上下文不能跨 fork 继承，父进程提前 aclInit 后子进程只补 aclrtSetDevice 的写法全部用例创建输入张量失败；子进程必须从 aclInit 到 aclFinalize 全套自建。改后小规模 10/10 通过。

**处理第二层：全量分批父进程。** fork 加 aclInit/aclFinalize 循环约 35 次后，驱动开始拒绝新分配：失败用例 `aclrtMalloc` 只申请 2KB 也返回非 0，子进程 SIGSEGV，下一个用例挂起、整轮超时。约 35 是单次观测的失败位置不是精确阈值；另一次验收里单父进程 76 次 fork 一次性 74/74 通过过，说明耗尽具间歇性，分批是不依赖运气的稳定形态。按批切片、每批一个独立父进程，结果拼接：

```bash
./run_st.sh --start 1  --count 25   # 25/25
./run_st.sh --start 26 --count 25   # 25/25
./run_st.sh --start 51 --count 24   # 24/24 -> 拼接 74/74
```

**判别探针：区分用例问题与累积问题。** 把失败用例的 aclnn 调用序列抽成独立单用例程序，全新进程复跑并逐调用打印返回码。实测输出全 0 且结果 PASS，即单用例完全正常，问题锁定为套件级累积；此时不要去查该用例的 shape 与 dtype。

## 验证与边界

- 实测：单进程崩溃两形态、fork 隔离闭环、约第 35 例耗尽、分批 74/74 交付，均发生在 Ascend950PR 加 CANN 9.1.0。
- 堆污染本体未做 valgrind 或 ASAN 级定位，驱动累积的具体资源与精确阈值未验证；分批的代价是多次进程启动与结果拼接，仅适用于测试场景。
- 子进程内再嵌套 fork 未验证；SIGSEGV 后不清理直接跑下一个用例会把设备留在坏状态，放大成后续全部挂起。

## 来源与关联

- 来源：fork_isolation_acl_driver_accumulation.md（ops/ascendc/runbooks/validations/），支持两个限制的报错形态、fork 结构与分批参数。
- executor 与 ACL 对象生命周期的契约见 [acl 对象生命周期契约](../../debugging/host-and-tiling/acl-object-lifetime-contracts.md)；批跑被杀的另一类成因见 [ST 批跑退出码 137](st-exit-137-oom.md)。
