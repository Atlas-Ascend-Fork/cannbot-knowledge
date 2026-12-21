---
type: Runbook
title: "Ascend 950 SIMD_VF 超 16K 指令静默丢段致 507035"
description: "在 Ascend 950（dav-c310）混合编程内核中，当重度 #pragma unroll 或模板展开使单个 __vf__ 核函数超过 16,384 条 32-bit 指令（64 KB）时，bisheng 编译仍返回 rc=0 但静默省略 SIMD_VF .text 段，运行期触发 507035（ACL_ERROR_RT_VECTOR_CORE_EXCEPTION）；给出反汇编字数与零栈溢出构建门禁及有界循环重构方案。"
tags:
  - task.debugging
  - topic.compilation
  - topic.programming_model.execution_model.simd
  - topic.implementation.error_handling
status: draft
sources: []
created_at: "2026-11-26T10:00:00Z"
updated_at: "2026-12-04T08:19:00Z"
platforms:
  - "950"
aliases:
- "507035"
- ACL_ERROR_RT_VECTOR_CORE_EXCEPTION
---

# Ascend 950 SIMD_VF 超 16K 指令静默丢段致 507035

> **适用平台与版本**：Ascend 950（`dav-c310` / `arch35`）、CANN 9.2 `bisheng` 编译器；针对使用 `__vf__` / `SIMD_VF` 矢量微核的算子工程。
>
> **来源说明（2026-11-26）**：指令上限阈值、反汇编现象与构建门禁来自 `Ascend 950` 算子编译与上板实测，因原始构建产物暂无法匿名公开获取，本卡按治理规范以 `draft` 收录。

## 适用场景

- **工程形态**：在 `Ascend 950`（`dav-c310`）上编写复杂融合矢量路径（如注意力反向在线 Softmax 梯度、双轴动态块量化、多缓冲行归约组合在一个 `__vf__` 内核中）。
- **典型诱因**：为消除循环开销而对多遍矢量循环叠加完全编译期展开（`#pragma unroll` 或多层递归模板展开），使单个 `SIMD_VF` 函数指令体积膨胀逼近或超过 `64 KB`。

## 触发症状与根因机制

1. **构建期假阳性（`rc = 0`）**：调用 `bisheng` 编译目标算子时，编译器与链接器均正常返回退出码 **`0`**，无编译错误阻断构建流水线。
2. **运行期陷阱（`507035`）**：算子首次下发上板即触发 Runtime 异常 **`507035`**（`ACL_ERROR_RT_VECTOR_CORE_EXCEPTION`，Vector Core 非法指令或执行异常）。
3. **硬件与工具链根因**：`dav-c310` 架构单个 `SIMD_VF` 微核受限于 **16,384 条 32-bit 指令字（即 `65,536 B = 64 KB`）** 的指令存储上限。当单个 `__vf__` 核函数展开后超出 `16,384` 字时，对应版本的后端在生成设备子 ELF 时会**静默省略（omit）超限的 `SIMD_VF` `.text` 指令体**，导致运行期跳转到空/非法指令区触发 `507035`。

## 编译产物审计门禁与修复步骤

### 1. 增加离线 `.o` / 子 ELF 硬门禁（零 NPU 可静态拦截）

在每次构建后、上板运行前，使用 `llvm-objdump` 对提取出的 AIV/VF 设备子 ELF 执行两项静态核查：

