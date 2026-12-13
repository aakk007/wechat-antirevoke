# -*- coding: utf-8 -*-
"""app.ico / app.png —— 微信绿底 + 两只白色气泡。

小尺寸（16px）只靠"绿底 + 白气泡"这两个大色块读出来，不放细线、不放渐变、
不放斜杠之类的细节；两只气泡一大一小，像微信自己的对话标识。
"""
import os
from PIL import Image, ImageDraw

OUT = os.path.dirname(os.path.abspath(__file__))
S = 1024

GREEN = (0x0C, 0xA5, 0x57, 255)
WHITE = (255, 255, 255, 255)

img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)

# 底：绿色圆角块（满幅，不描边，任务栏白底上也不发灰）
d.rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * 0.225), fill=GREEN)

# 后气泡：右上，白
bx0, by0, bx1, by1 = S * 0.455, S * 0.185, S * 0.875, S * 0.505
d.rounded_rectangle([bx0, by0, bx1, by1], radius=int(S * 0.105), fill=WHITE)
d.polygon([(S * 0.700, by1 - S * 0.012), (S * 0.760, S * 0.615),
           (S * 0.830, by1 - S * 0.012)], fill=WHITE)

# 前气泡：左下，白；外面套一圈底色，和后气泡分出缝
fx0, fy0, fx1, fy1 = S * 0.125, S * 0.345, S * 0.665, S * 0.755
pad = int(S * 0.022)
d.rounded_rectangle([fx0 - pad, fy0 - pad, fx1 + pad, fy1 + pad],
                    radius=int(S * 0.125), fill=GREEN)
d.rounded_rectangle([fx0, fy0, fx1, fy1], radius=int(S * 0.105), fill=WHITE)
d.polygon([(S * 0.255, fy1 - S * 0.02), (S * 0.185, S * 0.878),
           (S * 0.455, fy1 - S * 0.02)], fill=WHITE)

img.resize((256, 256), Image.LANCZOS).save(
    os.path.join(OUT, "app.ico"), format="ICO",
    sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (40, 40),
           (32, 32), (24, 24), (20, 20), (16, 16)])
img.resize((96, 96), Image.LANCZOS).save(os.path.join(OUT, "app.png"), format="PNG")
img.resize((256, 256), Image.LANCZOS).save(os.path.join(OUT, "icon_preview.png"), format="PNG")

# 真实尺寸对照：1x 一排 + 8x 放大一排
pairs = (16, 24, 32, 48)
W = sum(p * 8 + 12 for p in pairs) + 12
big = Image.new("RGB", (W, 48 * 8 + 60), (245, 246, 247))
x = 12
for px in pairs:
    t = img.resize((px, px), Image.LANCZOS)
    big.paste(t.resize((px * 8, px * 8), Image.NEAREST), (x, 12), t.resize((px * 8, px * 8), Image.NEAREST))
    one = t.resize((px * 8, px * 8), Image.NEAREST)
    big.paste(one, (x, 12), one)
    small = t.copy()
    big.paste(small.resize((px, px), Image.NEAREST), (x, 48 * 8 + 20), small)
    x += px * 8 + 12
big.save(os.path.join(OUT, "icon_small.png"), format="PNG")
print("ico bytes:", os.path.getsize(os.path.join(OUT, "app.ico")))
