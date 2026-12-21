---
type: Runbook
title: "ASCEND_CUSTOM_OPP_PATH 探针失效与双点冻结守卫"
description: "在 Ascend 950 容器内 Python Host 按活跃 .o ELF 哈希做能力门控与旧核自动回退时，给出两层闭环：按 os.pathsep 顺序记录高优先级空目录与兄弟 SoC 子路径的负探针及命中文件 (st_ino, st_mtime_ns, st_size) 以单步 os.stat 即时失效；并针对 CANN 9.2 libnnopbase.so 的配置与常驻内存双点冻结，以 os.getpid() 为键结合 /proc/self/maps 推断。"
tags:
  - task.debugging
  - task.optimization
  - topic.implementation.kernel_launch
  - topic.implementation.operator_registration
  - topic.performance.analysis
status: draft
sources: []
created_at: "2026-11-26T14:56:00Z"
updated_at: "2026-12-11T09:45:00Z"
platforms:
  - "950"
---

# ASCEND_CUSTOM_OPP_PATH 探针失效与双点冻结守卫

> **适用平台与版本**：Ascend 950（`ascend950` / `ascend910_95` / `arch35`）、CANN 9.1 / 9.2（`libnnopbase.so`）、Docker `overlay2` 容器内 PyTorch（`torch_npu`）自定义算子 Python Host 分发与设备 `.o` 能力门控场景。
>
> **来源说明（2026-11-26）**：多 vendor 搜索遮蔽、`overlay2` `os.stat` 探针耗时（`188–405 us` -> `14.13 us/call`）、以及基于 `LD_PRELOAD` `openat` 追踪的 23 组独立进程（覆盖 `T1/T2/T3`、零前置探针外部 TBE 预锁 `S1a..d`、`A:B -> A` 环境变量改写 `S2a..d` 与预装正控 `S0`）实测均来自 `Ascend 950` 硬件验证，因原始宿主工程暂无法匿名公开获取，本卡按治理规范以 `draft` 收录。

## 适用场景

- Python Host 包装层在下发自定义算子前，需根据当前生效的 AI Core 核函数二进制（`.o` ELF）是否在已验证 SHA-256 允许列表中做能力门控（命中新版核函数则下发零拷贝跨步视图与魔数 `0x42534E44`，命中旧版核函数则自动回退标准 `BNSD` 路径与 `metadata[0] = 0`）。
- 运行环境为预装了第三方 NPU 扩展包（如通过 `site-packages/*.pth` 自动前置 `fla_npu_transformer:`）的 Docker `overlay2` 容器，或存在多优先级目录 `ASCEND_CUSTOM_OPP_PATH=A:B`、双 SoC 子目录（`ascend950` 与 `ascend910_95`）、外部前置 TBE 算子（如 `npu_dynamic_mx_quant_with_dual_axis`）抢先初始化及进程内目录/环境变量变更。

## 五类核心陷阱与 CANN 9.2 装载顺序真相

1. **前置无关 vendor 遮蔽与 `overlay2` 热循环 `rglob / realpath` 阻塞**：
   运行期 `ASCEND_CUSTOM_OPP_PATH` 是以 `os.pathsep`（`:`）分隔的优先级列表；容器内 `.pth` 前置的 `fla_npu_transformer` 通常不含目标算子 `.o`，必须按左到右顺序定位**首个实际提供目标算子 `.o` 的 vendor**。在 Docker `overlay2` 上逐调用跑 `rglob`、`Path.resolve()` 或重读 `.o` 算哈希会带来 **`188–405 us/call`** 的主机侧 VFS 阻塞。
2. **仅缓存已存在 `.o` 漏掉 `missing -> present` 抢占（高优空目录 `A` 与同目录兄弟 SoC 子路径）**：
   设 `ASCEND_CUSTOM_OPP_PATH=A:B`，初始 `A` 为空而 `B` 含新核。若缓存只记录 `B` 命中文件的 `(st_ino, st_mtime_ns, st_size)`，后续向高优目录 `A` 或同目录原本缺失的兄弟 SoC 子路径（`ascend910_95 <-> ascend950`）发布另一份 `.o` 时，原文件 `os.stat` 未变会导致缓存漏失效。冷扫描必须对 `0..winner-1` 所有高优候选槽位及获胜 vendor 的**双 SoC 子路径**显式记录 `(cand_str, None)` 负探针。