```bash
# 1) 检查目标 __vf__ 符号是否存在于 .text 且 32-bit 指令条数严格 < 16384（64 KB）
set -eo pipefail  # pipefail 让 llvm-objdump 的失败不被下游 awk/grep 的成功退出码掩盖；
                  # -e 是必须的：只有 pipefail 时 awk 的 exit 2/3 仅改变该管道的退出码，
                  # 脚本仍会继续往下跑，最终 rc 取最后一条命令 => 打印了 FAIL 却返回 0。
VF_PAT='__vf__'   # 目标 VF 符号的匹配串，由构建侧给出，不从产物反推

# 1) 对【每一个】匹配到的 __vf__ 符号逐一统计并逐一判限。
#    真实 .o 常含多个 __vf__；只在 END 检查最后一个会漏掉前面超限的那个。
llvm-objdump -d --section=.text kernel_aiv.o | awk -v want="$VF_PAT" -v lim=16384 '
  function flush() {
    # 零指令体与超限都要判失败：符号头与 FDE 都在、反汇编里却没有任何指令，正是本卡所述的
  # 静默截断形态，只判 cnt >= lim 会让它以 inst_words=0 通过。两种失败分别计数、分别报错。
  if (insym) { printf "target_sym=%s inst_words=%d\n", sym, cnt
               if (cnt == 0)   empty = 1
               if (cnt >= lim) bad = 1 }
  }
  /<.*>:$/ { flush(); insym = ($0 ~ want); if (insym) { sym = $0; cnt = 0; seen = 1 } ; next }
  insym && /^[[:space:]]*[0-9a-f]+:/ { cnt++ }
  END {
    flush()
    if (!seen) { print "FAIL target_symbol_absent"; exit 2 }
    if (empty) { print "FAIL target_symbol_empty_text"; exit 8 }
  if (bad)   { print "FAIL inst_words_over_hard_limit"; exit 3 }
  }
'

# 2) 栈帧偏移必须按【地址区间】匹配，不能按符号名：
#    实测 llvm-objdump --dwarf=frames 的 FDE 行形如 `FDE cie=... pc=0003dd00...00068934`，
#    **不含符号名**，按符号名过滤会永远取不到记录 => 静默零输出的假通过。
#    可移植性两条实测约束：CANN ccec_compiler/bin 只提供 llvm-objdump/objcopy/ar/strip，
#    **不提供 llvm-nm**；Ubuntu/昇腾容器默认 /usr/bin/awk 是 mawk，**没有 strtonum**。
#    故这一步只用 llvm-objdump + python3，且不落临时文件（避免并发撞名）。
python3 - kernel_aiv.o "$VF_PAT" <<'PY'
import re, subprocess, sys
OBJ, VF_PAT = sys.argv[1], sys.argv[2]

def run(*args):
    p = subprocess.run(["llvm-objdump", *args, OBJ], capture_output=True, text=True)
    if p.returncode != 0:
        print("FAIL objdump_failed: " + " ".join(args)); sys.exit(6)
    return p.stdout

# 符号表行形如：`000000000003dd00 g     F .text  000000000002ac34 <sym>`
ranges = []
for line in run("-t").splitlines():
    if "F .text" not in line or VF_PAT not in line:
        continue
    m = re.match(r"\s*([0-9a-fA-F]+)\s+\S+\s+F\s+\.text\s+([0-9a-fA-F]+)\s+(\S+)", line)
    if m:
        lo = int(m.group(1), 16)
        ranges.append((lo, lo + int(m.group(2), 16), m.group(3)))
if not ranges:
    print("FAIL no_target_symbol_in_symtab"); sys.exit(4)

# 逐符号记账：全局 matched 一旦被任一符号置真，就会让其余符号缺 FDE 也通过
# （与本卡上面 awk 段「只在 END 检查最后一个会漏掉前面超限的那个」是同一个错）。
covered = {name: False for _, _, name in ranges}
printed = inrange = False
for line in run("--dwarf=frames").splitlines():
    if "FDE" in line:
        inrange = False
        m = re.search(r"pc=([0-9a-fA-F]+)", line)
        if m:
            pc = int(m.group(1), 16)
            for lo, hi, name in ranges:
                if lo <= pc < hi:
                    inrange = True
                    covered[name] = True
                    print("target_sym=%s pc=0x%x in [0x%x,0x%x)" % (name, pc, lo, hi))
    elif inrange and "DW_CFA_def_cfa_offset" in line:
        print(line.strip()); printed = True
missing = sorted(n for n, ok in covered.items() if not ok)
if missing:
    print("FAIL no_FDE_in_target_pc_range symbols=%s" % ",".join(missing)); sys.exit(5)
if not printed:
    print("target_cfa_offset=0")
PY

# 3) 向量寄存器溢出（`VSST` 矢量栈存 / `VSLD` 矢量栈取）计数：
#    必须区分【工具失败】与【零命中】，不能用 || true 把两者压平（grep -c 零命中退出码为 1）。
#    词边界 \b 是必须的：裸子串 VSST 会把无溢出的块写 VSSTB 也算成溢出。
if ! dis=$(llvm-objdump -d kernel_aiv.o); then
  echo "FAIL objdump_failed"; exit 6
fi
spills=$(printf '%s' "$dis" | grep -Ec "\b(VSST|VSLD)\b") || spills=0
echo "true_register_spills=$spills"
[ "$spills" -eq 0 ] || { echo "FAIL register_spill_detected"; exit 7; }
```

