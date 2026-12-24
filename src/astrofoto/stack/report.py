"""Native-scale comparisons and sky measurements for a stacked exposure."""

import os
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ..imaging import ICC, blur, coords, lum, pil_image
from .render import finish


def comparison(out, settings, names, best, data, final):
    """Same scale across columns. The lower row uses native, unscaled samples."""
    mm, iso, speed, fnum = settings
    panel = 528
    pad = 40
    gap = 16
    width = 2 * pad + panel * 3 + gap * 2
    board = Image.new("RGB", (width, 1004), "#101216")
    draw = ImageDraw.Draw(board)
    fontdir = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    chinese = all((fontdir / name).is_file() for name in ("msyh.ttc", "msyhbd.ttc"))

    def font(size, bold=False):
        if chinese:
            return ImageFont.truetype(str(fontdir / ("msyhbd.ttc" if bold else "msyh.ttc")), size)
        return ImageFont.load_default(size=size)

    def label(x, y, s, sz, colour="#ebeff5", bold=False, anchor="lt"):
        draw.text((x, y), s, font=font(sz, bold), fill=colour, anchor=anchor)

    label(pad, 31, f"{mm:g} mm", 36, bold=True)
    label(
        width - pad,
        41,
        f"F{fnum:g}     1/{speed:g} s     ISO {iso}      /      {names[0].stem} – {names[-1].stem}",
        23,
        "#b9c3d0",
        anchor="rt",
    )
    draw.line((pad, 90, width - pad, 90), fill="#414750", width=1)
    n = data["n"]
    titles = (
        ("单张", "加权堆栈", "锐化与调色")
        if chinese
        else ("Single frame", "Weighted stack", "Sharpened and graded")
    )
    subs = (names[best].stem, f"{n} / {len(names)}", "16-bit TIFF")
    r = data["radius"]
    side = len(final)
    k = side // 2
    h = round(r * 1.15)
    # Region crosses a ray system, smooth maria and textured crater walls.
    cy = k + round(0.18 * r)
    cx = k + round(0.20 * r)
    xx = min(max(0, cx - panel // 2), side - panel)
    yy = min(max(0, cy - 126), side - 252)
    for i, a in enumerate((data["single"], data["stack"], final)):
        x = pad + i * (panel + gap)
        label(x, 114, titles[i], 25, "#f4e1bf" if i == 2 else "#f1f4f8", True)
        label(x + panel, 119, subs[i], 19, "#a7b0bb", anchor="rt")
        tile = pil_image(a[k - h : k + h, k - h : k + h]).resize(
            (panel, panel), Image.Resampling.LANCZOS
        )
        board.paste(tile, (x, 159))
        board.paste(pil_image(a[yy : yy + 252, xx : xx + panel]), (x, 708))
    label(
        pad,
        975,
        "下排为原尺寸局部裁切（1∶1）" if chinese else "Lower row: native pixel crops (1:1)",
        16,
        "#b6bdc7",
    )
    board.save(out, icc_profile=ICC)


def sky_noise(a, r):
    """Relative high-frequency sky variation, not an absolute camera SNR estimate."""
    z = lum(a)
    x, y = coords(len(z))
    rr = np.hypot(x - len(z) // 2, y - len(z) // 2)
    ring = (rr > r * 1.12) & (rr < r * 1.30)
    hp = (z - blur(z, 1.35))[ring]
    return float(np.median(abs(hp - np.median(hp))) * 1.4826 * 255)


def control(target, settings, paths, data, final, strength):
    """Apply the same post-processing recipe to the best native, unwarped exposure."""
    mm, iso, _, _ = settings
    one = finish(data["single"], data["radius"], iso, strength)
    n = len(one)
    half = min(n // 2, round(1.125 * data["radius"]))
    a = n // 2 - half
    b = n // 2 + half
    width = 2 * half
    board = Image.new("RGB", (2 * width + 88, width + 128), "#101216")
    draw = ImageDraw.Draw(board)
    f = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "msyh.ttc"
    chinese = f.is_file()

    def font(size):
        return ImageFont.truetype(str(f), size) if chinese else ImageFont.load_default(size=size)

    single_name = paths[data["best"]].stem
    for i, img in enumerate((one, final)):
        x = 32 + i * (width + 24)
        board.paste(pil_image(img[a:b, a:b]), (x, 86))
        text = (
            ("单张   " + single_name, f"堆栈   {data['n']} 张")
            if chinese
            else (single_name, f"Stack of {data['n']}")
        )[i]
        draw.text((x, 28), text, font=font(32), fill="#f4e1bf", anchor="lt")
        draw.text(
            (x + width, 33), f"{mm:g} mm    ISO {iso}", font=font(25), fill="#b9c3d0", anchor="rt"
        )
    caption = (
        "两边使用相同的锐化和调色参数，均为原尺寸裁切。"
        if chinese
        else "Native crops with identical sharpening and tone settings."
    )
    draw.text((32, width + 99), caption, font=font(18), fill="#b9c3d0", anchor="lt")
    board.save(target / "same_settings.png", icc_profile=ICC)
