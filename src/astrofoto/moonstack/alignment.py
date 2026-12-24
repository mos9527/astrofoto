"""Lunar-disc detection, patch registration and limb refinement."""

import cv2 as cv
import numpy as np
import tifffile as tif

from ..imaging import F, blur, coords, crop, lum, remap, smooth


def disc(tiff):
    """Locate the bright component, then measure its contour on the green channel."""
    a = tif.memmap(tiff, mode="r")
    tiny = blur(a[::6, ::6, 1].astype(F), 1.3)
    level = 0.50 * (np.percentile(tiny, 99.85) + np.median(tiny))
    contours, _ = cv.findContours(
        (tiny > level).astype("uint8"), cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE
    )
    if not contours or max(map(cv.contourArea, contours)) <= 0:
        raise ValueError(f"No bright lunar disc detected in {tiff.name}")
    region = max(contours, key=cv.contourArea)
    m = cv.moments(region)
    x, y = [round(6 * m[k] / m["m00"]) for k in ("m10", "m01")]
    radius = (m["m00"] / np.pi) ** 0.5 * 6
    if radius < 90 or radius > 1150:
        raise ValueError(
            f"{tiff.name} must show the entire lunar disc with a radius of 90 to 1150 pixels"
        )
    pad = int(1.23 * radius)
    if min(x, y, a.shape[1] - x, a.shape[0] - y) < pad:
        raise ValueError(f"The Moon is too close to the edge in {tiff.name}. Remove this frame")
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
            raise ValueError(
                f"Incomplete lunar limb in {tiff.name}. Check for clouds, cropping or overexposure"
            )
    return x + fit[0], y + fit[1], fit[2]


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
        raise ValueError(
            f"Low alignment correlation ({score:.2f}). Check that all frames belong to one burst"
        )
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
        raise ValueError("Too few matching lunar features to align the frames")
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
        raise ValueError(
            "Lunar disc sizes vary too much. Check focal length, obstructions and disc detection"
        )
    side = max(1536, int(np.ceil(3.2 * r / 64)) * 64)
    n = int(np.ceil((2 * r + 96) / 64)) * 64
    # Trim excess sky when a handheld burst is off-centre. Keep the sky measurement ring.
    for path, (cx, cy, _) in zip(files, centers):
        with tif.TiffFile(path) as t:
            h, w = t.pages[0].shape[:2]
        border = min(round(cx), w - round(cx), round(cy), h - round(cy))
        side = min(side, 64 * (border // 32))
        if side < max(n, 528, 2.65 * r):
            raise ValueError(f"The Moon is too close to the edge in {path.name}. Remove this frame")
    print(f"Aligning {len(files)} frames (lunar diameter about {2 * r:.1f} px)", flush=True)
    grey = [lum(crop(f, c, n)) for f, c in zip(files, centers)]
    feats = [feature(g, r) for g in grey]
    k = n // 2
    x, y = coords(n)
    # Average after coarse alignment to avoid pinning the map to a noisy single frame.
    targets = []
    for f in feats:
        dx, dy, q = offset(feats[0], f, k, k, int(0.62 * r), 22)
        if q < 0.14:
            raise ValueError("Initial alignment failed. Check that all frames belong to one burst")
        targets.append(remap(f, x + dx, y + dy, cv.INTER_CUBIC))
    ref = np.mean(targets, axis=0)
    print("Assessing lunar detail and alignment quality", flush=True)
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
        raise ValueError("Cannot normalize lunar brightness. Check the exposure")
    band = np.array([((blur(a, 0.82) - blur(a, 2.85)) / m)[mask] for a, m in zip(aligned, med)])
    total = band.sum(axis=0)
    sharp = np.array([float(np.dot(b, total - b)) for b in band])
    if not np.isfinite(sharp).all() or sharp.max() <= 0:
        raise ValueError("The frames share too little lunar detail to rank them")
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
