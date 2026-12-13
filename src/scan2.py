"""验证候选点：反汇编候选函数片段 + 扫 revokemsg 字符串 xref。"""
import re
import sys

sys.path.insert(0, __file__.rsplit("\\", 1)[0])
from pe import PE
import capstone

DLL = sys.argv[1] if len(sys.argv) > 1 else r"D:\Program Files\Tencent\Weixin\4.2.1.11\Weixin.dll"
pe = PE(DLL)
data = pe.data
ib = pe.image_base
md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
md.detail = True


def dis(rva, n=96):
    off = pe.rva2off(rva)
    code = data[off:off + n]
    print(f"--- RVA 0x{rva:X} (off 0x{off:X}) ---")
    for ins in md.disasm(code, rva):
        raw = ins.bytes.hex(" ")
        extra = ""
        if ins.mnemonic == "call" and ins.operands and ins.operands[0].type == capstone.x86.X86_OP_IMM:
            tgt = ins.operands[0].imm
            extra = f"  -> 0x{tgt:X}"
        if ins.mnemonic in ("jne", "je", "jmp") and ins.operands and ins.operands[0].type == capstone.x86.X86_OP_IMM:
            extra = f"  -> 0x{ins.operands[0].imm:X}"
        print(f"  0x{ins.address:<10X} {raw:<28} {ins.mnemonic:<8} {ins.op_str}{extra}")


print("=== candidate block disasm ===")
dis(0x22C9270, 0x90)

print("\n=== revokemsg xref scan ===")
targets = {}
for needle in (b"revokemsg\x00",):
    start = 0
    while True:
        i = data.find(needle, start)
        if i < 0:
            break
        targets[pe.off2rva(i)] = needle
        start = i + 1
print("string RVAs:", [hex(t) for t in targets])

# 扫 .text 里 lea r64,[rip+disp32] 指向这些 RVA
text = pe.sections[0]
tstart = text["raw"]
tend = text["raw"] + text["rsize"]
tva = text["va"]
hits = []
rx = re.compile(rb"\x48\x8D([\x05-\x3D\x0D]|\x1D)(....)", re.S)
for m in rx.finditer(data, tstart, tend):
    ioff = m.start()
    disp = int.from_bytes(m.group(2), "little", signed=True)
    nxt = tva + (ioff - tstart) + 7
    tgt = (nxt + disp) & 0xFFFFFFFFFFFFFFFF
    tgt_rva = tgt - ib
    if tgt_rva in targets:
        hits.append((tva + (ioff - tstart), tgt_rva))
print(f"lea xref hits: {len(hits)}")
for a, t in hits[:40]:
    print(f"  RVA 0x{a:X} -> str 0x{t:X}")
