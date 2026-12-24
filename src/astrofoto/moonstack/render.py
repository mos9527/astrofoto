"""Luminance enhancement and optional portrait with a single-frame sky."""

import cv2 as cv
import numpy as np
import tifffile as tif

from ..imaging import F, blur, coords, linear, lum, smooth, srgb, unit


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
        raise ValueError("The Moon is too close to the edge of the best frame for a portrait crop")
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
