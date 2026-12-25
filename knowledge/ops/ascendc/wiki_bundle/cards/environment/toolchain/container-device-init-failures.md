---
title: 容器里 NPU 设备可见却初始化失败：先实测探测，再按时间戳读首错分型处理
summary: npu-smi 看得见卡、/dev/davinci 节点在，初始化却失败时，先建 tensor 同步实测可用性，再按时间戳找最早 drvErr 分型：aclInit 为 0 而 aclrtSetDevice 报 507033 多为 ascend runtime 未注入驱动库；aclInit 本身非零则读 drvGetDevNum 首错链，aclInit 的返回不是首错。
use_when:
  - 容器内 npu-smi info 正常显示该卡，aclInit 成功而 aclrtSetDevice 报 507033 device retain error
  - 日志里 get platform info failed, drvErr=87 或 Failed to drvGetDevNum, ret=87, num=0
  - torch.npu.is_available() 打印 True，第一条用例却在 NPU 上报 507033
platforms: [950]
exec_model: []
scope: [toolchain]
tags: [domain/env-toolchain, symptom/device-error, mechanism/platform-capability, technique/probe, api/aclrtSetDevice, api/aclInit, api/ASCEND_VISIBLE_DEVICES, api/ASCEND_RT_VISIBLE_DEVICES, api/LD_LIBRARY_PATH, error/507033, error/507008, error/107001]
status: stable
sources:
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/507033_container_ascend_runtime_device_injection.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/runtime/container_npu_init_first_error_is_driver_device_count_call.md
  - cannbot-knowledge@c3d47762cd9482933faf6f1787569cc8cd8891c2:ops/ascendc/runbooks/validations/is_available_true_507033_probe.md
---

# 容器里 NPU 设备可见却初始化失败：先实测探测，再按时间戳读首错分型处理

## 适用条件

- 容器内跑自定义算子或 ST：`npu-smi info` 能看到卡、`/dev/davinci*` 节点存在，但 aclInit 或 aclrtSetDevice 失败。判别方法与具体算子无关。
- 实测在 950 宿主（Ascend950DT、Ascend950PR）上完成，CANN 9.1.0 与 9.2.0，容器内含 torch 2.7.1 加 torch_npu 的环境。
- 不覆盖权限组（GID）修复、驱动与 CANN 版本不匹配、设备复位等恢复手段；SetDevice 成功而算子执行失败属算子层问题，不在本卡范围。

## 要点

**第一步：实测探测，不信 is_available。** `torch.npu.is_available()` 只反映驱动可见性。用建 tensor 加同步代替它：

```bash
python3 -c "
import torch, torch_npu
torch.npu.set_device(0)
t = torch.tensor([1.0], device='npu'); t.cpu()
print('NPU OK')"
```

ctypes 直调 libascendcl.so 可绕开 torch 层归因。一次实测的观测矩阵：

| 探针 | 输出 | 含义 |
| --- | --- | --- |
| aclInit | ret=0 | ACL 库加载正常 |
| aclrtGetDeviceCount | 1 | 运行时可见 1 个设备 |
| aclrtSetDevice(0) | 507033 | 设备存在但启动失败 |
| aclrtSetDevice(1..7) | 107001 | 其余设备号无效 |
| ls /dev/davinci* /dev/devmm_svm | devmm_svm 不存在 | 设备节点不全 |
| npu-smi info | ret -8010 或挂起 | 驱动通信异常 |

判为环境故障时 NPU 用例整体 SKIP，回退 CPU golden、UT 或 Mock 继续验证脚手架，不要逐条 FAIL 跑完全量。

**第二步：aclInit 非零时，按时间戳找首错。** 设 `ASCEND_GLOBAL_LOG_LEVEL=1` 加 `ASCEND_SLOG_PRINT_TO_STDOUT=1` 取全链路日志，把全部 [ERROR] 行按时间排序取第一条，与 `aclInitImpl: start to execute aclInit` 的时间戳比先后。实测首错链（950，CANN 9.2.0）：

```text
get platform info failed, drvErr=87          <- 早于 aclInit 开始
Failed to drvGetDevNum, ret=87, num=0        <- 设备计数调用失败
have device=0 / soc version=                 <- 下游结论
InitSocVersion: runtime errorCode is 507008
aclInit 返回 500000                          <- 最醒目但不是首错
```

两个易误读点：DrvGetApiVersion、DrvGetHostFreq 成功只说明驱动对宿主级查询通，不说明设备可计数；`ret=87, num=0` 是调用失败，不能读成枚举出 0 张卡（ret 非零时 num 的有效性未建立）。87 在驱动头文件里名为 RESOURCE_OCCUPIED，但既不指名资源也不指名进程，本例同卡进程表为空，据此换卡重试只重复同样的失败。

**第三步：按首错分型处理。**

