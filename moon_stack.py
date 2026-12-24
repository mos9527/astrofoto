# /// script
# requires-python = ">=3.11,<3.15"
# dependencies = ["numpy>=2.0,<3", "opencv-python-headless>=4.10,<6", "tifffile>=2024.1", "pillow>=10.3"]
# ///
"""将一组包含完整月盘的 Sony ARW 连拍照片配准、堆栈并锐化。"""

from __future__ import annotations

import argparse
import csv
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import cv2 as cv
import numpy as np
import tifffile as tif
from PIL import Image, ImageCms, ImageDraw, ImageFont

cv.setNumThreads(min(6, os.cpu_count() or 2))
ICC = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
F = np.float32


def metadata(path):
    try:
        with tif.TiffFile(path) as t:
            d = t.pages[0].tags[34665].value
            focal = d["FocalLength"]
            speed = d["ExposureTime"]
            aperture = d["FNumber"]
            return (
                round(focal[0] / focal[1], 2),
                int(d["ISOSpeedRatings"]),
                round(speed[1] / speed[0], 2),
                round(aperture[0] / aperture[1], 1),
            )
    except (KeyError, IndexError, TypeError, ValueError, ZeroDivisionError) as e:
        raise ValueError(f"{path.name} 的 EXIF 无法读取，请检查焦距、ISO、快门和光圈") from e


def find_darktable(explicit=None):
    dt = (
        explicit
        or shutil.which("darktable-cli")
        or (
            Path(os.environ.get("ProgramFiles", "C:/Program Files"))
            / "darktable/bin/darktable-cli.exe"
        )
    )
    if not Path(dt).is_file():
        raise FileNotFoundError("找不到 darktable-cli，请用 --darktable 指定其可执行文件路径")
    return str(Path(dt).resolve())


def decode(paths, root, exe):
    """Only feed copies to darktable. Isolate its database, settings and cache."""
    # Cache keys include all source content and the development version.
    stat = Path(exe).stat()
    version = f"srgb-v1-{stat.st_size}-{stat.st_mtime_ns}".encode()
    root.mkdir(parents=True, exist_ok=True)
    ready = []
    missing = []
    for path in paths:
        h = hashlib.sha256(version)
        with path.open("rb") as f:
            while chunk := f.read(2**20):
                h.update(chunk)
        target = root / (path.stem + "-" + h.hexdigest()[:20] + ".tif")
        ready.append(target)
        if not target.exists():
            missing.append((path, target))
    if not missing:
        return ready
    with tempfile.TemporaryDirectory(dir=root) as w:
        tmp = Path(w).resolve()
        for name in ("src", "export", "prefs", "cache"):
            (tmp / name).mkdir()
        for path, _ in missing:
            shutil.copyfile(path, tmp / "src" / path.name)
        print(f"darktable 正在将 {len(missing)} 张 ARW 显影为 16 位 sRGB TIFF", flush=True)
        # Relative paths avoid darktable's Windows backslash expansion.
        cmd = [
            exe,
            "src",
            "export",
            "--out-ext",
            "tif",
            "--apply-custom-presets",
            "false",
            "--icc-type",
            "SRGB",
            "--core",
            "--configdir",
            "prefs",
            "--cachedir",
            "cache",
            "--disable-opencl",
            "--conf",
            "plugins/imageio/format/tiff/bpp=16",
            "--conf",
            "plugins/imageio/format/tiff/compress=0",
            "--conf",
            "write_sidecar_files=never",
        ]
        subprocess.run(cmd, cwd=tmp, check=True)
        files = {
            f.stem.upper(): f
            for f in (tmp / "export").iterdir()
            if f.suffix.lower() in (".tif", ".tiff")
        }
        for src, target in missing:
            f = files.get(src.stem.upper())
            if f is None:
                raise RuntimeError(f"darktable export for {src.name} missing")
            with tif.TiffFile(f) as t:
                p = t.pages[0]
                if p.dtype != np.uint16 or p.samplesperpixel != 3 or p.compression != 1:
                    raise ValueError(f"Expected uncompressed 16-bit RGB: {f.name}")
                if max(o + n for o, n in zip(p.dataoffsets, p.databytecounts)) > f.stat().st_size:
                    raise ValueError(f"Incomplete TIFF: {f.name}")
            f.replace(target)
    return ready


