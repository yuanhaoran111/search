# -*- coding: utf-8 -*-
"""
make_icon.py — 为「透明可审计的学术文献聚合检索工具」绘制快捷方式图标
思路：在 4 倍超采样画布上用 Pillow 画矢量风格图形，再缩回 1024，
      保证 16px 小尺寸下边缘依然干净。导出 PNG 全尺寸 + 多尺寸 ICO + 预览。
运行：python make_icon.py
"""
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OUT = Path(__file__).parent
S = 1024          # 逻辑画布
K = 4             # 超采样倍数
W = S * K

# ---------- 调色板（与工具界面同源：学术深蓝 + 琥珀警示 + 审计绿） ----------
BG_TOP    = (27, 75, 122)     # 深蓝
BG_BOTTOM = (13, 105, 116)    # 青绿
GLASS     = (30, 85, 134)     # 镜片内底色（比背景亮，像透光的玻璃）
PAPER     = (244, 239, 226)   # 文献文字行（米白）
AMBER     = (245, 166, 35)    # 琥珀（镜环 / 高亮命中行）
AMBER_DK  = (196, 126, 16)    # 琥珀暗边（厚度感）
GREEN     = (47, 191, 113)    # 审计绿徽章
GREEN_DK  = (31, 157, 88)
WHITE     = (255, 255, 255)
SHADOW    = (6, 22, 40)       # 投影色


def c(x):  # 逻辑坐标 -> 超采样坐标
    return int(round(x * K))


def rounded_line(draw, p1, p2, width, fill):
    """圆头粗线段（PIL 的 line 没有圆头，用两端圆点补）"""
    draw.line([p1, p2], fill=fill, width=width)
    r = width // 2
    for p in (p1, p2):
        draw.ellipse([p[0] - r, p[1] - r, p[0] + r, p[1] + r], fill=fill)