3. **CANN 9.2 `libnnopbase.so` 进程级双点冻结（`T2` 配置冻结与 `T3` 常驻内存固定）**：
   `open / openat` 追踪证实同一进程内存在两处独立冻结边界：
   - **`T1`（`torch.npu.is_initialized() == False`）**：尚未初始化 NPU 时，`A:B` 下向 `A` 发布新核或旧核，首次启动时 `libnnopbase.so` 均真实打开 `A` 的 `.o`，支持双向切换（`True <-> False`）；
   - **`T2`（任意首个 `nnopbase` TBE 算子执行时）**：只要进程内运行过任意 `nnopbase` TBE 算子（如 `npu_dynamic_mx_quant_with_dual_axis`），`libnnopbase.so` 即一次性解析 `binary_info_config.json` 并将空目录 `A` 记为 `ENOENT`、将算子永久绑定至 `vendor_B`；
   - **`T3`（目标算子 Call #1 执行后）**：Call #1 打开一次 `.o` 后常驻 NPU 内存，后续 Call #2..N `new_opens = 0`。
4. **装载顺序边界 ①——零前置探针的外部 TBE 预锁（`0`-Probe Pre-Lock，`S1a..c`）**：
   若业务进程先直接调用外部 TBE 算子（此时产品模块甚至尚未导入、**执行过 `0` 次 Host 探针**，`A` 为空、`B` 为旧核），`libnnopbase.so` 已在底层将 `BinaryInfoConfig` 锁死在 `vendor_B`；随后外部脚本向 `A` 发布新核（甚至在首次进入产品入口前将 `ASCEND_CUSTOM_OPP_PATH` 从 `A:B` 改写为单目录 `A`）时，单纯在首次进入时读取磁盘会看到 `A=新核` 并误发新魔数，而 CANN Call #1 实际仍打开 `vendor_B` 旧核（导致 `dQ rel_l2 = 1.4720 ~ 1.4913` 损坏）！
   - **保守 Fail-Closed 零探针判据**：在进程已完成 NPU 初始化时，第一判据是内核不可伪造的 inode 状态变更时间戳 **`win_ctime_ns`**（对比 `os.stat("/proc/self").st_ctime_ns`）：只要高优获胜目录 `A` 的 `.o` 是在进程启动后才写入/变更（`win_ctime_ns >= proc_start_ns`），则**无论 `ASCEND_CUSTOM_OPP_PATH` 中是否仍保留低优目录 `B`（即使已被改写为单目录 `A`）、也无论 `A` 是否出现在 `/proc/self/maps` 中**，均无法证明 `libnnopbase.so` 常驻的就是这份新字节，必须直接 fail-closed 回退兼容布局（`0x0 + BNSD`）或要求重启进程。`/proc/self/maps` 的映射只证明该 vendor 的 Host 侧 `libcust_opmaster / libcust_opsproto` 已装载，不证明设备侧常驻 `.o` 的身份，所以它只用于**收紧**判定（已有其他 vendor 映射而 `A` 未映射时同样回退）。**`T1` 的预启动观测同样不能单独放行**：它只说明初始化前盘上是这份字节，若进程其实是在 `A:B` 下从 `B` 初始化、之后配置才改回 `A`，该观测会与磁盘逐字节一致却指向错误的常驻核，因此已初始化进程里它只用于否决。放行只剩两条路：进程启动前即已预装好的 `A=新核:B=旧核`（正控 `S0`，满足 `win_ctime_ns < proc_start_ns` 且 `A` 已映射，**且调用方以 `search_path_frozen_across_init=True` 显式保证初始化全过程搜索路径与产物未改写**），或由调用方传入运行期实际装载身份 `loaded_elf_sha`（如 `openat` 探针回读）。
5. **装载顺序边界 ②——`T2` 后改写 `os.environ["ASCEND_CUSTOM_OPP_PATH"]`（`"A:B" -> "A"`，`S2a..c`）**：
   在 `T2` 已锁死 `vendor_B` 后，即使 Python 代码将 `os.environ["ASCEND_CUSTOM_OPP_PATH"]` 从 `"A:B"` 改写为单目录 `"A"`，`libnnopbase.so` **依然不会重解析配置，Call #1 仍打开 `vendor_B` 旧核**！若冻结快照以环境变量字符串 `opp_raw` 为字典键，改为 `"A"` 时会新建第二份宽松快照而误放行魔数；因此 `T2` 与 `T3` 快照**必须严格以 `os.getpid()` 为键**（每个 OS 进程唯一锁存，且跨 `fork` 子进程天然隔离）。

## 两层完整标准实现（Layer A `probe_plan` + Layer B `PID` 级零探针预锁守卫）

