---
title: ST 批跑退出码 137：容器 cgroup OOM 与 kernel 未完成被超时杀掉的两类判别
summary: ST 批量执行进程被 SIGKILL（退出码 137）有两类成因：容器 cgroup 内存限额（free 显示的是宿主内存，是假象）与 kernel 未执行完、进程阻塞在 aclrtSynchronizeStream 被外层工具超时杀掉。先查 dmesg 与 cgroup 限额文件排除 OOM，再用 stderr 分阶段插桩定位阻塞点。
use_when:
  - python3 test.py 或 ST 进程报 EXIT_CODE=137 / Killed，日志截断在中段
  - free -h 显示内存充足、npu-smi 显示 HBM 占用很低，进程却被杀
  - 进程被杀后立即重启，又在 NPU 初始化阶段被杀，单条用例单独跑正常
  - 插桩日志停在 aclnnXxx ret=0 之后，没有 aclrtSynchronizeStream 的返回打印
platforms: [950]
exec_model: []
scope: [host]
tags: [domain/env-toolchain, symptom/crash, symptom/hang, mechanism/core-imbalance, technique/probe, api/aclrtSynchronizeStream, api/PYTORCH_NPU_ALLOC_CONF]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/st_batch_exit_137_cgroup_limit_npu_cleanup_wait.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/st_exit_137_timeout_kill_not_oom.md
---

# ST 批跑退出码 137：容器 cgroup OOM 与 kernel 未完成被超时杀掉的两类判别

## 适用条件

- 容器或 CI 里批量跑 torch_npu 或 aclnn 两段式 ST，进程被 SIGKILL（退出码 137），日志截断在中段且无错误输出。执行命令外层有超时机制（shell 工具、CI runner）。
- 实测在 Ascend950PR 加 CANN 9.1.0 完成：OOM 型为 cgroup v1 容器（限额 32GB），超时型为大 shape 用例。判别方法本身与平台无关。
- 不覆盖段错误（139）、编译失败、NPU 侧错误码（507035 等）各自的路径；执行环境没有超时机制时，慢 kernel 表现为长期挂起而非 137。

## 要点

**退出码 137 只说明被 SIGKILL，先分两个方向。** 137 = 128 加 9。SIGKILL 的两个常见来源是 cgroup OOM killer 与外层工具超时。判别顺序：先查 `dmesg` 有无 OOM kill 记录；再查容器真实限额：

```bash
cat /sys/fs/cgroup/memory/memory.limit_in_bytes   # cgroup v2 是 /sys/fs/cgroup/memory.max
cat /sys/fs/cgroup/memory/memory.max_usage_in_bytes
cat /sys/fs/cgroup/memory/memory.oom_control      # oom_kill 计数
```

`free -h` 显示的是宿主内存，与容器限额无关：一次实测宿主可用 685GB，容器限额 34359738368 字节（32GB）且峰值恰好打满、oom_kill 计数 36；`npu-smi` 显示 HBM 只用 5.4/128GB 也不能排除 OOM。cgroup v1 文件可能因权限读不到内容，读不到不等于存在或不存在限额，可用 python 循环分配大块内存验证限额是否真实生效。

**OOM 方向成立时的执行策略。** 单进程顺序批跑会在 torch_npu 侧累积越过限额，失败用例本身只有 754 个元素，是累积效应；进程内 del 加 gc.collect() 加 torch.npu.empty_cache() 实测拦不住，子进程退出是唯一可靠的内存复位。已验证的结构是：每批约 25 条用例独立子进程；批间固定等待数秒，因为被杀后 NPU runtime 的清理是异步的，立即重启会在初始化阶段再次被杀，实测等 8 到 15 秒恢复；失败批重试前再等待并减半批大小，把触发限额的大用例隔进小子批；结果按批落盘、汇总时如实报告失败批。`PYTORCH_NPU_ALLOC_CONF=expandable_segments:True` 单独使用不能解决。减半到个位数仍失败的批说明该批在本容器内无法完成，如实上报并由 C++ ST 全量覆盖。

**不是 OOM 时用阶段插桩定位阻塞点。** 在测试程序每个执行阶段后加 `fprintf(stderr, ...) + fflush(stderr)`，重定向到文件时必须 fflush，否则缓冲会伪造最后一条打印。阶段覆盖：数据生成 → 创建 aclTensor → GetWorkspaceSize → aclrtMalloc → aclnn 调用 → 流同步。

```cpp
ret = aclnnXxx(...);
fprintf(stderr, "[DEBUG] aclnn ret=%d\n", (int)ret); fflush(stderr);
ret = aclrtSynchronizeStream(stream);
fprintf(stderr, "[DEBUG] sync ret=%d\n", (int)ret); fflush(stderr);
```

判读：日志停在 `aclnnXxx ret=0` 之后、没有 sync 的返回打印，说明 host 两段式下发已成功、进程阻塞在流同步上等 kernel 执行完，是被外层工具超时 SIGKILL；此时查 kernel 执行时间（切分并行度、算法路径），不再查内存。一次实测的根因是 tiling 多核切分退化、并行度坍缩，修复并行度后同一插桩出现 `aclrtSynchronizeStream ret=0`、用例 PASS，判别链正反两面闭环。日志停在更早阶段（数据生成、tensor 创建）则问题在 host 侧。

**顺手排除干扰项。** `npu-smi info` 查 NPU 健康与残留进程：同容器他人遗留的测试进程会压缩可用内存并拖慢 kill 后的清理；再跑一条单用例对照，确认不是用例本身的问题。

## 验证与边界

- 实测：OOM 型的三次被杀（分别跑到初始化期、183 条、初始化期）、限额与 oom_kill 证据、分批后已完成批全部 PASS；超时型的插桩链在修复前后各复现一次。平台均为 Ascend950PR 加 CANN 9.1.0。
- cgroup v2 的 memory.max 机制相同但未实测，推断可迁移。
- 插桩判别只把问题定位到流同步阻塞即 kernel 未完成，不区分 kernel 慢与 kernel 死锁，进一步区分需要 plog 时间戳或 profiling，来源未验证。
- 批间等待时长依赖清理速度，机器繁忙时加大；32GB 是该容器配置，其他环境按限额与单用例峰值重调批大小。

## 来源与关联

- 来源：st_batch_exit_137_cgroup_limit_npu_cleanup_wait.md（ops/ascendc/runbooks/validations/），支持 OOM 型的限额证据与分批执行策略；st_exit_137_timeout_kill_not_oom.md（同目录），支持超时型的插桩判别链。
- 进程隔离与分批的另一形态见 [fork 隔离约 35 例后驱动耗尽](acl-fork-isolation-driver-exhaustion.md)；批量失败而单条通过的通用排查见 [批量跑失败单条通过](../../debugging/host-and-tiling/err-161002-batch-run-failure.md)。
