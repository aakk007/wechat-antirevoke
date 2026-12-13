# -*- coding: utf-8 -*-
"""生成 app.ico / app.png —— 微信绿底 + 双气泡 + 撤回箭头。

一眼看出跟微信有关；小尺寸只留"绿底 + 白气泡"两件事，斜箭头在大尺寸才看得清。
"""
import math
import os
from PIL import Image, ImageDraw, ImageFilter

OUT = os.path.dirname(os.path.abspath(__file__))
S = 1024
CY = S / 2.0

TOP = (0x10, 0xB0, 0x60)
BOT = (0x07, 0x8A, 0x47)
ARROW = (0x0A, 0x8F, 0x4A)
WHITE = (255, 255, 255)


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
grad = Image.new("RGB", (S, S))
gd = ImageDraw.Draw(grad)
for y in range(S):
    gd.line([(0, y), (S, y)], fill=lerp(TOP, BOT, (y / (S - 1)) ** 1.1))

mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * 0.225), fill=255)
img.paste(grad, (0, 0), mask)

# 顶部柔光
glow = Image.new("L", (S, S), 0)
gr = ImageDraw.Draw(glow)
for i in range(int(S * 0.4)):
    gr.line([(0, i), (S, i)], fill=int(52 * (1 - i / (S * 0.4)) ** 2))
glow = glow.filter(ImageFilter.GaussianBlur(S * 0.02))
white = Image.new("RGBA", (S, S), WHITE + (255,))
white.putalpha(glow)
img.alpha_composite(Image.composite(white, Image.new("RGBA", (S, S), (0, 0, 0, 0)), mask))

# 细亮边
edge = Image.new("RGBA", (S, S), (0, 0, 0, 0))
ed = ImageDraw.Draw(edge)
ed.rounded_rectangle([1, 1, S - 2, S - 2], radius=int(S * 0.223),
                     outline=WHITE + (44,), width=6)
ed.rounded_rectangle([6, 6, S - 7, S - 7], radius=int(S * 0.214),
                     outline=WHITE + (70,), width=3)
img.alpha_composite(edge)

# 后气泡：右上角，半透明白，做出"对话"的层次
back = Image.new("RGBA", (S, S), (0, 0, 0, 0))
bd = ImageDraw.Draw(back)
bd.rounded_rectangle([S * 0.505, S * 0.205, S * 0.855, S * 0.475],
                     radius=int(S * 0.085), fill=WHITE + (128,))
bd.polygon([(S * 0.760, S * 0.468), (S * 0.812, S * 0.560), (S * 0.690, S * 0.468)],
           fill=WHITE + (128,))
img.alpha_composite(back)

# 前气泡：左下，实白
front = Image.new("RGBA", (S, S), (0, 0, 0, 0))
fd = ImageDraw.Draw(front)
fx0, fy0, fx1, fy1 = S * 0.175, S * 0.375, S * 0.665, S * 0.775
fd.rounded_rectangle([fx0, fy0, fx1, fy1], radius=int(S * 0.105), fill=WHITE + (255,))
fd.polygon([(S * 0.300, fy1 - S * 0.012),
            (S * 0.245, S * 0.900),
            (S * 0.420, fy1 - S * 0.012)], fill=WHITE + (255,))
img.alpha_composite(front)

# 气泡上一道斜杠：撤回被拦
acx, acy = (fx0 + fx1) / 2.0, (fy0 + fy1) / 2.0
half = S * 0.175
w = int(S * 0.062)
bar = Image.new("RGBA", (S, S), (0, 0, 0, 0))
sd = ImageDraw.Draw(bar)
x0, y0 = acx - half, acy - half
x1, y1 = acx + half, acy + half
sd.line([(x0, y0), (x1, y1)], fill=ARROW + (255,), width=w)
for cx, cy in ((x0, y0), (x1, y1)):
    sd.ellipse([cx - w / 2, cy - w / 2, cx + w / 2, cy + w / 2], fill=ARROW + (255,))
img.alpha_composite(bar)

img.resize((256, 256), Image.LANCZOS).save(
    os.path.join(OUT, "app.ico"), format="ICO",
    sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)])
img.resize((96, 96), Image.LANCZOS).save(os.path.join(OUT, "app.png"), format="PNG")
img.resize((256, 256), Image.LANCZOS).save(os.path.join(OUT, "icon_preview.png"), format="PNG")

print("ico bytes:", os.path.getsize(os.path.join(OUT, "app.ico")))
for px in (16, 24, 32, 48):
    img.resize((px, px), Image.LANCZOS).save(
        os.path.join(OUT, "icon_%d.png" % px), format="PNG")
print("small previews written")