```python
import hashlib
import os
import stat
from pathlib import Path
from typing import Optional
import torch

_KERNEL_REL_PATHS: tuple[str, ...] = (
    "op_impl/ai_core/tbe/kernel/ascend950/<op_snake>/<KernelName>.o",
    "op_impl/ai_core/tbe/kernel/ascend910_95/<op_snake>/<KernelName>.o",
)

def _get_proc_start_ctime_ns() -> int:
    try:
        return int(os.stat("/proc/self").st_ctime_ns)
    except OSError:
        return 0

_ELF_SHA_STAT_CACHE: dict[tuple[str, int, int, int], str] = {}
_OPP_RESOLUTION_CACHE: dict[
    tuple[str, frozenset[str]],
    tuple[bool, Optional[str], Optional[str], tuple[tuple[str, Optional[tuple[int, int, int]]], ...]],
] = {}
_PROC_START_CTIME_NS: tuple[int, int] = (os.getpid(), _get_proc_start_ctime_ns())
# 严格按 (os.getpid(), allowed_shas) 索引（绝不按 opp_raw 字符串索引），同时防止 "A:B" -> "A" 改写绕过已冻结快照与许可集收紧漏检
_LAST_PRE_INIT_OBS: dict[int, tuple[bool, Optional[str], Optional[str]]] = {}
_NPU_TBE_INIT_SNAPSHOT: dict[int, tuple[bool, Optional[str], Optional[str]]] = {}
_PROCESS_LAUNCHED_ELF: dict[int, tuple[bool, Optional[str], Optional[str]]] = {}


def _effective_allowed_shas(verified_shas: frozenset[str]) -> frozenset[str]:
    allow_raw = os.environ.get("CUSTOM_OP_ALLOW_SHAS", "")
    extra = {t.strip().lower() for t in allow_raw.replace(":", ",").split(",") if len(t.strip()) == 64}
    return frozenset(s.strip().lower() for s in verified_shas if s and s.strip()) | extra


def _proc_start_ns_for_pid(pid: int) -> int:
    global _PROC_START_CTIME_NS
    if _PROC_START_CTIME_NS[0] != pid:
        _PROC_START_CTIME_NS = (pid, _get_proc_start_ctime_ns())
    return _PROC_START_CTIME_NS[1]


def _probe_matches(cand_s: str, expected: Optional[tuple[int, int, int]]) -> bool:
    try:
        st = os.stat(cand_s)
    except OSError:
        return expected is None
    if not stat.S_ISREG(st.st_mode):
        return expected == (-1, -1, -1)
    return (
        expected is not None
        and st.st_ino == expected[0]
        and st.st_mtime_ns == expected[1]
        and st.st_size == expected[2]
    )


def _cached_file_sha256(path: Path, st: os.stat_result) -> tuple[str, str]:
    resolved_str = str(path.resolve(strict=True))
    key = (resolved_str, int(st.st_ino), int(st.st_mtime_ns), int(st.st_size))
    digest = _ELF_SHA_STAT_CACHE.get(key)
    if digest is None:
        digest = hashlib.sha256(Path(resolved_str).read_bytes()).hexdigest()
        if len(_ELF_SHA_STAT_CACHE) >= 64:
            _ELF_SHA_STAT_CACHE.clear()
        _ELF_SHA_STAT_CACHE[key] = digest
    return resolved_str, digest


def _is_npu_initialized() -> bool:
    if not hasattr(torch, "npu"):
        return False
    try:
        return bool(torch.npu.is_initialized())
    except Exception:
        return False


def _mapped_opp_vendor_roots() -> set[str]:
    roots: set[str] = set()
    try:
        with open("/proc/self/maps", "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if "libcust_opmaster" not in line and "libcust_opsproto" not in line:
                    continue
                parts = line.split(None, 5)
                if len(parts) < 6:
                    continue
                mapped_p = parts[5].strip()
                for marker in ("/op_impl/ai_core/tbe/op_tiling/", "/op_proto/"):
                    idx = mapped_p.find(marker)
                    if idx > 0:
                        roots.add(str(Path(mapped_p[:idx]).resolve()))
                        break
    except OSError:
        pass
    return roots


# Layer A：完整覆盖 missing <-> present、兄弟 SoC 子路径与软链重指的磁盘解析器
def active_disk_kernel_capability(
    verified_shas: frozenset[str],
    *,
    _record_pre_init: bool = True,
) -> tuple[bool, Optional[str], Optional[str]]:
    # 注：`search_path_frozen_across_init` 这项显式前提属于 **T2 快照推断**（见
    # `_infer_process_tbe_init_snapshot`），本函数只做磁盘侧候选选取，不在此判定。
    pid = os.getpid()
    allowed = _effective_allowed_shas(verified_shas)
    opp_raw = os.environ.get("ASCEND_CUSTOM_OPP_PATH", "")
    if not opp_raw.strip() or not allowed:
        res = (False, None, None)
        if _record_pre_init and pid not in _NPU_TBE_INIT_SNAPSHOT and not _is_npu_initialized():
            _LAST_PRE_INIT_OBS[pid] = res
        return res

    # 将完整许可集 allowed 纳入缓存键，避免 verified_shas 收紧/清空后热缓存误沿用旧 True
    cache_key = (opp_raw, allowed)
    cached = _OPP_RESOLUTION_CACHE.get(cache_key)
    if cached is not None:
        all_ok, rep_path, rep_sha, probe_sigs = cached
        if probe_sigs and all(_probe_matches(c, exp) for c, exp in probe_sigs):
            res = (all_ok and (rep_sha in allowed), rep_path, rep_sha)
            if _record_pre_init and pid not in _NPU_TBE_INIT_SNAPSHOT and not _is_npu_initialized():
                _LAST_PRE_INIT_OBS[pid] = res
            return res

    probe_plan: list[tuple[str, Optional[tuple[int, int, int]]]] = []
    found: list[tuple[str, str]] = []
    for entry in opp_raw.split(os.pathsep):
        vstr = entry.strip()
        if not vstr:
            continue
        vroot = Path(vstr)
        for rel in _KERNEL_REL_PATHS:
            cand = vroot / rel
            cand_s = str(cand)
            try:
                st = os.stat(cand_s)
            except (FileNotFoundError, NotADirectoryError):
                probe_plan.append((cand_s, None))  # 记录负探针，捕获 missing -> present
                continue
            except OSError:
                return False, cand_s, None
            if not stat.S_ISREG(st.st_mode):
                probe_plan.append((cand_s, (-1, -1, -1)))
                continue
            resolved_s, sha = _cached_file_sha256(cand, st)
            probe_plan.append((cand_s, (int(st.st_ino), int(st.st_mtime_ns), int(st.st_size))))
            found.append((resolved_s, sha))
        if found:
            break

    if not found:
        _OPP_RESOLUTION_CACHE[cache_key] = (False, None, None, tuple(probe_plan))
        res = (False, None, None)
    else:
        all_ok = all(sha in allowed for _, sha in found)
        rep_p, rep_s = found[0] if all_ok else next(((p, s) for p, s in found if s not in allowed), found[0])
        _OPP_RESOLUTION_CACHE[cache_key] = (all_ok, rep_p, rep_s, tuple(probe_plan))
        res = (all_ok, rep_p, rep_s)

    if _record_pre_init and pid not in _NPU_TBE_INIT_SNAPSHOT and not _is_npu_initialized():
        _LAST_PRE_INIT_OBS[pid] = res
    return res


# Layer B：PID 级快照 + 零前置探针外部 TBE 预锁保守推断（/proc/self/maps + st_ctime_ns >= proc_start_ns）
def _infer_process_tbe_init_snapshot(
    pid: int,
    verified_shas: frozenset[str],
    disk_info: tuple[bool, Optional[str], Optional[str]],
    *,
    search_path_frozen_across_init: bool = False,
) -> tuple[bool, Optional[str], Optional[str]]:
    allowed = _effective_allowed_shas(verified_shas)
    if not disk_info[0] or not allowed or disk_info[2] not in allowed:
        return (False, disk_info[1], disk_info[2])
    pre_obs = _LAST_PRE_INIT_OBS.get(pid)
    if pre_obs is not None and not (pre_obs[0] and pre_obs[2] in allowed):
        return (False, pre_obs[1] or disk_info[1], pre_obs[2] or disk_info[2])
    # T1 的预启动磁盘观测只证明"初始化前盘上是这份字节"，不证明 libnnopbase.so 绑定的就是它：
    # 若进程仍在 A:B 下从 B 完成初始化、之后配置才被改回 A，pre_obs 会与当前磁盘逐字节一致，
    # 却指向错误的常驻核。所以已初始化进程里 T1 观测只能用来否决，不能单独放行，
    # 继续走下面 /proc/self/maps + st_ctime_ns 的保守判据。

    vendors: list[tuple[bool, str, str, int, str]] = []
    for entry in os.environ.get("ASCEND_CUSTOM_OPP_PATH", "").split(os.pathsep):
        vstr = entry.strip()
        if not vstr:
            continue
        vroot = Path(vstr)
        v_found, max_ctime = [], 0
        for rel in _KERNEL_REL_PATHS:
            cand = vroot / rel
            try:
                st = os.stat(str(cand))
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                res_s, sha = _cached_file_sha256(cand, st)
                v_found.append((res_s, sha))
                max_ctime = max(max_ctime, int(st.st_ctime_ns))
        if v_found:
            v_ok = all(s in allowed for _, s in v_found)
            rep_p, rep_s = v_found[0] if v_ok else next(((p, s) for p, s in v_found if s not in allowed), v_found[0])
            vendors.append((v_ok, rep_p, rep_s, max_ctime, str(vroot.resolve())))

    if not vendors or not vendors[0][0]:
        return (False, vendors[0][1], vendors[0][2]) if vendors else (False, None, None)

    win_ok, win_path, win_sha, win_ctime_ns, win_root = vendors[0]
    # 1) 无论 win_root 是否已出现在 /proc/self/maps，只要进程已完成 NPU 初始化且无 T1 观测记录、
    #    而当前获胜 .o 是在进程启动后才写入/替换的（win_ctime_ns >= proc_start_ns，或无法取得启动时间），
    #    都无法排除同一 vendor 目录内热替换 .o 或外部 TBE/T3 仍驻留旧 ELF 的可能——必须 fail-closed 回退或要求重启！
    proc_start_ns = _proc_start_ns_for_pid(pid)
    if proc_start_ns <= 0 or win_ctime_ns >= proc_start_ns:
        return False, win_path, win_sha

    # 2) 仅对进程启动前即已存在（win_ctime_ns < proc_start_ns）的预装 .o，再用 /proc/self/maps 做额外一致性收紧：
    #    只要 win_root 未出现在已映射 vendor 集合中（含该集合为空的未测情形），一律 fail-closed 回退，
    #    绝不以目录映射绕过 ctime 检查。
    # 本函数只在 `_is_npu_initialized()` 为真时被调用（见下方 T2 调用点），所以「观测不到任何 vendor
    #    映射」是未测状态而不是安全状态。此处不能写成 `if mapped_roots and ...`：空集会让整道门短路放行。
    #    已复现的反例：进程已初始化、启动前盘上即有 A 的新版 .o 且 SHA 在许可集内、
    #    ASCEND_CUSTOM_OPP_PATH=A，但 _mapped_opp_vendor_roots() 返回空集且无运行期装载哈希时，
    #    旧写法返回 (True, ...)；若进程实际从 B 装载旧版内核，就会按新版布局把数据交给
    #    未经确认支持该布局的设备内核，与本卡 T3 入口「缺实际装载身份且已初始化一律回退」相矛盾。
    mapped_roots = _mapped_opp_vendor_roots()
    if win_root not in mapped_roots:
        return False, win_path, win_sha

    # 3) /proc/self/maps 只证明这些 Host 侧 vendor 目录在本进程内被 open 过，不能证明当前设备端
    #    目标核来自哪一个：A 与 B 同时出现在 maps 时，「从 B 初始化、运行中把路径切成 A」与
    #    「一直用 A」这两种历史给出完全相同的 maps。因此预装放行必须有一份【初始化前】的
    #    身份记录作显式前提，而不是只靠 maps + ctime：
    #      - `_LAST_PRE_INIT_OBS[pid]` 由 `_record_pre_init` 在 `not _is_npu_initialized()` 时写入，
    #        记录初始化前搜索路径下获胜 .o 的 (路径, sha)；
    #      - 该记录缺失（调用方未在初始化前走过本入口），或其路径/sha 与当前获胜者不一致
    #        （运行中改过 ASCEND_CUSTOM_OPP_PATH 或热替换过文件），都不能确认冻结身份 ⇒ 回退。
    #    已复现的负控：进程已初始化、A 的新版 .o 启动前即存在且在许可集、当前路径已切成 A、
    #    maps 同时含 A 与 B、无 loaded_elf_sha —— 旧写法返回 True，补上本前提后返回 False。
    #    这种情形只能由调用方提供运行期实际装载身份（T3 的 loaded_elf_sha）或重启进程来解决。
    pre_frozen = _LAST_PRE_INIT_OBS.get(pid)
    if pre_frozen is None or pre_frozen[1] != win_path or pre_frozen[2] != win_sha:
        return False, win_path, win_sha
    # 4) 【评审 S4】`pre_frozen` 匹配是**必要而非充分**条件：它只证明 A 在 T1 与 T2 两个时点
    #    磁盘字节一致，**不证明初始化当时搜索到的就是 A**。已复现的反例时序：
    #      T1 在 A 下观测到允许的路径与 SHA → 进程把路径改为 B 并完成初始化 → 再改回 A → T2。
    #    此时 `_LAST_PRE_INIT_OBS[pid]` 存在且与当前获胜者逐字段相等，`maps` 同时含 A 与 B，
    #    `win_ctime_ns < proc_start_ns` 也成立 —— 前三道门全过，而设备端常驻核其实来自 B。
    #    守卫在进程内**没有任何可观测量**能区分这段历史（maps 对两种历史完全相同），
    #    因此"初始化全过程搜索路径与产物固定"必须由调用方显式声明，不能由守卫推断。
    if not search_path_frozen_across_init:
        return False, win_path, win_sha
    return True, win_path, win_sha


def record_kernel_launch_capability(
    verified_shas: frozenset[str],
    *,
    loaded_elf_path: Optional[str] = None,
    loaded_elf_sha: Optional[str] = None,
    device: Optional[torch.device] = None,
) -> tuple[bool, Optional[str], Optional[str]]:
    """T3 写入口：仅锁存由运行期实际装载身份确认（如 openat 探针或 T1 预启动锁存）的 ELF 哈希；
    禁止将仅凭盘上文件/目录映射推断的未知身份锁存为 True——若缺失实际装载身份且进程已初始化，一律锁存 False 回退兼容布局或要求重启。"""
    allowed = _effective_allowed_shas(verified_shas)
    pid = os.getpid()
    if loaded_elf_sha is not None:
        norm_sha = loaded_elf_sha.strip().lower()
        cap = (norm_sha in allowed, loaded_elf_path, norm_sha)
    else:
        # 无实际装载身份时，只有仍处于 T1 窗口（NPU 尚未初始化、冻结还没发生）才可按磁盘观测放行。
        # 一旦进程已初始化，"T1 观测与当前磁盘一致"只证明两次看到同样的字节，不证明 runtime 绑定的是它
        # （T1 到首次装载之间可能已由其他 vendor 抢先绑定），一律 fail-closed 回退兼容布局或要求重启。
        disk_info = active_disk_kernel_capability(verified_shas, _record_pre_init=False)
        if not _is_npu_initialized() and disk_info[0] and disk_info[2] in allowed:
            cap = (True, disk_info[1], disk_info[2])
        else:
            cap = (False, disk_info[1], disk_info[2])
    if device is None or device.type == "npu":
        _PROCESS_LAUNCHED_ELF.setdefault(pid, cap)
    return cap


def effective_kernel_capability_for_launch(
    verified_shas: frozenset[str],
    *,
    device: Optional[torch.device] = None,
    search_path_frozen_across_init: bool = False,
) -> tuple[bool, Optional[str], Optional[str]]:
    allowed = _effective_allowed_shas(verified_shas)
    disk_info = active_disk_kernel_capability(verified_shas, _record_pre_init=False)
    if not allowed:
        return (False, disk_info[1], disk_info[2])
    if device is None or device.type == "npu":
        pid = os.getpid()
        latched = _PROCESS_LAUNCHED_ELF.get(pid)
        if latched is not None:                  # T3：首调已常驻 NPU 内存，仍须复核许可集
            if not latched[0] or latched[2] not in allowed:
                return (False, latched[1], latched[2])
            return latched if (disk_info[0] and disk_info[2] in allowed) else (False, disk_info[1], disk_info[2])
        if _is_npu_initialized():                # T2：按 PID 锁存，免疫 "A:B" -> "A" 环境串改写
            snap = _NPU_TBE_INIT_SNAPSHOT.get(pid)
            if snap is None:
                snap = _infer_process_tbe_init_snapshot(
                    pid,
                    verified_shas,
                    disk_info,
                    search_path_frozen_across_init=search_path_frozen_across_init,
                )
                _NPU_TBE_INIT_SNAPSHOT[pid] = snap
            if not snap[0] or snap[2] not in allowed:
                return (False, snap[1], snap[2])
        else:
            _LAST_PRE_INIT_OBS[pid] = disk_info  # T1：尚未初始化，记录预启动观测并允许双向切换
    return (disk_info[0] and disk_info[2] in allowed, disk_info[1], disk_info[2])
```

