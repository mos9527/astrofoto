"""Rank frames by shared detail and combine in linear light."""

import numpy as np

from ..imaging import F, crop, linear, remap, srgb, unit
from .alignment import limb_adjust, map_disc, prepare, refine_limb, refine_terrain


def stack_burst(files, iso, cutoff=None, *, sources=None):
    """Align and stack developed, uncompressed RGB16 sRGB TIFFs in capture order."""
    sources = files if sources is None else sources
    if len(files) < 3 or len(files) != len(sources):
        raise ValueError("Provide at least 3 TIFFs and one source name per TIFF")
    centers, r, side, ref, feats, stats, med, sharp, aligned = prepare(files)
    # The high ISO burst benefits from keeping more frames.
    cutoff = (0.70 if iso >= 6400 else 0.82) if cutoff is None else cutoff
    scatter = np.array([row[-1] for row in stats])
    accepted = (sharp >= cutoff) & (scatter <= 1.30)
    if accepted.sum() < 3:
        print(
            "Fewer than 3 frames passed the filters. Including the top 3 by combined score. "
            "Check the frame weights in frames.csv."
        )
        candidates = np.argsort(sharp / (1 + 0.2 * scatter))[::-1]
        accepted[candidates[: min(3, len(files))]] = True
    weight = accepted * sharp**2.5 / (1 + 0.20 * scatter**2)
    weight /= weight.sum()
    best = int(np.argmax(sharp * accepted))
    single = crop(files[best], centers[best], side)
    print(
        f"Best frame: {sources[best].name}  Selected frames and weights:",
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
