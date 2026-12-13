"""极简 PE 解析：只取节表 / 可选头，够定位用，不依赖 pefile。"""
import struct


class PE:
    def __init__(self, path):
        self.path = path
        with open(path, "rb") as f:
            self.data = f.read()
        d = self.data
        if d[:2] != b"MZ":
            raise SystemExit("not a PE file")
        e_lfanew = struct.unpack_from("<I", d, 0x3C)[0]
        if d[e_lfanew:e_lfanew + 4] != b"PE\0\0":
            raise SystemExit("no PE signature")
        coff = e_lfanew + 4
        self.machine, self.nsec, self.timedate, _, _, self.opt_size, self.characteristics = \
            struct.unpack_from("<HHIIIHH", d, coff)
        opt = coff + 20
        self.magic = struct.unpack_from("<H", d, opt)[0]
        if self.magic != 0x20B:
            raise SystemExit("not PE32+ (x64)")
        self.image_base = struct.unpack_from("<Q", d, opt + 24)[0]
        self.size_of_image = struct.unpack_from("<I", d, opt + 56)[0]
        self.dll_characteristics = struct.unpack_from("<H", d, opt + 70)[0]
        sec = opt + self.opt_size
        self.sections = []
        for i in range(self.nsec):
            o = sec + i * 40
            name = d[o:o + 8].rstrip(b"\0").decode("latin1")
            vsize, vaddr, rsize, raddr = struct.unpack_from("<IIII", d, o + 8)
            chars = struct.unpack_from("<I", d, o + 36)[0]
            self.sections.append(dict(name=name, va=vaddr, vsize=vsize,
                                      raw=raddr, rsize=rsize, chars=chars))

    def rva2off(self, rva):
        for s in self.sections:
            size = max(s["vsize"], s["rsize"])
            if s["va"] <= rva < s["va"] + size:
                delta = rva - s["va"]
                if delta >= s["rsize"]:
                    return None          # 未初始化部分，磁盘上没有
                return s["raw"] + delta
        return None

    def off2rva(self, off):
        for s in self.sections:
            if s["raw"] <= off < s["raw"] + s["rsize"]:
                return s["va"] + (off - s["raw"])
        return None

    def sec_of(self, rva):
        for s in self.sections:
            if s["va"] <= rva < s["va"] + max(s["vsize"], s["rsize"]):
                return s
        return None

    def dump(self):
        print(f"ImageBase 0x{self.image_base:X}  SizeOfImage 0x{self.size_of_image:X}  "
              f"TimeDateStamp 0x{self.timedate:08X}  DllCharacteristics 0x{self.dll_characteristics:X}")
        for s in self.sections:
            print(f"{s['name']:<10} VA=0x{s['va']:08X}  VS=0x{s['vsize']:08X}  "
                  f"RAW=0x{s['raw']:08X}  RS=0x{s['rsize']:08X}  chars=0x{s['chars']:08X}")