## 验证信号

- **Layer A 探针开销与零清缓存失效**：在包含 4 段路径（`fla_npu_transformer + 空目录 A + 新核目录 B + 旧核目录 C`）的 Docker `overlay2` 容器内，完整 `probe_plan` 热循环校验仅需 **`~14.13 us/call`**（远低于无缓存 `rglob/resolve` 的 `188–405 us/call`），对 `A` `missing <-> present`、兄弟 SoC `ascend950 <-> ascend910_95` `missing <-> present`、覆盖与软链改指实现 **100% 即时失效**（来源平台：Ascend 950；证据等级：artifact_verified）。
- **Layer B 零前置探针外部 TBE 预锁（`S1a..d` vs `S0`）与 `PID` 级快照防 `"A:B" -> "A"` 绕过（`S2a..d`）**：跨 23 个独立进程配 `LD_PRELOAD` `openat` 追踪实测——① 外部 `nnopbase` TBE 算子先锁旧核 `B`、在 `0` 次前置产品探针下向 `A` 发布新核（`S1a..c`），或记录旧核 `B` 后把 `ASCEND_CUSTOM_OPP_PATH` 从 `"A:B"` 改为 `"A"`（`S2a..c`），`libnnopbase.so` 在 Call #1 均仍打开 `vendor_B` 旧核，守卫通过 `st_ctime_ns >= proc_start_ctime_ns`、`/proc/self/maps` 与 `os.getpid()` 快照键精准回退 `metadata[0] = 0x00000000` + `BNSD`（阻断未门控时 `dQ rel_l2 = 1.4720 ~ 1.4913` 的静默损坏，误差 `<= 1` BF16 ULP）；② 进程启动前已预装的 `A=新核:B=旧核` 在同样外部 TBE 先行且 `0` 次前置探针下（正控 `S0`）真实打开 `vendor_A` 新核并正常启用 `0x42534E44` + `BSND`（来源平台：Ascend 950；证据等级：artifact_verified）。
  ⚠️ **`S0` 的这次实测取自当时的守卫版本，描述的是原行为。** 本卡现已把「初始化全过程搜索路径与
  产物固定」提升为**调用方必须显式声明**的放行前提（`search_path_frozen_across_init`，默认 `False`），
  所以**当前守卫在同一场景下若调用方未声明该保证，会保守回退兼容布局**，不再按 `S0` 的实测结果放行。
  该前提成立时行为与 `S0` 一致；此处不回填改写旧实测，只标明它与当前代码的差别（见下 `S4`）。