判定准则：
- 若目标 `SIMD_VF` 符号在 `.text` 中缺失（指令数为 `0`）或逼近/超过 **`16,384`** 字，立即判定构建不合格；
- 同时核对 `VF r232 = 0 B` 且 `VSST = 0, VSLD = 0`，防止缩减展开或引入局部数组时意外产生向量栈溢出。

### 2. 用有界运行期循环或分阶段子过程替代全量编译期展开

保留最内层计算密集短循环的有限展开，将外层 Tile 行块遍历或多阶段转换改为运行期计数器循环：

```cpp
// 反例（Before）：多层全量 #pragma unroll 叠加，单 __vf__ 膨胀超 16,384 条指令，.text 被静默丢弃
#pragma unroll
for (int sub_tile = 0; sub_tile < 8; ++sub_tile) {
    #pragma unroll
    for (int grp = 0; grp < 4; ++grp) {
        FusedSoftmaxGradAndDualAxisMxQuantStep<sub_tile, grp>(...);
    }
}

// 正例（After）：外层改为有界运行期循环（#pragma unroll 1），仅内层微步保持紧凑展开
#pragma unroll 1
for (int sub_tile = 0; sub_tile < 8; ++sub_tile) {
    FusedSoftmaxGradPhase(sub_tile, ...);
    DualAxisMxQuantPhase(sub_tile, ...);
}
```

## 验证信号

- 超限候选在 `bisheng` 编译返回 `rc=0` 时，设备子 ELF 反汇编显示对应 `SIMD_VF` `.text` 主体缺失，上板即报 `507035`（`ACL_ERROR_RT_VECTOR_CORE_EXCEPTION`）（来源平台：Ascend 950；证据等级：tool_observed）。
- 将外层多遍微核改为有界运行期循环后，单核 `SIMD_VF` 指令字数稳定收敛至 **`14,922–15,114` 字**（低于 `16,384` 字上限且保留约 `8%` 安全裕量），同时满足 `.debug_frame` `VF r232 = 0 B`、`VSST=0, VSLD=0`，上板运行 `507035` 完全消除且精度/性能达标（来源平台：Ascend 950；证据等级：artifact_verified）。

## 失效边界

1. **架构与执行域边界**：`16,384` 条 32-bit 指令字（`64 KB`）上限特指 `Ascend 950`（`dav-c310`）`SIMD_VF` 执行域；纯 Scalar 控制流、AIC Cube 核函数或普通小规模算子（指令数仅数百至数千条）不受此上限制约。
2. **错误码多义性边界**：运行期报错 `507035` 是 AI Core 异常的通用宿主错误码（非法访存、未对齐原子写如 `0x800000`、除零越界等同样会上报 `507035`）。必须先通过离线 `llvm-objdump -d` 核实 `.text` 段是否缺失或指令数逼近 `16,384`，切勿未查反汇编就把一切 `507035` 归因于指令越界。
3. **编译器版本演进边界**：未来 `bisheng` 版本可能将静默丢段改进为显式编译期诊断报错，但 `64 KB` 硬件 VF 指令存储预算本身仍是分块与展开设计的物理硬约束。


**检索词**（原别名中的组合短语，按 `frontmatter.md:204` 移入正文）：`SIMD_VF 16384 instruction limit`、`dav-c310 silent text omission`、`bisheng __vf__ pragma unroll trap`

## 相关知识

- [Ascend 950 原子写回：32B 对齐、MTE3 栅栏与 L2 错峰](../runtime/507035_atomic_add_datacopypad_32b_mte3_barrier_wave_l2_950.md)：同样表现为运行期 `507035` 的另一类高频根因（`SetAtomicAdd<float>()` 下 `<32B` `DataCopyPad` 触发 `0x800000` 异常），与本卡通过离线反汇编字数检查快速分流。
- [Ascend 950 Fixpipe 原子上限、互质错位与 VF 缓存悬崖](../performance/fixpipe_vs_mte3_atomic_ceiling_coprime_l2_swizzle_and_vf_icache_cliff_950.md)：同一指令预算的**性能**侧边界 —— `15,690` 字仍在本卡 `16,384` 字硬上限之内、也不报 `507035`，但已经跌过 VF I-Cache 悬崖（`3.26–5.09 ms` 暴跌）。所以压指令时两条线要一起看：绝不越过 `16,384` 字（否则静默丢段），并尽量留在 `15,400` 字以下。