def build():
    img = Image.new("RGBA", (W, W), (0, 0, 0, 0))

    # ---------- 1. 圆角方形底 + 垂直渐变 ----------
    grad = Image.new("RGBA", (W, W))
    gd = ImageDraw.Draw(grad)
    for y in range(W):
        t = y / (W - 1)
        col = tuple(int(BG_TOP[i] + (BG_BOTTOM[i] - BG_TOP[i]) * t) for i in range(3)) + (255,)
        gd.line([(0, y), (W, y)], fill=col)
    mask = Image.new("L", (W, W), 0)
    ImageDraw.Draw(mask).rounded_rectangle([c(32), c(32), c(992), c(992)], radius=c(224), fill=255)
    img.paste(grad, (0, 0), mask)

    # ---------- 2. 顶部柔光（玻璃质感） ----------
    gloss = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    gg = ImageDraw.Draw(gloss)
    for y in range(c(560)):
        a = int(20 * (1 - y / c(560)) ** 2)
        gg.line([(0, y), (W, y)], fill=(255, 255, 255, a))
    img = Image.alpha_composite(img, Image.composite(gloss, Image.new("RGBA", (W, W), (0, 0, 0, 0)), mask))

    d = ImageDraw.Draw(img)

    # ---------- 3. 元素投影（先画模糊暗影，再画实体，制造层次） ----------
    sh = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sh)
    off = c(16)
    sd.ellipse([c(430 - 270) , c(430 - 270) + off, c(430 + 270), c(430 + 270) + off],
               fill=SHADOW + (110,))
    rounded_line(sd, (c(620), c(620) + off), (c(840), c(840) + off), c(100), SHADOW + (110,))
    sd.ellipse([c(800 - 118), c(250 - 118) + off, c(800 + 118), c(250 + 118) + off],
               fill=SHADOW + (110,))
    sh = sh.filter(ImageFilter.GaussianBlur(c(14)))
    sh.putalpha(Image.composite(sh.getchannel("A"), Image.new("L", (W, W), 0), mask))
    img = Image.alpha_composite(img, sh)
    d = ImageDraw.Draw(img)

    # ---------- 4. 放大镜：镜片 ----------
    cx, cy, r_out = c(430), c(430), c(270)
    d.ellipse([cx - r_out, cy - r_out, cx + r_out, cy + r_out], fill=AMBER_DK)          # 暗边
    ring = c(64)
    d.ellipse([cx - r_out + c(6), cy - r_out + c(6), cx + r_out - c(6), cy + r_out - c(6)], fill=AMBER)
    r_in = r_out - ring
    d.ellipse([cx - r_in, cy - r_in, cx + r_in, cy + r_in], fill=GLASS)                 # 玻璃底

    # 镜片内的“文献文字行”，裁剪进圆内；第三条琥珀色 = 短语精确命中
    lines_layer = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    ld = ImageDraw.Draw(lines_layer)
    rows = [(318, 250, PAPER), (392, 196, PAPER), (466, 236, AMBER), (540, 150, PAPER)]
    for y, wdt, col in rows:
        x0, x1, h = c(308), c(308 + wdt), c(30)
        ld.rounded_rectangle([x0, c(y), x1, c(y) + h], radius=h // 2, fill=col + (255,))
    clip = Image.new("L", (W, W), 0)
    ImageDraw.Draw(clip).ellipse([cx - r_in + c(10), cy - r_in + c(10),
                                  cx + r_in - c(10), cy + r_in - c(10)], fill=255)
    # 用 alpha 合成而非 paste：paste 会把透明像素的 alpha 也写进去，掏空玻璃底色
    lines_layer.putalpha(Image.composite(lines_layer.getchannel("A"),
                                         Image.new("L", (W, W), 0), clip))
    img = Image.alpha_composite(img, lines_layer)
    d = ImageDraw.Draw(img)

    # 镜片左上高光弧
    d.arc([cx - r_in + c(24), cy - r_in + c(24), cx + r_in - c(24), cy + r_in - c(24)],
          start=200, end=290, fill=(255, 255, 255, 90), width=c(14))

    # ---------- 5. 放大镜：手柄 ----------
    rounded_line(d, (c(618), c(618)), (c(838), c(838)), c(108), AMBER_DK)
    rounded_line(d, (c(612), c(612)), (c(830), c(830)), c(88), AMBER)

    # ---------- 6. 审计绿徽章 + 白色对勾 ----------
    bx, by, br = c(800), c(250), c(118)
    d.ellipse([bx - br, by - br, bx + br, by + br], fill=GREEN_DK)
    d.ellipse([bx - br + c(7), by - br + c(7), bx + br - c(7), by + br - c(7)], fill=GREEN)
    rounded_line(d, (c(748), c(252)), (c(786), c(292)), c(26), WHITE)
    rounded_line(d, (c(786), c(292)), (c(858), c(206)), c(26), WHITE)

    # ---------- 7. 缩回 1024 并导出 ----------
    final = img.resize((S, S), Image.LANCZOS)
    final.save(OUT / "app_icon.png")

    sizes_dir = OUT / "icon_sizes"
    sizes_dir.mkdir(exist_ok=True)
    for s in (512, 256, 128, 64, 48, 32, 24, 16):
        final.resize((s, s), Image.LANCZOS).save(sizes_dir / f"icon_{s}.png")

    final.save(OUT / "app_icon.ico",
               sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])

    # 小尺寸拼版检查图（16/24/32/48/64 并排，浅底与深底各一张）
    for name, bg, label_col in (("small_check_light.png", (245, 245, 245, 255), (60, 60, 60, 255)),
                                ("small_check_dark.png", (24, 28, 34, 255), (210, 214, 220, 255))):
        strip = Image.new("RGBA", (760, 120), bg)
        sd2 = ImageDraw.Draw(strip)
        x = 20
        for s in (16, 24, 32, 48, 64):
            ic = final.resize((s, s), Image.LANCZOS)
            strip.paste(ic, (x, 20 + (64 - s) // 2), ic)
            sd2.text((x, 95), f"{s}px", fill=label_col)
            x += s + 44
        strip.save(OUT / "icon_sizes" / name)

    print("OK ->", OUT / "app_icon.png", "|", OUT / "app_icon.ico")
    print("sizes:", sorted(p.name for p in sizes_dir.glob("icon_*.png")))


if __name__ == "__main__":
    build()