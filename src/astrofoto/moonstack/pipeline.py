"""Run a complete burst without depending on the command-line parser."""

import csv
from pathlib import Path

from ..imaging import ICC, pil_image, write16
from ..inputs import Batch
from ..raw import decode
from .combine import stack_burst
from .render import finish, portrait
from .report import comparison, control, sky_noise


def run_group(
    batch: Batch,
    target: Path,
    cache: Path,
    darktable: str,
    *,
    cutoff: float | None = None,
    strength: float = 1.0,
    make_portrait: bool = True,
) -> None:
    """Develop a burst and save its stack, previews, diagnostics and optional portrait."""
    paths, settings = batch.paths, batch.settings
    files = decode(paths, cache, darktable)
    iso = settings.iso
    data = stack_burst(files, iso, cutoff, sources=paths)
    r = data["radius"]
    best = data["best"]
    name = paths[best].stem
    result = finish(data["stack"], r, iso, strength)
    target.mkdir(exist_ok=False, parents=True)
    write16(target / f"single_{name}.tif", data["single"])
    write16(target / "stack.tif", data["stack"])
    write16(target / "finished.tif", result)
    pil_image(result).save(target / "finished.png", icc_profile=ICC)
    comparison(target / "comparison.png", settings, paths, best, data, result)
    control(target, settings, paths, data, result, strength)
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
    print(f"High-frequency sky variation (0-255 scale): {s0:.3f} -> {s1:.3f}", flush=True)
    if iso >= 6400 and make_portrait:
        try:
            wide = portrait(files[best], data["centers"][best], result, r)
        except ValueError as exc:
            print(f"Stack saved to {target}. Skipping portrait. {exc}")
            return
        filename = "portrait_sky_" + name
        write16(target / (filename + ".tif"), wide)
        pil_image(wide).save(
            target / (filename + ".jpg"), quality=96, subsampling=0, icc_profile=ICC
        )
    print(f"Saved results to {target}", flush=True)
