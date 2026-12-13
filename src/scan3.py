"""进一步确认：.pdata 找函数边界、找调用者、看 lea r8 指向的字符串。"""
import re
import struct
import sys

sys.path.insert(0, __file__.rsplit("\\", 1)[0])
from pe import PE

DLL = sys.argv[1] if len(sys.argv) > 1 else r"D:\Program Files\Tencent\Weixin\4.2.1.11\Weixin.dll"
pe = PE(DLL)
data = pe.data
ib = pe.image_base
TARGET = 0x22C92C5


def cstr(rva, n=64):
    off = pe.rva2off(rva)
    if off is None:
        return None
    end = data.find(b"\0", off, off + n)
    return data[off:end if end > 0 else off + n]


# --- 1. lea r8 目标字符串 ---
tgt = 0x22C92A9 + 0x732F27E
print(f"lea r8 -> RVA 0x{tgt:X} : {cstr(tgt)!r}")

# --- 2. .pdata 解析函数边界 ---
pdata = next(s for s in pe.sections if s["name"] == ".pdata")
base_off = pdata["raw"]
n = pdata["rsize"] // 12
funcs = []
for i in range(n):
    b, e, u = struct.unpack_from("<III", data, base_off + i * 12)
    funcs.append((b, e, u))
print(f".pdata entries: {n}")

hit = [f for f in funcs if f[0] <= TARGET < f[1]]
for b, e, u in hit:
    print(f"func: 0x{b:X} .. 0x{e:X}  size 0x{e - b:X}  unwind 0x{u:X}")

if not hit:
    sys.exit("target not inside any pdata function")

fstart, fend = hit[0][0], hit[0][1]

# --- 3. 找调用者：call rel32 -> fstart ---
callers = []
rx = re.compile(rb"\xE8(....)", re.S)
text = pe.sections[0]
tstart, tend, tva = text["raw"], text["raw"] + text["rsize"], text["va"]
for m in rx.finditer(data, tstart, tend):
    disp = int.from_bytes(m.group(1), "little", signed=True)
    ins_rva = tva + (m.start() - tstart)
    if (ins_rva + 5 + disp) & 0xFFFFFFFFFFFFFFFF == ib + fstart:
        callers.append(ins_rva)
print(f"\ncallers of 0x{fstart:X}: {len(callers)}")
for c in callers[:20]:
    print(f"  call @ RVA 0x{c:X}")

# --- 4. 每个调用者里出现的可读字符串（前后 0x400 范围）---
for c in callers[:6]:
    off = pe.rva2off(c)
    seg = data[max(0, off - 0x300): off + 0x300]
    strs = re.findall(rb"[\x20-\x7e]{6,}", seg)
    print(f"\n  --- around caller 0x{c:X} ---")
    for s in strs[:20]:
        print(f"    {s!r}")
