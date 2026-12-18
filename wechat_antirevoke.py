# -*- coding: utf-8 -*-
"""
微信防撤回补丁工具

原理：
    撤回处理函数先把原消息正文长度写回消息对象 (B)，再把撤回提示覆盖到正文上。
    把 (B) 的 mov 改成 sub，长度自减为 0，正文不再被覆盖，提示照常插入 —— 原文与提示并存。

        (B) 48 89 86 48 02 00 00   mov [rsi+0x248], rax
        改  48 29 86 48 02 00 00   sub [rsi+0x248], rax

    提示后缀「已阻止」：把提示替换点（call std::string 移动赋值）改指向代码洞，洞内用 DLL
    自己的 malloc 分配新缓冲，拼上后缀后再调原移动赋值。只对 KNOWN_BUILDS 里实测过的
    build 启用，其它版本只装 (B)，不写后缀。

    补丁点不写死偏移：用指令形态特征扫描定位，微信更新后重跑即可；命中多处时报错要求
    人工确认，不会瞎写。方案出处：52pojie tid=2135034（微信 4.1.15.56 防撤回）。

用法：
    python wechat_antirevoke.py               交互菜单
    python wechat_antirevoke.py --mem         内存补丁（立即生效，重启微信后失效）
    python wechat_antirevoke.py --permanent   永久补丁（关微信 -> 改 DLL -> 重开微信）
    python wechat_antirevoke.py --disk        只改盘（要求微信已完全退出）
    python wechat_antirevoke.py --check       只看定位结果与补丁状态
    python wechat_antirevoke.py --restore     从 backups 还原 DLL
    python wechat_antirevoke.py --dry-run     只定位不写
    python wechat_antirevoke.py --dll PATH    指定 Weixin.dll
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import os
import re
import shutil
import struct
import subprocess
import sys
import time

def _init_console():
    """仅命令行模式调用：切 UTF-8，免得中文乱码。GUI 模式绝不碰 cmd.exe。"""
    try:
        if sys.stdout is not None and sys.stdout.isatty():
            os.system("chcp 65001 >nul")
        if sys.stdout is not None:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if sys.stderr is not None:
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


CREATE_NO_WINDOW = 0x08000000   # 子进程不弹黑框（GUI 版必须）

if getattr(sys, "frozen", False):
    # PyInstaller 打包后：备份/日志放在 exe 同级目录，而不是临时解包目录
    HERE = os.path.dirname(os.path.abspath(sys.executable))
else:
    HERE = os.path.dirname(os.path.abspath(__file__))
BACKUP_DIR = os.path.join(HERE, "backups")
LOG_DIR = os.path.join(HERE, "logs")

# ---------------------------------------------------------------- 特征
# (D) 附近：mov ebx,eax ; (test al,al | xor eax,eax) ; (jne rel32 | jmp rel32;nop) ; mov rdx,[rbp+disp32] ; lea rcx,[rbp+..]
# 三种形态都要认，打过历史补丁的 DLL 也要能定位：`84 C0 0F 85`、`31 C0 0F 85`、`84 C0 E9 ... 90`
SIG_MAIN = re.compile(
    rb"\x89\xC3(?:\x84\xC0|\x31\xC0)(?:\x0F\x85....|\xE9....\x90)"
    rb"\x48\x8B\x95....\x48\x8D\x8D")
# (B)：nop ; mov [rsi+disp32],rax   （disp32 高 2 字节为 0，结构体偏移不会超过 0xFFFF）
SIG_BLOCK_B = re.compile(rb"\x90(?:\x48(?:\x89|\x29)\x86..\x00\x00|\xE9....)")

PATCH_TEST = b"\x84\xC0"        # test al,al —— 原版
OLD_TEST = b"\x31\xC0"          # 历史补丁留下的 xor eax,eax
JCC_ORIG = b"\x0F\x85"          # jne rel32 —— 原版
JCC_PATCHED = b"\xE9"           # 历史补丁留下的 jmp rel32

# 早前版本试过把函数入口短路成 mov eax,1 ; ret：原文保留，但提示也没了，已弃用。
# 这里只保留识别能力，装机时遇到就顺手还原。
FUNC_STUB = b"\xB8\x01\x00\x00\x00\xC3"
ENTRY_ORIG = bytes.fromhex("554157415641")      # 原函数入口字节
PATCH_B_MOV = b"\x48\x89\x86"                # mov [rsi+disp32], rax （原版）
PATCH_B_SUB = b"\x48\x29\x86"                # sub [rsi+disp32], rax （补丁：长度自减为 0）
B_ORIG_TAIL = b"\x48\x02\x00\x00"            # (B) 那条 mov 的 disp32，各 build 一致
# 撤回提示模式
#   False（默认）静默：撤回处理函数入口短路成 mov eax,1; ret。原文保留，提示不插入，
#                  也就不会出现「提示跑到别人消息下面」。
#   True          提示：替换点挂后缀桩，提示带「已阻止」。代价是提示成为独立条目，
#                  排在会话列表末尾（微信按 newmsgid 定位条目，id 一改就找不到了）。
TIP_MODE = False
# ---------------------------------------------------------------- 后缀补丁
# 目标：把「"XXX" 撤回了一条消息」变成「"XXX" 撤回了一条消息 已阻止」。
# 做法：只改磁盘 DLL，把提示替换点那条 call（移动赋值）改成 call 代码洞；
#       洞内用 DLL 自己的 malloc 分配真实堆 -> 原文 + 后缀 -> 再调原移动赋值 -> ret 回原下一条指令。
# 为什么要走 DLL 自己的 malloc：
#       move-assign 会把源 string 的指针整个偷给目标，目标析构时 free() 它。
#       若源 string 指向 DLL 映像里的常量 -> free 映像地址 -> 0xC0000374 堆损坏 / 0xc0000005。
# 后缀补丁与本 build 绑定：移动赋值、DLL 自带 malloc、代码洞三者地址都要对得上，
# 对不上就只装 (B)（原文保留 + 原提示）。新增版本在 KNOWN_BUILDS 里加一行。
KNOWN_BUILDS = {
    0x6B069AB7: dict(ver="4.2.1.11", b_rva=0x22C928D,
                     ma_rva=0xFF030, malloc_rva=0x77A8A6C, cave_rva=0x77C1EE7),
    0x6B1673E7: dict(ver="4.2.1.52", b_rva=0x232B32D,
                     ma_rva=0xFDD90, malloc_rva=0x7BC91DC, cave_rva=0x5CF7A08),
    0x6B214021: dict(ver="4.2.1.56", b_rva=0x2322D0D,
                     ma_rva=0xFDD90, malloc_rva=0x7BD8FAC, cave_rva=0x5D03808),
}
HOOK_DELTA = 0x75             # 相对 b_off：b_off 是长度写回那条 mov 的起点
SC_TEMPLATE = bytes.fromhex(
    # push rbx,rsi,rdi,r12,r13,r14 ; sub rsp,0x48 ; cld
    "5356574154415541564883EC48FC"
    "4989CD"            # mov r13, rcx            目标串
    "4989D4"            # mov r12, rdx            源串（撤回提示）
    "498B5C2418"        # mov rbx, [r12+0x18]     源串长度，不是 capacity
    "4C89E6"            # mov rsi, r12
    "4883FB10"          # cmp rbx, 0x10
    "7204"              # jb  +4                  长度 < 16 -> 内联缓冲
    "498B3424"          # mov rsi, [r12]          堆缓冲
    "803EE4"            # cmp byte [rsi], 0xE4    「你」= E4 BD A0
    "750C"              # jne 拼后缀
    "807E01BD"          # cmp byte [rsi+1], 0xBD
    "7506"              # jne 拼后缀
    "807E02A0"          # cmp byte [rsi+2], 0xA0
    "7452"              # je  自己撤回 -> 原样搬
    "488D4B0B"          # lea rcx, [rbx+0xB]      长度 + 「 已阻止」10 字节
    "E800000000"        # call malloc             <- SC_CALL_MALLOC
    "4989C6"            # mov r14, rax
    "4889C7"            # mov rdi, rax
    "4889D9"            # mov rcx, rbx
    "F3A4"              # rep movsb
    "48B820E5B7B2E998BBE6"      # mov rax, " 已阻"
    "4989041E"                  # mov [r14+rbx], rax
    "6641C7441E08ADA2"          # mov word [r14+rbx+8], "止"
    "488D430A"                  # lea rax, [rbx+0xA]   新长度
    "4C893424"                  # mov [rsp], r14
    "4889442410"                # mov [rsp+0x10], rax  容量
    "4889442418"                # mov [rsp+0x18], rax  长度
    "48C744240800000000"        # mov qword [rsp+8], 0
    "4C89E9"                    # mov rcx, r13
    "4889E2"                    # mov rdx, rsp
    "E800000000"                # call 移动赋值        <- SC_CALL_MOVE
    "EB0B"                      # jmp 收尾
    "4C89E9"                    # 自己撤回：mov rcx, r13
    "4C89E2"                    # mov rdx, r12
    "E800000000"                # call 移动赋值        <- SC_CALL_MOVE_SELF
    "4883C448"                  # add rsp, 0x48
    "415E415D415C5F5E5BC3")     # pop r14,r13,r12,rdi,rsi,rbx ; ret
SC_CALL_MALLOC    = 0x3B      # 三条 call 的 E8 在模板里的偏移
SC_CALL_MOVE      = 0x82
SC_CALL_MOVE_SELF = 0x8F
assert len(SC_TEMPLATE) == 162
assert all(SC_TEMPLATE[o] == 0xE8 for o in (SC_CALL_MALLOC, SC_CALL_MOVE, SC_CALL_MOVE_SELF))
B_TRAMP_DELTA = len(SC_TEMPLATE)      # 后缀桩之后紧接着放 (B) 跳板
B_ZERO_CODE = bytes.fromhex("31C048898648020000")   # xor eax,eax ; mov [rsi+0x248],rax

PROC_NAMES = ("Weixin.exe",)


# ---------------------------------------------------------------- PE
class PE:
    def __init__(self, path):
        self.path = path
        with open(path, "rb") as f:
            self.data = f.read()
        d = self.data
        if d[:2] != b"MZ":
            raise SystemExit("不是 PE 文件")
        e = struct.unpack_from("<I", d, 0x3C)[0]
        if d[e:e + 4] != b"PE\0\0":
            raise SystemExit("PE 签名缺失")
        coff = e + 4
        (self.machine, self.nsec, self.timedate, _, _,
         self.opt_size, _) = struct.unpack_from("<HHIIIHH", d, coff)
        opt = coff + 20
        self.image_base = struct.unpack_from("<Q", d, opt + 24)[0]
        self.size_of_image = struct.unpack_from("<I", d, opt + 56)[0]
        self.dll_char = struct.unpack_from("<H", d, opt + 70)[0]
        self.sections = []
        for i in range(self.nsec):
            o = opt + self.opt_size + i * 40
            name = d[o:o + 8].rstrip(b"\0").decode("latin1")
            vsize, vaddr, rsize, raddr = struct.unpack_from("<IIII", d, o + 8)
            self.sections.append(dict(name=name, va=vaddr, vsize=vsize, raw=raddr, rsize=rsize))

    def rva2off(self, rva):
        for s in self.sections:
            if s["va"] <= rva < s["va"] + max(s["vsize"], s["rsize"]):
                delta = rva - s["va"]
                return s["raw"] + delta if delta < s["rsize"] else None
        return None

    def off2rva(self, off):
        for s in self.sections:
            if s["raw"] <= off < s["raw"] + s["rsize"]:
                return s["va"] + (off - s["raw"])
        return None

    def text(self):
        return next(s for s in self.sections if s["name"] == ".text")


# ---------------------------------------------------------------- 定位
def locate(pe):
    """返回补丁点信息 dict；失败抛 SystemExit 并给出可读原因。"""
    data = pe.data
    t = pe.text()
    lo, hi = t["raw"], t["raw"] + t["rsize"]
    hits = list(SIG_MAIN.finditer(data, lo, hi))
    if not hits:
        raise SystemExit("失败：没找到撤回处理函数的指令特征（SIG_MAIN）。\n"
                         "        可能微信版本结构变了，需要重新从 revokemsg 字符串锚点定位。")

    cand = []
    for m in hits:
        d_off = m.start() + 2                     # 84 C0 的位置
        win_lo = max(lo, d_off - 0x120)
        bmatches = list(SIG_BLOCK_B.finditer(data, win_lo, d_off))
        b_off = None
        if bmatches:
            bm = bmatches[-1]                     # 取最靠近 (D) 的一个
            b_off = bm.start() + 1                # mov 起点
            # 交叉校验：mov 前 6 字节应是 E8 (call) 后跟 nop
            if b_off >= 6 and data[b_off - 1] == 0x90 and data[b_off - 6] == 0xE8:
                pass
        cand.append(dict(d_off=d_off, b_off=b_off, main_off=m.start()))

    strong = [c for c in cand if c["b_off"] is not None
              and c["b_off"] >= 6 and data[c["b_off"] - 1] == 0x90 and data[c["b_off"] - 6] == 0xE8]
    pool = strong or cand
    if len(pool) > 1:
        raise SystemExit("失败：特征命中 %d 处，无法唯一确定：\n%s\n"
                         "        需要人工确认后再决定补哪一处。"
                         % (len(pool), "\n".join(
                             "          RVA 0x%X" % pe.off2rva(c["d_off"]) for c in pool)))
    c = pool[0]
    d_off = c["d_off"]
    d_bytes = data[d_off:d_off + 2]
    if d_bytes not in (PATCH_TEST, OLD_TEST):
        raise SystemExit("异常：命中处的 test 指令不认识（实际 %s）" % d_bytes.hex(" "))

    jcc_off = d_off + 2                      # 跳转指令
    jcc_bytes = data[jcc_off:jcc_off + 6]
    if not (jcc_bytes[:2] == JCC_ORIG or jcc_bytes[:1] == JCC_PATCHED):
        raise SystemExit("异常：命中处的跳转指令不认识（实际 %s）" % jcc_bytes.hex(" "))

    d_rva = pe.off2rva(d_off)
    res = dict(d_rva=d_rva, d_off=d_off,
               d_bytes=d_bytes,
               jcc_rva=pe.off2rva(jcc_off), jcc_off=jcc_off, jcc_bytes=jcc_bytes,
               b_rva=None, b_off=c["b_off"], b_bytes=None,
               func_start=None, func_size=None,
               image_base=pe.image_base, timedate=pe.timedate, dll_char=pe.dll_char)
    if c["b_off"]:
        res["b_rva"] = pe.off2rva(c["b_off"])
        res["b_bytes"] = data[c["b_off"]:c["b_off"] + 7]

    # 用 .pdata 反查函数边界（识别并清理历史上打过的入口短路补丁）
    res["func_off"] = None
    try:
        pd = next(s for s in pe.sections if s["name"] == ".pdata")
        for i in range(pd["rsize"] // 12):
            b, e, _u = struct.unpack_from("<III", data, pd["raw"] + i * 12)
            if b <= d_rva < e:
                res["func_start"], res["func_size"] = b, e - b
                res["func_off"] = pe.rva2off(b)
                break
    except StopIteration:
        pass
    return res


def suffix_build(pe, info):
    """返回本 build 的后缀补丁参数；build 不在表里（或 B 点对不上）返回 None。"""
    return build_params(dict(info, timedate=getattr(pe, "timedate", None)))


def build_params(info):
    """按 info 里的 TimeDateStamp 取 build 参数；B 点对不上就当未知 build。"""
    b = KNOWN_BUILDS.get(info.get("timedate"))
    if not b or info.get("b_rva") != b["b_rva"]:
        return None
    return b


def b_patched(cur):
    """(B) 处读到的字节是否已经是补丁状态（跳板 E9 或旧的 sub）。"""
    return bool(cur) and (cur[:3] == PATCH_B_SUB or cur[:1] == b"\xE9")


def suffix_blob(b):
    """按 build 参数生成代码洞字节：malloc 与两条移动赋值 call 的 rel32 现算。"""
    blob = bytearray(SC_TEMPLATE)
    for at, target in ((SC_CALL_MALLOC, b["malloc_rva"]),
                       (SC_CALL_MOVE, b["ma_rva"]),
                       (SC_CALL_MOVE_SELF, b["ma_rva"])):
        rel = (target - (b["cave_rva"] + at + 5)) & 0xFFFFFFFF
        blob[at + 1:at + 5] = struct.pack("<I", rel)
    return bytes(blob)


def b_tramp(b):
    """(B) 跳板：长度字段写 0，再跳回原指令后面。写 0 而不是让它自减成负数。"""
    at = b["cave_rva"] + B_TRAMP_DELTA + len(B_ZERO_CODE)
    rel = (b["b_rva"] + 7 - (at + 5)) & 0xFFFFFFFF
    return B_ZERO_CODE + b"\xE9" + struct.pack("<I", rel)


def b_jump(b):
    """(B) 那 7 个字节：跳跳板 + 两个 nop。"""
    rel = (b["cave_rva"] + B_TRAMP_DELTA - (b["b_rva"] + 5)) & 0xFFFFFFFF
    return b"\xE9" + struct.pack("<I", rel) + b"\x90\x90"


def b_orig():
    """(B) 的原版字节：mov [rsi+0x248], rax。"""
    return PATCH_B_MOV + B_ORIG_TAIL


def call_ma(b):
    """hook 点原本那条 call —— 移动赋值。"""
    rel = (b["ma_rva"] - (b["b_rva"] + HOOK_DELTA + 5)) & 0xFFFFFFFF
    return b"\xE8" + struct.pack("<I", rel)


def already_patched(pe, info):
    b_off = info.get("b_off")
    if not b_off:
        return False
    func_off = info.get("func_off")
    quiet = (func_off is not None
             and pe.data[func_off:func_off + len(FUNC_STUB)] == FUNC_STUB)
    if not TIP_MODE:
        return quiet and pe.data[b_off:b_off + 7] == b_orig()
    if quiet:
        return False
    b = suffix_build(pe, info)
    if not b:
        return pe.data[b_off:b_off + 3] == PATCH_B_SUB   # 未知 build 只装 (B)
    tramp_rva = b["cave_rva"] + B_TRAMP_DELTA
    tramp = pe.rva2off(tramp_rva)
    tramp_bytes = b_tramp(b)
    if (pe.data[b_off:b_off + 1] != b"\xE9" or tramp is None
            or info["b_rva"] + 5 + struct.unpack_from("<i", pe.data, b_off + 1)[0] != tramp_rva
            or pe.data[tramp:tramp + len(tramp_bytes)] != tramp_bytes):
        return False
    cave = pe.rva2off(b["cave_rva"])
    if not cave:
        return False
    hook = b_off + HOOK_DELTA
    blob = suffix_blob(b)
    rel = (b["cave_rva"] - (b["b_rva"] + HOOK_DELTA + 5)) & 0xFFFFFFFF
    return (pe.data[hook:hook + 5] == b"\xE8" + struct.pack("<I", rel)
            and pe.data[cave:cave + len(blob)] == blob)


def build_patch(info, data, pe=None):
    """返回 [(offset, new_bytes), ...]。

    默认（静默）：(B) 还原成原版 mov，撤回处理函数入口短路成一条 ret。
    原文保留、提示不插入，也就不存在「提示对不上原文位置」。

    提示模式：替换点挂后缀桩，提示带「已阻止」，代价是提示成为独立条目排在列表末尾。
    """
    steps = []
    j_off = info["jcc_off"]
    d_off = info["d_off"]
    if data[j_off:j_off + 1] == JCC_PATCHED:
        rel = struct.unpack_from("<i", data, j_off + 1)[0] - 1
        steps.append((j_off, b"\x0F\x85" + struct.pack("<i", rel)))
    if data[d_off:d_off + 2] == OLD_TEST:
        steps.append((d_off, PATCH_TEST))

    b_off = info.get("b_off")
    if not b_off:
        raise SystemExit("失败：没定位到长度写回指令 (B)，无法打补丁。")
    b = suffix_build(pe, info) if pe is not None else None
    hook = b_off + HOOK_DELTA
    func_off = info.get("func_off")

    # 先把历史补丁回滚干净：(B) 回原版 mov、hook 回原来的 call
    if data[b_off:b_off + 7] != b_orig() and (
            data[b_off:b_off + 3] in (PATCH_B_MOV, PATCH_B_SUB)
            or data[b_off:b_off + 1] == b"\xE9"):
        steps.append((b_off, b_orig()))
    if b and data[hook:hook + 1] == b"\xE8" and data[hook:hook + 5] != call_ma(b):
        steps.append((hook, call_ma(b)))

    if not TIP_MODE:
        if func_off is not None and data[func_off:func_off + len(FUNC_STUB)] != FUNC_STUB:
            steps.append((func_off, FUNC_STUB))
        return steps

    # 提示模式：入口短路要先撤掉，否则替换点根本不会执行
    if func_off is not None and data[func_off:func_off + len(FUNC_STUB)] == FUNC_STUB:
        steps.append((func_off, ENTRY_ORIG))

    if not b:
        # 未知 build：没有桩地址，只把 mov 改成 sub（长度自减，正文不被覆盖）
        if data[b_off:b_off + 3] == PATCH_B_MOV:
            steps.append((b_off, PATCH_B_SUB + data[b_off + 3:b_off + 7]))
        return steps

    cave = pe.rva2off(b["cave_rva"])
    if cave is None:
        raise SystemExit("失败：代码洞 RVA 0x%X 不在文件里。" % b["cave_rva"])
    hook = b_off + HOOK_DELTA
    blob = suffix_blob(b)
    tramp = b_tramp(b)
    tramp_off = cave + B_TRAMP_DELTA
    hook_bytes = b"\xE8" + struct.pack(
        "<I", (b["cave_rva"] - (b["b_rva"] + HOOK_DELTA + 5)) & 0xFFFFFFFF)

    # 钩子点必须还是那条 call：要么原目标就是移动赋值，要么已经指向本代码洞
    if data[hook] == 0xE8:
        tgt = (info["b_rva"] + HOOK_DELTA + 5
               + struct.unpack_from("<i", data, hook + 1)[0])
    else:
        tgt = None
    origin, ours = tgt == b["ma_rva"], tgt == b["cave_rva"]
    if not (origin or ours):
        raise SystemExit("失败：后缀 hook 点 0x%X 已不是预期的 call，停止写入。"
                         % (info["b_rva"] + HOOK_DELTA))

    # 代码洞：前半段后缀桩，后半段 (B) 跳板
    if data[cave:cave + len(blob)] != blob:
        if not ours and set(data[cave:cave + len(blob)]) - {0xCC, 0x00}:
            raise SystemExit("失败：代码洞 RVA 0x%X 已被占用，不能写后缀补丁。"
                             % b["cave_rva"])
        steps.append((cave, blob))
    if data[tramp_off:tramp_off + len(tramp)] != tramp:
        if set(data[tramp_off:tramp_off + len(tramp)]) - {0xCC, 0x00}:
            raise SystemExit("失败：代码洞后半段（(B) 跳板）被别的补丁占了。")
        steps.append((tramp_off, tramp))

    # (B)：改成跳跳板，由跳板把长度字段写 0
    if data[b_off:b_off + 7] != b_jump(b):
        steps.append((b_off, b_jump(b)))
    if data[hook:hook + 5] != hook_bytes:
        steps.append((hook, hook_bytes))
    return steps


# ---------------------------------------------------------------- 定位微信
def iter_dll_candidates():
    roots = []
    # 1) 卸载注册表
    try:
        import winreg
        for hive, path in (
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        ):
            try:
                k = winreg.OpenKey(hive, path)
            except OSError:
                continue
            for i in range(winreg.QueryInfoKey(k)[0]):
                try:
                    sub = winreg.EnumKey(k, i)
                    sk = winreg.OpenKey(k, sub)
                    dn = winreg.QueryValueEx(sk, "DisplayName")[0]
                    if not re.search(r"微信|Weixin|WeChat", str(dn)):
                        continue
                    loc = winreg.QueryValueEx(sk, "InstallLocation")[0]
                    if loc:
                        roots.append(str(loc).strip('"'))
                except OSError:
                    continue
    except Exception:
        pass

    # 2) 常见路径
    roots += [
        r"C:\Program Files\Tencent\Weixin", r"C:\Program Files (x86)\Tencent\Weixin",
        r"D:\Program Files\Tencent\Weixin", r"D:\Tencent\Weixin",
        r"C:\Program Files\Tencent\WeChat", r"D:\Program Files\Tencent\WeChat",
    ]

    cands = []
    for r in dict.fromkeys(roots):
        if not os.path.isdir(r):
            continue
        # 版本子目录里
        for name in os.listdir(r):
            sub = os.path.join(r, name)
            p = os.path.join(sub, "Weixin.dll")
            if os.path.isdir(sub) and os.path.isfile(p):
                cands.append((version_key(name), p))
        p = os.path.join(r, "Weixin.dll")
        if os.path.isfile(p):
            cands.append((version_key(os.path.basename(r)), p))

    seen, uniq = set(), []
    for key, p in sorted(cands, reverse=True):
        rp = os.path.normcase(os.path.abspath(p))
        if rp in seen:
            continue
        seen.add(rp)
        uniq.append(p)
    return uniq


def list_dlls():
    """所有找到的 Weixin.dll：[(版本, 路径)]，新的在前。"""
    return [(dll_version(p), p) for p in iter_dll_candidates()]


def find_dll(explicit=None):
    if explicit:
        if not os.path.isfile(explicit):
            raise SystemExit("指定的 DLL 不存在：%s" % explicit)
        return os.path.abspath(explicit)
    cands = iter_dll_candidates()
    if not cands:
        raise SystemExit("失败：找不到 Weixin.dll。请用 --dll \"完整路径\" 手动指定。")
    return cands[0]


def version_key(s):
    return tuple(int(x) if x.isdigit() else 0 for x in re.split(r"[.\-_]", s))


def support_range():
    """已适配的微信版本，写成区间：「4.2.1.11 - 4.2.1.56」。"""
    vers = sorted((v["ver"] for v in KNOWN_BUILDS.values()), key=version_key)
    if not vers:
        return "无"
    return vers[0] if len(vers) == 1 else "%s - %s" % (vers[0], vers[-1])


def dll_version(path):
    parent = os.path.basename(os.path.dirname(path))
    if re.fullmatch(r"\d+(\.\d+)+", parent):
        return parent
    m = re.search(r"(\d+\.\d+\.\d+\.\d+)", path)
    return m.group(1) if m else "unknown"


# ---------------------------------------------------------------- 进程侧
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)
PROCESS_ALL = 0x0008 | 0x0010 | 0x0020 | 0x0400   # VM_OPERATION|VM_READ|VM_WRITE|QUERY_INFORMATION

k32.OpenProcess.restype = wt.HANDLE
k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
k32.CloseHandle.argtypes = [wt.HANDLE]
k32.ReadProcessMemory.argtypes = [wt.HANDLE, wt.LPCVOID, wt.LPVOID, ctypes.c_size_t,
                                  ctypes.POINTER(ctypes.c_size_t)]
k32.WriteProcessMemory.argtypes = [wt.HANDLE, wt.LPVOID, wt.LPCVOID, ctypes.c_size_t,
                                   ctypes.POINTER(ctypes.c_size_t)]
k32.VirtualProtectEx.argtypes = [wt.HANDLE, wt.LPVOID, ctypes.c_size_t, wt.DWORD,
                                 ctypes.POINTER(wt.DWORD)]
k32.FlushInstructionCache.argtypes = [wt.HANDLE, wt.LPCVOID, ctypes.c_size_t]
k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
psapi.EnumProcessModulesEx.argtypes = [wt.HANDLE, ctypes.POINTER(wt.HMODULE), wt.DWORD,
                                       ctypes.POINTER(wt.DWORD), wt.DWORD]
psapi.GetModuleBaseNameW.argtypes = [wt.HANDLE, wt.HMODULE, wt.LPWSTR, wt.DWORD]
psapi.GetModuleFileNameExW.argtypes = [wt.HANDLE, wt.HMODULE, wt.LPWSTR, wt.DWORD]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)), ("th32ModuleID", wt.DWORD),
                ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                ("szExeFile", wt.WCHAR * 260)]


def iter_pids(names):
    TH32CS_SNAPPROCESS = 0x2
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == wt.HANDLE(-1).value or snap == -1:
        return
    pe = PROCESSENTRY32W()
    pe.dwSize = ctypes.sizeof(pe)
    ok = k32.Process32FirstW(snap, ctypes.byref(pe))
    low = {n.lower() for n in names}
    while ok:
        if pe.szExeFile.lower() in low:
            yield pe.th32ProcessID
        ok = k32.Process32NextW(snap, ctypes.byref(pe))
    k32.CloseHandle(snap)


def find_module_base(pid, modname="weixin.dll"):
    h = k32.OpenProcess(0x0410, False, pid)      # QUERY_INFORMATION|VM_READ
    if not h:
        return None
    try:
        mods = (wt.HMODULE * 2048)()
        need = wt.DWORD()
        if not psapi.EnumProcessModulesEx(h, mods, ctypes.sizeof(mods), ctypes.byref(need), 0x3):
            return None
        n = min(2048, need.value // ctypes.sizeof(wt.HMODULE))
        buf = ctypes.create_unicode_buffer(260)
        for i in range(n):
            if psapi.GetModuleBaseNameW(h, mods[i], buf, 260) and buf.value.lower() == modname:
                return int(mods[i])
        return None
    finally:
        k32.CloseHandle(h)


def mem_read(h, addr, n):
    buf = (ctypes.c_char * n)()
    got = ctypes.c_size_t()
    if not k32.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, n, ctypes.byref(got)):
        return None
    return bytes(buf[:got.value])


def mem_write(h, addr, payload):
    old = wt.DWORD()
    if not k32.VirtualProtectEx(h, ctypes.c_void_p(addr), len(payload), 0x40, ctypes.byref(old)):
        return False, "VirtualProtectEx 失败 %d" % ctypes.get_last_error()
    wrote = ctypes.c_size_t()
    ok = k32.WriteProcessMemory(h, ctypes.c_void_p(addr), payload, len(payload),
                                ctypes.byref(wrote))
    k32.VirtualProtectEx(h, ctypes.c_void_p(addr), len(payload), old.value, ctypes.byref(old))
    if not ok or wrote.value != len(payload):
        return False, "WriteProcessMemory 失败 %d" % ctypes.get_last_error()
    k32.FlushInstructionCache(h, ctypes.c_void_p(addr), len(payload))
    return True, "ok"


def patch_mem(info, log):
    done, skipped, failed = [], [], []
    b = build_params(info)
    func_off = info.get("func_off")
    for pid in list(iter_pids(PROC_NAMES)):
        base = find_module_base(pid)
        if not base:
            skipped.append((pid, "未加载 Weixin.dll"))
            continue
        h = k32.OpenProcess(PROCESS_ALL, False, pid)
        if not h:
            failed.append((pid, "OpenProcess 失败 %d" % ctypes.get_last_error()))
            continue
        try:
            addr = base + info["b_rva"]
            if not TIP_MODE:
                if func_off is None:
                    failed.append((pid, "没定位到撤回处理函数入口"))
                    continue
                plan = [(base + func_off, FUNC_STUB), (addr, b_orig())]
                if b:
                    plan.append((base + info["b_rva"] + HOOK_DELTA, call_ma(b)))
            elif b:
                hook_off = info["b_rva"] + HOOK_DELTA
                plan = [
                    (base + b["cave_rva"], suffix_blob(b)),
                    (base + b["cave_rva"] + B_TRAMP_DELTA, b_tramp(b)),
                    (base + hook_off, b"\xE8" + struct.pack(
                        "<I", (b["cave_rva"] - (hook_off + 5)) & 0xFFFFFFFF)),
                    (addr, b_jump(b)),
                ]
            else:
                cur = mem_read(h, addr, 3)
                if cur is None:
                    failed.append((pid, "读内存失败 %d" % ctypes.get_last_error()))
                    continue
                if cur == PATCH_B_SUB:
                    skipped.append((pid, "已是补丁状态"))
                    continue
                if cur != PATCH_B_MOV:
                    failed.append((pid, "字节不匹配 %s @0x%X" % (cur.hex(" "), addr)))
                    continue
                rest = mem_read(h, addr + 3, 4) or b""
                plan = [(addr, PATCH_B_SUB + rest)]

            pending, bad = [], None
            for at, new in plan:
                have = mem_read(h, at, len(new))
                if have is None:
                    bad = "读内存失败 @0x%X" % at
                    break
                if have != new:
                    pending.append((at, new))
            if bad:
                failed.append((pid, bad))
                continue
            if not pending:
                skipped.append((pid, "已是补丁状态"))
                continue
            for at, new in pending:
                ok, msg = mem_write(h, at, new)
                if not ok:
                    bad = "%s @0x%X" % (msg, at)
                    break
            if bad:
                failed.append((pid, bad))
            else:
                done.append((pid, hex(addr)))
                log("  pid %-6d 写入 0x%X（%d 段）OK" % (pid, addr, len(pending)))
        finally:
            k32.CloseHandle(h)
    return done, skipped, failed


# ---------------------------------------------------------------- 盘侧
def patch_disk(info, pe, path, log, force=False):
    ver = dll_version(path)
    bak = os.path.join(BACKUP_DIR, "Weixin.dll.%s.bak" % ver)
    os.makedirs(BACKUP_DIR, exist_ok=True)
    if not os.path.isfile(bak) or force:
        log("  备份 -> %s" % bak)
        shutil.copy2(path, bak)
    else:
        log("  已有备份，跳过复制：%s" % bak)

    data = bytearray(pe.data)
    steps = build_patch(info, data, pe)
    if not steps:
        raise SystemExit("已经是最新补丁状态，无需写入。")
    for off, new in steps:
        log("  0x%X: %s  ->  %s" % (pe.off2rva(off),
                                   bytes(data[off:off + len(new)]).hex(" ").upper(),
                                   new.hex(" ").upper()))
        data[off:off + len(new)] = new
    try:
        with open(path, "wb") as f:
            f.write(data)
    except OSError as e:
        raise SystemExit("写盘失败：%s\n        （八成是微信还在运行占用着 DLL，先完全退出微信再试）" % e)

    # 回读校验
    if not TIP_MODE:
        expect = b_orig()
    else:
        expect = b_jump(build_params(info)) if build_params(info) else PATCH_B_SUB
    with open(path, "rb") as f:
        f.seek(info["b_off"])
        back = f.read(len(expect))
    if back != expect:
        raise SystemExit("写后回读不一致：%s" % back.hex(" "))
    log("  写入成功，回读 (B) = %s" % back.hex(" ").upper())
    return bak


def restore(path, log):
    ver = dll_version(path)
    bak = os.path.join(BACKUP_DIR, "Weixin.dll.%s.bak" % ver)
    if not os.path.isfile(bak):
        alt = glob_bak(path)
        if alt:
            bak = alt
    if not os.path.isfile(bak):
        try:
            pe = PE(path)
            if not already_patched(pe, locate(pe)):
                log("当前 DLL 已是原版，无需还原。")
                return
        except SystemExit:
            pass
        raise SystemExit("没有找到 %s 的备份，无法还原。" % ver)
    shutil.copy2(bak, path)
    log("已还原：%s\n  <- %s" % (path, bak))


def kill_wechat(log, wait=3.0):
    pids = list(iter_pids(PROC_NAMES))
    if not pids:
        return
    log("  结束微信进程：%s" % ", ".join(map(str, pids)))
    subprocess.run(["taskkill", "/F", "/IM", "Weixin.exe"],
                   capture_output=True, creationflags=CREATE_NO_WINDOW)
    t0 = time.time()
    while time.time() - t0 < wait:
        if not list(iter_pids(PROC_NAMES)):
            break
        time.sleep(0.3)
    time.sleep(1.0)


def start_wechat(dll_path):
    exe = os.path.join(os.path.dirname(os.path.dirname(dll_path)), "Weixin.exe")
    if os.path.isfile(exe):
        os.startfile(exe)
        return exe
    return None


def is_admin():
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        return False


def relaunch_as_admin(extra_args, script=None):
    """以管理员身份重启自己（只有写盘那一步才需要）。返回 True 表示已拉起提权进程。"""
    exe = sys.executable
    if getattr(sys, "frozen", False):
        argv = list(extra_args)
    else:
        argv = [script or os.path.abspath(__file__)] + list(extra_args)
    params = subprocess.list2cmdline(argv)
    try:
        r = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
    except Exception:
        return False
    return r > 32


def glob_bak(path):
    ver = dll_version(path)
    if not os.path.isdir(BACKUP_DIR):
        return None
    for name in os.listdir(BACKUP_DIR):
        if name.startswith("Weixin.dll.") and ver in name and name.endswith(".bak"):
            return os.path.join(BACKUP_DIR, name)
    return None


# ---------------------------------------------------------------- 主流程
MENU = """
  ============================================================
    微信防撤回工具   微信 {ver}  （特征码定位，更新后可直接复用）
  ============================================================

  [1] 立即生效    内存补丁，微信不用关；微信重启后要重打一次
  [2] 永久生效    自动关闭微信 -> 改 DLL -> 重新打开（永久）
  [3] 还原原版    从 backups 里的备份还原 Weixin.dll
  [4] 只看状态    只定位不写入
  [0] 退出