- **`S3`（评审提出的负控，代码级反例已构造，硬件未实测 ⇒ `UNMEASURED`）**：进程已完成 NPU 初始化，
  `A` 的新版 `.o` 在进程启动前即存在且 SHA 在许可集内，`ASCEND_CUSTOM_OPP_PATH` 在运行中由 `B`
  切为 `A`，`/proc/self/maps` 同时含 `A` 与 `B` 两个 vendor 目录，且调用方未提供 `loaded_elf_sha`。
  `maps` 在「自始用 A」与「从 B 初始化后改路径」两种历史下完全相同，因此它不能确认当前设备端
  目标核的来源。本卡 Layer B 现要求预装放行必须有初始化前的身份记录（`_LAST_PRE_INIT_OBS[pid]`
  的路径与 SHA 均等于当前获胜者）作显式前提，该场景下记录缺失或不一致，守卫应回退。
  **期望结果**：`(False, win_path, win_sha)`，由调用方提供运行期实际装载身份或重启进程解决。
  本条尚无同设备 `openat` 追踪证据，未计入上面 `artifact_verified` 的控制集。
- **`S4`（评审第二轮提出的负控，代码级反例已构造，硬件未实测 ⇒ `UNMEASURED`）**：与 `S3` 的区别是
  **初始化前的身份记录存在且与当前获胜者逐字段相等**。时序为 `T1` 在 `A` 下观测到允许的路径与 SHA
  → 进程把 `ASCEND_CUSTOM_OPP_PATH` 改为 `B` 并完成 NPU 初始化 → 再改回 `A` → `T2` 查询；此时
  `/proc/self/maps` 同时含 `A` 与 `B`，`win_ctime_ns < proc_start_ns` 成立，`_LAST_PRE_INIT_OBS[pid]`
  存在且路径/SHA 均等于当前获胜者，调用方未提供 `loaded_elf_sha`。
  **两次 `A` 的路径与 SHA 相同只说明两个时点的磁盘结果一致，不能确认初始化当时搜索到的是 `A`**
  —— 设备端常驻核其实来自 `B`，而 `maps` 对「自始用 A」与「A 观测 → B 初始化 → 改回 A」两种历史
  完全相同，守卫在进程内没有任何可观测量能区分。因此本轮把该保证改为**调用方显式声明**：
  `search_path_frozen_across_init` 默认 `False`，未声明即回退。
  **期望结果**：未声明时 `(False, win_path, win_sha)`；声明为 `True` 时放行，且该声明的正确性由调用方承担。
  本条同样无同设备 `openat` 追踪证据，未计入 `artifact_verified` 控制集。
  **代码级验证方式（可复现）**：把本卡 `python` 代码块原样 `exec`（`torch` 打桩），在**子进程**中跑——
  vendor 目录与 `.o` 必须在子进程启动**之前**创建，否则 `win_ctime_ns >= proc_start_ns`
  会在第 1 道门就回退，正控根本不可达。该夹具下五个场景实测：
  `S4` 未声明 `False` / `S4` 声明 `True` 则 `True` / 预装正控声明 `True` 则 `True` /
  无预装记录 `False` / `maps` 空集 `False`，**5/5 与本节描述一致，且正控可达**（证明该门既能放行也能拒绝）。