**类型一：aclInit 为 0、aclrtSetDevice 报 507033。** 宿主 docker 的 Default Runtime 为 ascend 时，用 `-e ASCEND_VISIBLE_DEVICES=<n>` 起容器：运行时除设备节点外，还把约 11 项驱动用户态库（liburma.so.0、libummu.so.1、libnl-3.so.200 等）注入容器 /usr/lib64。手工 `--device` 只给节点不给库，TSD 建不了 UB 上下文，链路是 Init UB context failed → drvHdcSessionConnect → TsdOpen failed → device retain error；`--privileged` 实测同样失败，缺的是库不是权限。容器内还要把 /usr/lib64 追加进 LD_LIBRARY_PATH：镜像的 ld.so.cache 构建期生成，不认识运行时后来注入的库。

```bash
docker run -itd --name=<容器名> \
  -e ASCEND_VISIBLE_DEVICES=<已获准的物理卡号> \
  -v <CANN 安装目录>:<CANN 安装目录>:ro \
  -v /etc/ascend_install.info:/etc/ascend_install.info:ro \
  <镜像> bash
# 容器内：
export LD_LIBRARY_PATH=${LD_LIBRARY_PATH:-}:/usr/lib64
```

三个伴随坑：不整目录挂宿主 /usr/lib64，宿主与镜像 glibc 版本不一致时连 head、grep 都崩（symbol lookup error: libc.so.6: undefined symbol: __tunable_is_initialized, version GLIBC_PRIVATE）；镜像里 /etc/ascend_install.info 可能是 0 字节，source set_env.sh 在调用方 pipefail 下会静默杀掉 shell（退出码 1、零输出），挂宿主该文件解决；ASCEND_VISIBLE_DEVICES 只列已获准的物理卡，ASCEND_RT_VISIBLE_DEVICES 是应用层可见性开关，既不构成设备权限边界也不收回已授予的权限。

**类型二：aclInit 本身非零。** 读第二步的首错链，区分驱动可达与设备可计数。同一调用点在完全不传设备的容器里报 drvErr=4、有设备时报 87，错误码本身判断不了节点是否传入，直接在容器内 stat 节点。把宿主真实 npu-smi 只读挂进容器可恢复可观测性；它列出的三条候选原因（容器共享设备、打不开字符设备、取不到设备数）中只有设备计数一条被 runtime 日志印证，多租户宿主上共享设备条件天天成立，不构成归因。

伴生的独立缺件：镜像没有所用 uid 的 passwd/group 条目时，日志出现 `get uid and gid failed, uid=1000, strerr=Success` 一组看似失败的 ERROR（errno 实为 0）。把镜像自身的 /etc/passwd、/etc/group 各追加一行不可登录条目后只读挂回，可回退地修复；实测该修复清掉这三条 ATRACE 错误而不影响 drvErr。

**设备能不能用只能实测判定。** 反例：五个容器同时声明 davinci0-7 时，仍有容器成功打开并计算某张卡。映射重叠与失败只是同现事实，可用性以使用那一刻一次真实设备打开为准。

## 验证与边界

- 实测：950 宿主上的探测矩阵、首错链与注入清单（11 项逐项列出，注入的 liburma.so.0.0.3 为 264648 字节，与宿主同名文件 264576 字节不同，手绑宿主副本不等价于运行时注入）。
- 类型一的完整成功配方只有文字记录，未见工具级复核，按待验证线索使用；注入机制本身有注入清单实测支持。
- drvGetDevNum ret=87 的驱动层根因未定位；驱动重载、root 复位、容器重建等恢复手段均未验证。
- /dev/devmm_svm 缺失与 507033 的因果关系未追到机制层；该节点在部分驱动版本（26.2.0.b020）宿主上不存在，照抄含它的旧清单会失败。
- 错误码语义（507033、107001、507008、500000、87）在其他 CANN 版本与芯片上未实测。
- `ASCEND_RT_VISIBLE_DEVICES=4` 不能选中物理节点 /dev/davinci4：实测 is_available 变 False 且 aclInit 报 107001 Invalid device ID，逻辑设备号与物理节点号不映射。

## 来源与关联

- 来源：507033_container_ascend_runtime_device_injection.md（ops/ascendc/runbooks/runtime/），支持类型一的注入机制、配方与伴随坑；container_npu_init_first_error_is_driver_device_count_call.md（同目录），支持首错链、drvErr 判读与注入清单实测；is_available_true_507033_probe.md（ops/ascendc/runbooks/validations/），支持探测矩阵与 SKIP 处置。
- 同环境另一类进程级失败见 [fork 隔离约 35 例后驱动耗尽](acl-fork-isolation-driver-exhaustion.md)；msprof 场景的 507033 见 [msprof 在进程启动时绑定 NPU](profiler-binds-device-start.md)。