"""


def interactive():
    dll = None
    try:
        dll = find_dll(None)
    except SystemExit:
        pass
    ver = dll_version(dll) if dll else "?"
    while True:
        print(MENU.format(ver=ver))
        try:
            c = input("  请选择 [1/2/3/4/0]: ").strip()
        except (EOFError, KeyboardInterrupt):
            return
        if c == "0":
            return
        argv = {"1": ["--mem"], "2": ["--permanent"],
                "3": ["--restore"], "4": ["--check"]}.get(c)
        if not argv:
            continue
        try:
            main(argv)
        except SystemExit as e:
            if e.code not in (0, None):
                print("\n" + str(e.code))
        except KeyboardInterrupt:
            print("\n中断")
        try:
            input("\n  回车返回菜单...")
        except (EOFError, KeyboardInterrupt):
            return


def main(argv=None):
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--dll")
    ap.add_argument("--mem", action="store_true")
    ap.add_argument("--disk", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--restore", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--permanent", action="store_true",
                    help="永久生效：自动关闭微信 -> 改 DLL -> 重新打开微信")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--tip", action="store_true",
                    help="提示模式：撤回提示后面加「已阻止」（提示会排在列表末尾）")
    ap.add_argument("--quiet", action="store_true",
                    help="静默模式（默认）：原文保留，不插入撤回提示")
    args = ap.parse_args(argv)

    global TIP_MODE
    if args.tip:
        TIP_MODE = True
    elif args.quiet:
        TIP_MODE = False

    os.makedirs(LOG_DIR, exist_ok=True)
    logf = os.path.join(LOG_DIR, "patch-%s.log" % time.strftime("%Y%m%d"))
    fh = open(logf, "a", encoding="utf-8")

    def log(msg):
        print(msg)
        fh.write(msg + "\n")
        fh.flush()

    log("\n=== %s ===" % time.strftime("%Y-%m-%d %H:%M:%S"))

    dll = find_dll(args.dll)
    ver = dll_version(dll)
    log("微信版本: %s" % ver)
    log("目标 DLL : %s (%s bytes)" % (dll, format(os.path.getsize(dll), ",")))

    if args.restore:
        restore(dll, log)
        return

    pe = PE(dll)
    info = locate(pe)
    log("定位:")
    log("  (D) 判断指令   RVA 0x%X   %s" % (info["d_rva"], info["d_bytes"].hex(" ").upper()))
    log("  (E) 跳转指令   RVA 0x%X   %s" % (info["jcc_rva"], info["jcc_bytes"].hex(" ").upper()))
    if info.get("b_rva"):
        log("  (B) 长度写回   RVA 0x%X   %s   ← 补丁点" % (info["b_rva"], info["b_bytes"].hex(" ").upper()))
    if info["func_start"]:
        log("  撤回处理函数    0x%X .. 0x%X  (size 0x%X)"
            % (info["func_start"], info["func_start"] + info["func_size"], info["func_size"]))
    log("  ImageBase 0x%X  TimeDateStamp 0x%08X  DllCharacteristics 0x%X"
        % (info["image_base"], info["timedate"], info["dll_char"]))

    log("补丁模式: %s" % ("提示（带「已阻止」，提示独立成条排在末尾）" if TIP_MODE
                         else "静默（原文保留，不插入撤回提示）"))
    patched_on_disk = already_patched(pe, info)
    log("盘上状态: %s" % ("已打补丁" if patched_on_disk else "原版"))

    if args.check or args.dry_run:
        print("\n（--%s 模式，不写入）" % ("check" if args.check else "dry-run"))
        return

    running = list(iter_pids(PROC_NAMES))
    log("微信进程: %d 个" % len(running))

    if args.permanent:
        if not is_admin():
            log("写 Program Files 需要管理员权限，正在提权重启...")
            if relaunch_as_admin(["--permanent"]):
                return
            raise SystemExit("提权被取消，未做任何修改。")
        log("永久模式:")
        kill_wechat(log)
        log("盘补丁:")
        bak = patch_disk(info, pe, dll, log, force=args.force)
        log("  备份: %s" % bak)
        exe = start_wechat(dll)
        log("  已重新打开微信: %s" % (exe or "（没找到 Weixin.exe，请手动打开）"))
        log("\n已永久生效（直到微信更新覆盖 DLL）。测试：让对方撤回一条消息，"
            + ("原文应当还在，提示后面多一句「已阻止」。" if TIP_MODE
               else "原文应当还在，并且不会冒出撤回提示。"))
        return

    do_mem = args.mem or (not args.disk and bool(running))
    do_disk = args.disk or (not args.mem and not running)

    if do_mem:
        log("内存补丁:")
        done, skipped, failed = patch_mem(info, log)
        for pid, why in skipped:
            log("  pid %-6d 跳过：%s" % (pid, why))
        for pid, why in failed:
            log("  pid %-6d 失败：%s" % (pid, why))
        log("  结果：成功 %d / 跳过 %d / 失败 %d" % (len(done), len(skipped), len(failed)))
        if done:
            log("\n已生效。让对方撤回一条消息验证：原文应当还在，提示后面多一句「已阻止」。")
            log("注意：内存补丁在微信重启后失效，重跑本工具即可。")
        if failed:
            sys.exit(1)

    if do_disk:
        if running:
            raise SystemExit("微信正在运行，无法写盘。先完全退出微信（托盘右键退出），或改用 --mem。")
        if not is_admin():
            log("写 Program Files 需要管理员权限，正在提权重启...")
            if relaunch_as_admin(["--disk"]):
                return
            raise SystemExit("提权被取消，未做任何修改。")
        log("盘补丁:")
        bak = patch_disk(info, pe, dll, log, force=args.force)
        log("\n已生效（永久，直到微信更新覆盖 DLL）。")
        log("备份: %s" % bak)
        log("还原: python \"%s\" --restore" % os.path.basename(__file__))
        log("请启动微信测试：让对方撤回一条消息，原文应当还在，提示后面多一句「已阻止」。")


if __name__ == "__main__":
    _init_console()
    rc = 0
    try:
        if len(sys.argv) == 1:
            interactive()
        else:
            main()
    except SystemExit as e:
        if e.code not in (0, None):
            print("\n" + str(e.code))
            rc = 1
    except KeyboardInterrupt:
        print("\n中断")
    if getattr(sys, "frozen", False):
        # exe 双击 / 提权重启的新窗口，跑完留一下，否则窗口秒关看不到结果
        print()
        try:
            input("按回车关闭...")
        except (EOFError, KeyboardInterrupt):
            pass
    sys.exit(rc)
