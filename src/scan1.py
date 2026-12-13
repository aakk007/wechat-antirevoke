"""侦察：在目标 Weixin.dll 里找 revokemsg 相关字符串与候选指令特征。"""
import re
import sys

sys.path.insert(0, __file__.rsplit("\\", 1)[0])
from pe import PE

DLL = sys.argv[1] if len(sys.argv) > 1 else r"D:\Program Files\Tencent\Weixin\4.2.1.11\Weixin.dll"

pe = PE(DLL)
pe.dump()
data = pe.data
print(f"\nfile size {len(data):,}")

# ---------- 1. 字符串 ----------
needles = {
    "revokemsg": b"revokemsg",
    "你撤回了一条消息": "你撤回了一条消息".encode(),
    "/cgi-bin/micromsg-bin/revokemsg": b"/cgi-bin/micromsg-bin/revokemsg",
}
print("\n=== strings ===")
str_rvas = {}
for name, needle in needles.items():
    hits = []
    start = 0
    while True:
        i = data.find(needle, start)
        if i < 0:
            break
        hits.append(pe.off2rva(i))
        start = i + 1
    str_rvas[name] = hits
    print(f"{name!r}: {len(hits)} hit(s)")
    for h in hits[:12]:
        rva = h
        sec = pe.sec_of(rva) if rva is not None else None
        print(f"   RVA 0x{rva:X}" if rva is not None else "   (unmapped)",
              f"sec={sec['name']}" if sec else "")

# ---------- 2. 指令特征 ----------
print("\n=== pattern scan ===")
pats = {
    # (B) 附近: nop + mov [rsi+disp32],rax
    "nop_mov_rsi_rax": rb"\x90\x48\x89\x86..\x00\x00",
    # (B) 前一条: mov rcx,[rbp+disp32] ; call rel32 ; nop ; mov [rsi+..],rax
    "movrcx_call_nop_mov_rsi": rb"\x48\x8B\x8D..\x00\x00\xE8....\x90\x48\x89\x86",
    # (D) 附近: mov ebx,eax ; test al,al ; jne rel32 ; mov rdx,[rbp+..]
    "mov_ebx_test_jne": rb"\x89\xC3\x84\xC0\x0F\x85....",
    # 上面再叠加后续 mov rdx,[rbp+0x208] ; lea rcx,[rbp+..] ; call
    "mov_ebx_block": rb"\x89\xC3\x84\xC0\x0F\x85....\x48\x8B\x95..\x00\x00\x48\x8D\x8D",
    # 更宽: call ; mov ebx,eax ; test al,al ; jne
    "call_mov_ebx_test": rb"\xE8....\x89\xC3\x84\xC0\x0F\x85",
}
for name, pat in pats.items():
    rx = re.compile(pat, re.S)
    ms = list(rx.finditer(data))
    print(f"{name}: {len(ms)} hit(s)")
    for m in ms[:20]:
        print(f"   off 0x{m.start():X}  RVA 0x{pe.off2rva(m.start()):X}  {m.group(0)[:24].hex(' ')}")