def blur(a, s):
    return cv.GaussianBlur(a, (0, 0), s)


def lum(a):
    return cv.transform(a, np.array([[0.2126, 0.7152, 0.0722]], F))


def unit(a):
    return np.clip(a, 0, 1)


def smooth(a):
    b = unit(a)
    return b * b * (3 - 2 * b)


def linear(a):
    return np.where(a <= 0.04045, a / 12.92, ((a + 0.055) / 1.055) ** 2.4)


def srgb(a):
    a = np.maximum(a, 0)
    return np.where(a <= 0.0031308, 12.92 * a, 1.055 * a ** (1 / 2.4) - 0.055)


def disc(tiff):
    """Locate the bright component, then measure its contour on the green channel."""
    a = tif.memmap(tiff, mode="r")
    tiny = blur(a[::6, ::6, 1].astype(F), 1.3)
    level = 0.50 * (np.percentile(tiny, 99.85) + np.median(tiny))
    contours, _ = cv.findContours(
        (tiny > level).astype("uint8"), cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE
    )
    if not contours or max(map(cv.contourArea, contours)) <= 0:
        raise ValueError(f"{tiff.name} 中没有检测到明亮月盘")
    region = max(contours, key=cv.contourArea)
    m = cv.moments(region)
    x, y = [round(6 * m[k] / m["m00"]) for k in ("m10", "m01")]
    radius = (m["m00"] / np.pi) ** 0.5 * 6
    if radius < 90 or radius > 1150:
        raise ValueError(f"{tiff.name} 需要半径在 90 至 1150 像素之间的完整月盘")
    pad = int(1.23 * radius)
    if min(x, y, a.shape[1] - x, a.shape[0] - y) < pad:
        raise ValueError(f"{tiff.name} 中月亮太靠近边缘，请移除该帧")
    cut = blur(a[y - pad : y + pad, x - pad : x + pad, 1].astype(F), 1.65)
    # Each radial spoke finds the steepest negative gradient near the limb.
    ang = np.linspace(0, 2 * np.pi, 720, endpoint=False, dtype=F)[:, None]
    cs, sn = np.cos(ang), np.sin(ang)
    rad = np.arange(0.87 * radius, 1.14 * radius, 0.5, dtype=F)[None, :]
    lines = cv.remap(cut, pad + cs * rad, pad + sn * rad, cv.INTER_LINEAR)
    limb = rad[0, np.argmax(lines[:, :-6] - lines[:, 6:], axis=1) + 3]
    mat = np.column_stack((cs, sn, np.ones(len(cs))))
    use = np.ones(len(cs), bool)
    for _ in range(3):
        fit = np.linalg.lstsq(mat[use], limb[use], rcond=None)[0]
        use = np.abs(limb - mat @ fit) < max(5.0, 0.023 * radius)
        if use.sum() < len(ang) // 2:
            raise ValueError(f"{tiff.name} 的月缘不完整，请检查云层、裁切或曝光")
    return x + fit[0], y + fit[1], fit[2]


def crop(tiff, center, side):
    a = tif.memmap(tiff, mode="r")
    x, y = map(round, center[:2])
    h = side // 2
    if min(x, y, a.shape[1] - x, a.shape[0] - y) < h:
        raise ValueError(f"{tiff.name}: crop exceeds source dimensions")
    return a[y - h : y + h, x - h : x + h].astype(F) / 65535


def coords(n):
    return np.meshgrid(np.arange(n, dtype=F), np.arange(n, dtype=F))


def remap(a, x, y, method=cv.INTER_LANCZOS4):
    return cv.remap(
        a,
        x.astype(F, copy=False),
        y.astype(F, copy=False),
        method,
        borderMode=cv.BORDER_REFLECT_101,
    )


