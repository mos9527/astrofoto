"""Read-only ARW discovery, EXIF validation and exposure grouping."""

import re
from pathlib import Path
from typing import NamedTuple

import tifffile as tif


class Exposure(NamedTuple):
    focal_mm: float
    iso: int
    shutter_reciprocal: float
    aperture: float


class Batch(NamedTuple):
    paths: list[Path]
    settings: Exposure
    name: str


def metadata(path: Path) -> Exposure:
    try:
        with tif.TiffFile(path) as t:
            d = t.pages[0].tags[34665].value
            focal = d["FocalLength"]
            speed = d["ExposureTime"]
            aperture = d["FNumber"]
            return Exposure(
                round(focal[0] / focal[1], 2),
                int(d["ISOSpeedRatings"]),
                round(speed[1] / speed[0], 2),
                round(aperture[0] / aperture[1], 1),
            )
    except (KeyError, IndexError, TypeError, ValueError, ZeroDivisionError) as e:
        raise ValueError(
            f"Cannot read EXIF from {path.name}. Check focal length, ISO, shutter and aperture"
        ) from e


def batches(folder: Path, groups: str | None = None) -> list[list[Path]]:
    """Directory mode accepts renamed files. Ranges use the Sony DSC sequence number."""
    files = sorted(
        (p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".arw"),
        key=lambda p: p.name.casefold(),
    )
    if not groups:
        if not 3 <= len(files) <= 64:
            raise ValueError(
                f"Found {len(files)} ARW files. Each group needs 3 to 64 frames. "
                "Use --groups to select a range from a larger folder"
            )
        if len({p.stem.casefold() for p in files}) != len(files):
            raise ValueError("Duplicate ARW names ignoring case. Put them in separate folders")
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
            raise ValueError(f"Invalid frame range {part!r}. Use ranges like 100-112,120-139")
        lo, hi = map(int, match.groups())
        if not 3 <= hi - lo + 1 <= 64:
            raise ValueError(f"Range {part} must cover 3 to 64 frames in ascending order")
        selected = []
        for number in range(lo, hi + 1):
            options = numbered.get(number, [])
            if not options:
                raise ValueError(f"Missing ARW file for frame {number:05d}")
            if len(options) > 1:
                raise ValueError(
                    f"Multiple files match frame {number:05d}. Put them in separate folders"
                )
            if number in seen:
                raise ValueError(f"Frame {number:05d} appears in more than one range")
            seen.add(number)
            selected.append(options[0])
        result.append(selected)
    return result


def plan(folder: Path, groups: str | None = None) -> list[Batch]:
    """Check all the EXIF and output names before decoding the first file."""
    jobs = []
    used = set()
    for paths in batches(folder, groups):
        settings = metadata(paths[0])
        for path in paths[1:]:
            if metadata(path) != settings:
                raise ValueError(
                    f"{path.name} and {paths[0].name} differ in focal length or exposure. "
                    "Put them in separate groups"
                )
        name = f"{settings[0]:g}mm"
        if name in used:
            name += f"_{paths[0].stem}"
        used.add(name)
        jobs.append(Batch(paths, settings, name))
    return jobs