## 失效边界

0. **原地等长覆盖且保留 mtime 不在保证范围内**：缓存签名是 `(st_ino, st_mtime_ns, st_size)`，
   若对同一 inode 做**长度相同、且恢复原 `mtime` 的原地覆盖**（例如带 `--preserve=timestamps` 的就地写），
   三个分量都不变，缓存会继续返回旧哈希。因此文件更新必须使用**原子替换**（写临时文件后 `rename`，
   使 `st_ino` 改变），或自行保证签名发生变化；保留时间戳的原地覆盖不在当前失效检测的保证范围内。

1. **进程启动后原地动态升级算子不支持热激活**：一旦进程内执行过任何 `nnopbase` TBE 算子（`T2`）或目标算子首调（`T3`），CANN Runtime 已在进程生命周期内冻结 `binary_info_config.json` 或常驻 `.o`；守卫的设计目标是**保证双向热变更时 100% 数值安全（零错位回退 `BNSD`）**，真正切换到新版设备内核必须重启进程。
2. **已初始化进程里没有实际装载身份时只能回退**：`T2 / T3` 的放行要么来自进程启动前就位的预装（`win_ctime_ns < proc_start_ns` 且该 vendor 已映射），要么来自调用方传入的运行期实际装载身份 `loaded_elf_sha`。磁盘字节、目录映射与 `T1` 预启动观测都不是装载身份：三者都可能在 `T1` 与首次装载之间被另一个 vendor 抢先绑定而失真，此时守卫只会回退兼容布局（`0x0 + BNSD`）或要求重启，不会放行新布局。
3. **默认 `$ASCEND_OPP_PATH/vendors/config.ini` 路径范围**：当 `ASCEND_CUSTOM_OPP_PATH` 未设置而算子通过系统 `vendors/` 安装时，上述函数保守返回 `(False, None, None)` 走标准兼容路径；若需支持空环境变量探测，应按 `vendors/config.ini` 的 `load_priority` 顺序扩展同一套 `probe_plan` 与 `st_ctime_ns` 检查。
4. **缓存键建议补齐为 POSIX 四元组**：上文实现用 `(st_ino, st_mtime_ns, st_size)` 判失效，而 POSIX 下文件身份是 `(st_dev, st_ino)`——`st_ino` 只在单一设备内唯一。实际 `ASCEND_CUSTOM_OPP_PATH` 常把容器内 overlay 路径与宿主 bind mount（如 `/data/...`、`/work/...`）**混挂在同一条路径表**里，此时不同挂载点有不同 `st_dev`；overlayfs copy-up 在 lower/upper 间切换也可能变更设备号。补 `st_dev` 零成本，建议新实现用 `(st_dev, st_ino, st_mtime_ns, st_size)`。（跨双挂载的碰撞本卡**未实测**，此条按加固建议记录，不是已观测缺陷。）
5. **保存原始入口路径 `cand_s` 而非 `realpath` 的必要性**：`probe_plan` 必须对未解引用路径 `cand_s` 调用 `os.stat(cand_s)`，确保软链改指新目标时 `st_ino / st_mtime_ns` 立即失配失效。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`ASCEND_CUSTOM_OPP_PATH colon search order`、`fla_npu .pth prepend ASCEND_CUSTOM_OPP_PATH`、`Docker overlay2 Path.resolve rglob stat stall`、`missing to present probe_plan sibling SoC ascend910_95`、`libnnopbase.so binary_info_config.json freeze T2 T3`、`os.getpid snapshot st_ctime_ns proc_start zero-probe pre-lock`

## 相关知识

- 内置知识卡 `ops/ascendc/runbooks/compilation/readonly_cann_opp_install_redirect`：安装期 `.run` 脚本要求单目录，注意与运行期 `ASCEND_CUSTOM_OPP_PATH` 支持冒号分隔搜索列表的阶段差异区分。
- 内置知识卡 `ops/ascendc/runbooks/compilation/561103_vendor_load_priority_not_registered`、`ops/ascendc/runbooks/compilation/vendor_kernel_config_misplaced_builtin_silently_wins` 与 `ops/ascendc/runbooks/runtime/multi_vendor_ld_path_wrong_lib`：`vendors/config.ini` 优先级、`binary_info_config.json` 放置位置与多 vendor 动态库绑定规则。
- [Ascend 950 BSND 跨步 ND2NZ 扇区拐点与 GQA 波次门控](../../../ops/ascendc/runbooks/performance/bsnd_direct_stride_nd2nz_512b_l2_sector_and_gqa_wave_gate_950.md)：与本卡能力门控联合构成完整锁步分发的几何形状条件（`N_kv >= 8` 且 `512 B` 扇区对齐）。