def feature(im, radius):
    # The rim has enormous contrast. Suppress it so that the terrain drives registration.
    n = len(im)
    x, y = coords(n)
    r = np.hypot(x - n // 2, y - n // 2)
    band = blur(im, 1.35) - blur(im, 6.2)
    return band * smooth((radius * 0.96 - r) / 15)


def offset(ref, mov, x, y, half, search):
    """Subpixel maximum of normalized correlation, ref -> source coordinates."""
    x, y = round(x), round(y)
    b = half + search
    tpl = ref[y - half : y + half, x - half : x + half]
    win = mov[y - b : y + b, x - b : x + b]
    z = cv.matchTemplate(win, tpl, cv.TM_CCORR_NORMED)
    _, q, _, (i, j) = cv.minMaxLoc(z)
    if not (0 < i < 2 * search and 0 < j < 2 * search):
        return i - search, j - search, 0.0

    def sub(a, b, c):
        return float(np.clip(0.5 * (a - c) / min(-1e-8, a + c - 2 * b), -0.65, 0.65))

    return (
        i - search + sub(z[j, i - 1], z[j, i], z[j, i + 1]),
        j - search + sub(z[j - 1, i], z[j, i], z[j + 1, i]),
        q,
    )


def map_disc(ref, mov, radius, side):
    """Match overlapping patches, fit a robust similarity, then smooth local residuals."""
    k = len(ref) // 2
    dx, dy, score = offset(ref, mov, k, k, int(0.62 * radius), 22)
    if score < 0.15:
        raise ValueError(f"配准相关性过低（{score:.2f}），请检查组内是否混入其他照片")
    step = max(28, round(radius / 5.6))
    half = round(step * 0.90)
    grid = np.arange(-5, 6) * step
    points = []
    for y in grid:
        for x in grid:
            if np.hypot(x, y) > 0.90 * radius:
                continue
            tx, ty, q = offset(ref, mov, k + x, k + y, half, 12)
            if q > 0.18 and np.hypot(tx - dx, ty - dy) < 7:
                points.append((x, y, tx, ty, q))
    if len(points) < 8:
        raise ValueError("月面共同特征不足，无法配准")
    px, py, du, dv, conf = np.array(points).T
    # Weighted least squares for translation, small angle and scale about the disc centre.
    C = np.stack([np.ones_like(px), np.zeros_like(px), px, -py], axis=1)
    D = np.stack([np.zeros_like(px), np.ones_like(px), py, px], axis=1)
    w = conf**2
    for _ in range(5):
        A = np.vstack([C, D])
        wt = np.sqrt(np.tile(w, 2))
        fit = np.linalg.lstsq(A * wt[:, None], np.r_[du, dv] * wt, rcond=None)[0]
        ex, ey = du - C @ fit, dv - D @ fit
        w = conf**2 / (1 + (np.hypot(ex, ey) / 1.4) ** 2)
    # Estimate the small, spatially smooth residual at a coarse grid of knots.
    nodes = np.linspace(-side / 2, side / 2, 41)
    X, Y = np.meshgrid(nodes, nodes)
    dist2 = (X[..., None] - px) ** 2 + (Y[..., None] - py) ** 2
    W = np.exp(-dist2 / (2 * (0.88 * step) ** 2)) * w

    def correct(e):
        field = (W @ e) / (W.sum(axis=2) + 0.56)
        return cv.resize(field.astype(F), (side, side), interpolation=cv.INTER_CUBIC)

    x, y = coords(side)
    u, v = x - side // 2, y - side // 2
    a, b, s, t = fit.astype(F)
    mx = x + a + s * u - t * v + correct(ex)
    my = y + b + s * v + t * u + correct(ey)
    stats = (
        score,
        len(points),
        float(a),
        float(b),
        float(s),
        float(t),
        float(np.median(np.hypot(ex, ey))),
    )
    return mx, my, stats


def prepare(files):
    centers = [disc(f) for f in files]
    r = float(np.median([c[2] for c in centers]))
    if max(abs(c[2] - r) for c in centers) > 0.025 * r:
        raise ValueError("组内月盘尺寸差异过大，请检查焦距、遮挡和误检")
    side = max(1536, int(np.ceil(3.2 * r / 64)) * 64)
    n = int(np.ceil((2 * r + 96) / 64)) * 64
    # Trim excess sky when a handheld burst is off-centre. Keep the sky measurement ring.
    for path, (cx, cy, _) in zip(files, centers):
        with tif.TiffFile(path) as t:
            h, w = t.pages[0].shape[:2]
        border = min(round(cx), w - round(cx), round(cy), h - round(cy))
        side = min(side, 64 * (border // 32))
        if side < max(n, 528, 2.65 * r):
            raise ValueError(f"{path.name} 中月盘离边缘太近，请移除该帧")
    print(f"月盘直径约 {2 * r:.1f} 像素，正在配准 {len(files)} 帧", flush=True)
    grey = [lum(crop(f, c, n)) for f, c in zip(files, centers)]
    feats = [feature(g, r) for g in grey]
    k = n // 2
    x, y = coords(n)
    # Average after coarse alignment to avoid pinning the map to a noisy single frame.
    targets = []
    for f in feats:
        dx, dy, q = offset(feats[0], f, k, k, int(0.62 * r), 22)
        if q < 0.14:
            raise ValueError("初次配准失败，请检查是否属于同一组连拍")
        targets.append(remap(f, x + dx, y + dy, cv.INTER_CUBIC))
    ref = np.mean(targets, axis=0)
    print("正在评估月面细节和配准质量", flush=True)
    stats, aligned = [], []
    for g, f in zip(grey, feats):
        mx, my, info = map_disc(ref, f, r, n)
        a = remap(g, mx, my)
        aligned.append(a)
        stats.append(info)
    # Leave-one-out covariance: shared high-frequency terrain counts, random noise does not.
    mask = np.hypot(x - k, y - k) < r * 0.89
    med = np.array([np.median(a[mask]) for a in aligned])
    if np.any(med <= 0) or not np.isfinite(med).all():
        raise ValueError("无法归一化月面亮度，请检查曝光")
    band = np.array([((blur(a, 0.82) - blur(a, 2.85)) / m)[mask] for a, m in zip(aligned, med)])
    total = band.sum(axis=0)
    sharp = np.array([float(np.dot(b, total - b)) for b in band])
    if not np.isfinite(sharp).all() or sharp.max() <= 0:
        raise ValueError("组内共同月面细节不足")
    sharp = np.maximum(sharp / sharp.max(), 0)
    return centers, r, side, ref, feats, stats, med, sharp, aligned


def limb_adjust(aligned, r, weights):
    """Match each actual limb to the common observed profile, never to a synthetic circle."""
    angles = np.linspace(0, 2 * np.pi, 720, endpoint=False, dtype=F)[:, None]
    rad = r + np.arange(-18.0, 18.0, 0.25, dtype=F)[None, :]
    ox = len(aligned[0]) // 2 + np.cos(angles) * rad
    oy = len(aligned[0]) // 2 + np.sin(angles) * rad

    def profile(g):
        z = remap(g, ox, oy, cv.INTER_LINEAR)
        d = z[:, :-6] - z[:, 6:]
        return d / np.sqrt(np.sum(d * d, axis=1, keepdims=True) + 1e-6)

    fields = np.stack([profile(g) for g in aligned])
    common = np.average(fields, weights=weights, axis=0).astype(F)
    offsets = []
    for f in fields:
        costs = np.stack(
            [
                (common[:, 16:-16] * f[:, 16 + i : len(f[0]) - 16 + i]).sum(axis=1)
                for i in range(-15, 16)
            ],
            axis=1,
        )
        costs = cv.GaussianBlur(
            np.pad(costs, ((15, 15), (0, 0)), mode="wrap"), (1, 25), 0, sigmaY=3.0
        )[15:-15]
        d = (np.argmax(costs, axis=1) - 15).astype(F) * 0.25
        d = np.convolve(np.pad(d, 4, mode="wrap"), np.ones(9) / 9, mode="valid")
        offsets.append(d)
    return (offsets - np.average(offsets, weights=weights, axis=0)).astype(F)


def refine_limb(mx, my, r, offsets):
    x, y = coords(len(mx))
    x -= len(mx) // 2
    y -= len(mx) // 2
    mag, ang = cv.cartToPolar(x, y)
    p = ang * (len(offsets) / (2 * np.pi))
    i = p.astype(np.int32)
    frac = p - i.astype(F)
    adj = offsets[i % len(offsets)] * (1 - frac) + offsets[(i + 1) % len(offsets)] * frac
    factor = adj * np.exp(-0.5 * ((mag - r) / 29.0) ** 2) / np.maximum(1.0, mag)
    return mx + factor * x, my + factor * y


def refine_terrain(aligned, weights, r, side):
    """Second, finer pass on low-noise material, constrained by neighbouring patches."""
    k = len(aligned[0]) // 2
    idx = np.flatnonzero(weights)
    step = max(20, round(r / 12.0))
    half = round(step * 1.05)
    limit = 12
    bands = {i: blur(aligned[i], 0.86) - blur(aligned[i], 3.8) for i in idx}
    ref = sum(bands[i] * F(weights[i]) for i in idx)
    grids = {}
    x, y = coords(side)
    x -= side // 2
    y -= side // 2
    taper = smooth((0.955 - np.hypot(x, y) / r) / 0.10)
    for i, b in bands.items():
        grid = np.zeros((limit * 2 + 1, limit * 2 + 1, 3), F)
        for jj in range(-limit, limit + 1):
            for ii in range(-limit, limit + 1):
                u, v = ii * step, jj * step
                if np.hypot(u, v) > 0.87 * r:
                    continue
                dx, dy, q = offset(ref, b, k + u, k + v, half, 5)
                if q < 0.35 or np.hypot(dx, dy) > 3.6:
                    continue
                grid[jj + limit, ii + limit] = np.array([dx, dy, 1.0]) * q**2
        grid = blur(grid, 0.64)
        grids[i] = grid[:, :, :2] / (0.045 + grid[:, :, 2:])
    common = sum(grids[i] * F(weights[i]) for i in idx)

    # Only expand one full-resolution displacement field at a time.
    def field(i):
        return (
            remap(grids[i] - common, x / step + limit, y / step + limit, cv.INTER_CUBIC)
            * taper[..., None]
        )

    return field


def stack_burst(files, iso, cutoff=None, *, sources=None):
    sources = files if sources is None else sources
    centers, r, side, ref, feats, stats, med, sharp, aligned = prepare(files)
    # The high ISO burst benefits from keeping more frames.
    cutoff = (0.70 if iso >= 6400 else 0.82) if cutoff is None else cutoff
    scatter = np.array([row[-1] for row in stats])
    accepted = (sharp >= cutoff) & (scatter <= 1.30)
    if accepted.sum() < 3:
        print("通过阈值的帧少于 3 张，补入综合评分靠前的帧，请核对 frames.csv")
        candidates = np.argsort(sharp / (1 + 0.2 * scatter))[::-1]
        accepted[candidates[: min(3, len(files))]] = True
    weight = accepted * sharp**2.5 / (1 + 0.20 * scatter**2)
    weight /= weight.sum()
    best = int(np.argmax(sharp * accepted))
    single = crop(files[best], centers[best], side)
    print(
        "参照",
        sources[best].name,
        "  入选帧及权重",
        ", ".join(f"{f.stem} ({w * 100:.1f}%)" for f, w in zip(sources, weight) if w),
        flush=True,
    )
    selected = np.flatnonzero(weight > 0)
    corrections = limb_adjust(aligned, r, weight)
    fine = refine_terrain(aligned, weight, r, side) if iso < 6400 else None
    del aligned
    # Store the registered RGB crops at 16 bits. Perform final reductions in strips.
    frames = np.empty((len(selected), side, side, 3), np.uint16)
    for j, i in enumerate(selected):
        mx, my, _ = map_disc(ref, feats[i], r, side)
        mx, my = refine_limb(mx, my, r, corrections[i])
        if fine is not None:
            delta = fine(i)
            mx += delta[:, :, 0]
            my += delta[:, :, 1]
            del delta
        a = remap(crop(files[i], centers[i], side), mx, my)
        frames[j] = np.rint(65535 * unit(a)).astype(np.uint16)
    wt = weight[selected, None, None, None].astype(F)
    gains = (linear(med[best]) / linear(med[selected])).astype(F)[:, None, None, None]
    stack = np.empty_like(single)
    for y in range(0, side, 64):
        v = linear(frames[:, y : y + 64].astype(F) / 65535) * gains
        mean = np.sum(wt * v, axis=0)
        # Reject gross RGB outliers without injecting colour around the limb.
        if len(v) >= 5:
            var = np.sum(wt * (v - mean) ** 2, axis=0)
            excess = np.max((v - mean) ** 2 / (var + 1.0e-7), axis=3, keepdims=True)
            robust = wt * np.minimum(1.0, 6.25 / np.maximum(excess, 0.01))
            mean = np.sum(robust * v, axis=0) / np.sum(robust, axis=0)
        stack[y : y + 64] = unit(srgb(mean))
    info = []
    for f, c, st, l, q, w in zip(sources, centers, stats, med, sharp, weight):
        info.append(
            [
                f.name,
                *np.round(c, 3),
                round(float(l), 5),
                round(st[0], 5),
                st[1],
                *np.round(st[2:], 6),
                round(float(q), 5),
                round(float(w), 7),
            ]
        )
    return {
        "centers": centers,
        "radius": r,
        "best": best,
        "n": len(selected),
        "single": single,
        "stack": stack,
        "info": info,
        "weights": weight,
    }


def sky_look(rgb, high):
    # Gentle contrast and colour on the cloud glow; retain the original sky structure.
    if not high:
        return 0.8 * rgb
    scaled = (rgb - 0.018) * np.array([1.21, 1.23, 1.32], F) + 0.008
    glow = np.array([0.41, 0.50, 0.59], F) * np.maximum(scaled - 0.025, 0.0)
    return unit(scaled + glow * smooth((0.38 - scaled) / 0.21))


def finish(rgb, radius, iso, strength=1.0):
    """Conservative luminance deconvolution with scale-selective contrast and limb guards."""
    high = iso >= 6400
    n = len(rgb)
    x, y = coords(n)
    r = np.hypot(x - n // 2, y - n // 2)
    z = lum(rgb)
    mid = float(np.median(z[r < radius * 0.89]))
    sky = float(np.median(z[(r > radius * 1.07) & (r < radius * 1.23)]))
    threshold = sky + 0.39 * (mid - sky)
    inside = (blur(z, 1.0) > threshold).astype("uint8")
    dist = cv.distanceTransform(inside, cv.DIST_L2, 5)
    guard = smooth((dist - 2.0) / 6.0)
    # Work on linear-light luminance. Dampen high-frequency noise before the iterations.
    orig = blur(z, 1.02 if high else 0.53)
    linear_y = linear(orig) + 0.001
    est = linear_y.copy()
    sigma = 1.80 if high else 1.55
    for _ in range(9 if high else 17):
        ratio = linear_y / np.maximum(blur(est, sigma), 1.0e-5)
        est *= blur(ratio, sigma)
    fine = srgb(est - 0.001) - orig
    fine = np.clip(fine, -0.055, 0.055) * guard
    # Bandpass enhancements. Larger kernels have a wider taper at the limb.
    detail = (1.52 if high else 1.69) * fine
    for s1, s2, amount in (
        (1.5, 3.5, 0.85),
        (3.5, 8.0, 0.83),
        (8.0, 19.0, 0.67),
        (19.0, 36.0, 0.34),
    ):
        band = blur(orig, s1) - blur(orig, s2)
        detail += amount * band * smooth((dist - 1.55 * s2) / max(4.0, s2))
    detail = 0.13 * np.tanh(detail / 0.13)
    # Match midtones while keeping highlight headroom.
    new = 0.59 * (orig / mid) ** (1.33 if high else 1.86)
    new += strength * (1.18 if high else 1.42) * detail
    new = np.where(new > 0.84, 0.84 + 0.15 * np.tanh((new - 0.84) / 0.15), new)
    chroma = blur(rgb - z[..., None], 5.2 if high else 3.1)
    lunar = new[..., None] + (1.10 if high else 1.8) * chroma * guard[..., None]
    sky_rgb = sky_look(blur(rgb, 2.3 if high else 1.0), high)
    a = smooth((r - radius + 12) / 21)
    a = np.maximum(a, 1.0 - smooth((orig - sky - 0.018) / 0.105))
    # Smoothing the background must not bleed light from the disc into the sky.
    edge = sky_look(orig[..., None] + chroma, high)
    edge_factor = smooth((radius + 13 - r) / 8.0)
    sky_rgb = sky_rgb + (edge - sky_rgb) * edge_factor[..., None]
    out = lunar + (sky_rgb - lunar) * a[..., None]
    return unit(out)


def pil_image(a):
    return Image.fromarray(np.rint(unit(a) * 255).astype(np.uint8))


def portrait(path, center, render, radius):
    """Optional 4:5 crop using a single same-burst sky beyond the registered region."""
    frame = tif.memmap(path, mode="r")
    x, y = map(round, center[:2])
    w = min(3840, frame.shape[1] // 8 * 8, frame.shape[0] // 10 * 8)
    h = w // 4 * 5
    left = max(0, min(x - w // 2, frame.shape[1] - w))
    top = max(0, min(y - round(h * 0.465), frame.shape[0] - h))
    px, py = x - left, y - top
    n = len(render)
    if min(w - px, px, py, h - py) < n // 2:
        raise ValueError("参照帧的月盘离边缘太近，无法完成竖幅构图")
    # Denoise only the outer low-frequency sky of this second rendition.
    source = frame[top : top + h, left : left + w]
    small = cv.resize(source, (w // 4, h // 4), interpolation=cv.INTER_AREA).astype(F) / 65535
    small = blur(small, 1.3)
    soft = blur(small, 3.0)
    small = soft + (lum(small) - lum(soft))[..., None]
    small = sky_look(small, True)
    sky = cv.resize(unit(small), (w, h), interpolation=cv.INTER_CUBIC)
    dx, dy = coords(n)
    r = np.hypot(dx - n // 2, dy - n // 2)
    mask = smooth((r - radius - 14) / (n // 2 - radius - 36))[..., None]
    patch = sky[py - n // 2 : py + n // 2, px - n // 2 : px + n // 2]
    patch[:] = render + (patch - render) * mask
    return sky


def write16(path, a):
    tif.imwrite(
        path,
        np.rint(unit(a) * 65535).astype(np.uint16),
        photometric="rgb",
        iccprofile=ICC,
        metadata=None,
        software="Moon Stack",
    )
    with tif.TiffFile(path) as t:
        p = t.pages[0]
        assert p.dtype == np.uint16 and p.shape == a.shape and 34675 in p.tags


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


def run_group(paths, settings, target, cache, dt, args):
    files = decode(paths, cache, dt)
    iso = settings[1]
    data = stack_burst(files, iso, args.cutoff, sources=paths)
    r = data["radius"]
    best = data["best"]
    name = paths[best].stem
    result = finish(data["stack"], r, iso, args.strength)
    target.mkdir(exist_ok=False, parents=True)
    write16(target / f"single_{name}.tif", data["single"])
    write16(target / "stack.tif", data["stack"])
    write16(target / "finished.tif", result)
    pil_image(result).save(target / "finished.png", icc_profile=ICC)
    comparison(target / "comparison.png", settings, paths, best, data, result)
    control(target, settings, paths, data, result, args.strength)
    with (target / "frames.csv").open("w", encoding="utf-8-sig", newline="") as fp:
        wr = csv.writer(fp)
        wr.writerow(
            [
                "file",
                "center_x_px",
                "center_y_px",
                "radius_px",
                "median_luma",
                "template_corr",
                "matching_patches",
                "shift_x_px",
                "shift_y_px",
                "scale_delta",
                "rotation_sine_scaled",
                "patch_residual_median_px",
                "relative_detail",
                "weight",
            ]
        )
        wr.writerows(data["info"])
    s0, s1 = [sky_noise(data[k], r) for k in ("single", "stack")]
    print(f"背景高频波动（0–255 标度） {s0:.3f} -> {s1:.3f}", flush=True)
    if iso >= 6400 and not args.no_portrait:
        try:
            wide = portrait(files[best], data["centers"][best], result, r)
        except ValueError as exc:
            print(f"已保留堆栈，跳过竖幅合成。{exc}")
            return
        filename = "portrait_sky_" + name
        write16(target / (filename + ".tif"), wide)
        pil_image(wide).save(
            target / (filename + ".jpg"), quality=96, subsampling=0, icc_profile=ICC
        )
    print(f"已保存至 {target}", flush=True)


def batches(folder, groups=None):
    """Directory mode accepts renamed files. Ranges use the Sony DSC sequence number."""
    files = sorted(
        (p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".arw"),
        key=lambda p: p.name.casefold(),
    )
    if not groups:
        if not 3 <= len(files) <= 64:
            raise ValueError(
                f"目录内找到 {len(files)} 张 ARW，请用 --groups 选择每组 3 至 64 张照片"
            )
        if len({p.stem.casefold() for p in files}) != len(files):
            raise ValueError("文件名存在忽略大小写后的重名，请先分组")
        return [files]
    numbered = {}
    for path in files:
        match = re.fullmatch(r"_?DSC(\d{5})", path.stem, re.IGNORECASE)
        if match:
            numbered.setdefault(int(match[1]), []).append(path)
    result = []
    seen = set()
    for part in groups.split(","):
        match = re.fullmatch(r"\s*(\d{1,5})\s*-\s*(\d{1,5})\s*", part)
        if not match:
            raise ValueError(f"编号段 {part!r} 无效，示例 100-112,120-139")
        lo, hi = map(int, match.groups())
        if not 3 <= hi - lo + 1 <= 64:
            raise ValueError(f"{part} 应按升序选择 3 至 64 张照片")
        selected = []
        for number in range(lo, hi + 1):
            options = numbered.get(number, [])
            if not options:
                raise ValueError(f"目录缺少编号 {number:05d} 的 ARW")
            if len(options) > 1:
                raise ValueError(f"编号 {number:05d} 对应多个文件，请分开存放")
            if number in seen:
                raise ValueError(f"编号段重复包含 {number:05d}")
            seen.add(number)
            selected.append(options[0])
        result.append(selected)
    return result


def plan(folder, groups):
    """Check all the EXIF and output names before decoding the first file."""
    jobs = []
    used = set()
    for paths in batches(folder, groups):
        settings = metadata(paths[0])
        for path in paths[1:]:
            if metadata(path) != settings:
                raise ValueError(f"{path.name} 与 {paths[0].name} 的焦距或曝光参数不同，请分组")
        name = f"{settings[0]:g}mm"
        if name in used:
            name += f"_{paths[0].stem}"
        used.add(name)
        jobs.append((paths, settings, name))
    return jobs


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--input", type=Path, required=True, help="ARW 所在目录，只读且不递归")
    p.add_argument("--groups", help="例如 100-112,120-139，含首尾。省略时将目录内全部 ARW 作为一组")
    p.add_argument(
        "--out", type=Path, default=Path("Moon_results"), help="新的输出目录，默认 Moon_results"
    )
    p.add_argument("--cache", type=Path, help="跨次运行保留显影 TIFF 的目录")
    p.add_argument("--darktable", type=Path, help="指定 darktable-cli 可执行文件路径")
    p.add_argument("--cutoff", type=float, help="相对细节阈值 0 至 1，默认 0.82，高 ISO 为 0.70")
    p.add_argument("--strength", type=float, default=1.0, help="细节增强强度 0 至 2，默认 1")
    p.add_argument("--no-portrait", action="store_true", help="不生成高 ISO 组的竖幅合成图")
    p.add_argument("--dry-run", action="store_true", help="只检查分组及 EXIF，不显影，不写文件")
    args = p.parse_args(argv)
    if not args.input.is_dir():
        p.error(f"找不到输入目录 {args.input}")
    if not 0 <= args.strength <= 2:
        p.error("--strength 取值为 0 至 2")
    if args.cutoff is not None and not 0 <= args.cutoff <= 1:
        p.error("--cutoff 取值为 0 至 1")
    try:
        jobs = plan(args.input, args.groups)
    except (ValueError, OSError) as e:
        p.error(str(e))
    for files, (mm, iso, speed, fnum), name in jobs:
        print(
            f"{name} / {files[0].name} – {files[-1].name} / {len(files)} 张 / {mm:g} mm  F{fnum:g}  1/{speed:g} s  ISO {iso}"
        )
    if args.dry_run:
        return
    if args.out.exists():
        p.error(f"输出目录 {args.out} 已存在，请换一个新目录")
    for folder in (args.out, args.cache):
        if folder and folder.resolve().is_relative_to(args.input.resolve()):
            p.error("请将输出和缓存放在输入目录之外")
    try:
        dt = find_darktable(args.darktable)
        args.out.mkdir(parents=True, exist_ok=False)
        for paths, settings, name in jobs:
            dest = args.out / name
            with tempfile.TemporaryDirectory(prefix="moon-", dir=args.out) as tmp:
                run_group(paths, settings, dest, args.cache or Path(tmp), dt, args)
    except (ValueError, OSError, subprocess.CalledProcessError, cv.error) as e:
        p.exit(1, f"处理失败，{e}\n")
    print("处理完成", flush=True)


if __name__ == "__main__":
    main()
