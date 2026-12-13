# -*- coding: utf-8 -*-
"""app.ico / app.png —— 微信绿气泡 + 白斜杠。

不画圆角方块底板（模板化的"AI 应用图标"都长那样），直接画气泡本体；
纯平涂两色，加一圈深绿描边，白底和深色任务栏上都立得住。
"""
import os
from PIL import Image, ImageDraw

OUT = os.path.dirname(os.path.abspath(__file__))
S = 1024

GREEN = (0x12, 0xB0, 0x5E, 255)
EDGE = (0x0B, 0x8A, 0x49, 255)
WHITE = (255, 255, 255, 255)

img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)

x0, y0, x1, y1 = S * 0.075, S * 0.135, S * 0.925, S * 0.745
r = int(S * 0.185)
tail = [(S * 0.255, y1 - S * 0.02), (S * 0.175, S * 0.945), (S * 0.445, y1 - S * 0.02)]

# 描边：先画大一号的深绿，再把亮绿盖上去
pad = int(S * 0.016)
d.rounded_rectangle([x0 - pad, y0 - pad, x1 + pad, y1 + pad], radius=r + pad, fill=EDGE)
d.polygon([(tail[0][0] - pad, tail[0][1]), (tail[1][0], tail[1][1] + pad),
           (tail[2][0] + pad, tail[2][1])], fill=EDGE)

d.rounded_rectangle([x0, y0, x1, y1], radius=r, fill=GREEN)
d.polygon(tail, fill=GREEN)

# 白斜杠：撤回被拦
w = int(S * 0.078)
sx0, sy0 = S * 0.318, S * 0.262
sx1, sy1 = S * 0.682, S * 0.618
d.line([(sx0, sy0), (sx1, sy1)], fill=WHITE, width=w)
for cx, cy in ((sx0, sy0), (sx1, sy1)):
    d.ellipse([cx - w / 2, cy - w / 2, cx + w / 2, cy + w / 2], fill=WHITE)

img.resize((256, 256), Image.LANCZOS).save(
    os.path.join(OUT, "app.ico"), format="ICO",
    sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)])
img.resize((96, 96), Image.LANCZOS).save(os.path.join(OUT, "app.png"), format="PNG")
img.resize((256, 256), Image.LANCZOS).save(os.path.join(OUT, "icon_preview.png"), format="PNG")

# 小尺寸放大对比图，看 16px 还认不认得出
strip = Image.new("RGB", (16 * 8 + 32 * 8 + 48 * 8 + 60, 48 * 8), (245, 246, 247))
x = 10
for px in (16, 32, 48):
    t = img.resize((px, px), Image.LANCZOS).resize((px * 8, px * 8), Image.NEAREST)
    strip.paste(t, (x, 10), t)
    x += px * 8 + 10
strip.save(os.path.join(OUT, "icon_small.png"), format="PNG")
print("ico bytes:", os.path.getsize(os.path.join(OUT, "app.ico")))
