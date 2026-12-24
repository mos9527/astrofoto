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
        raise ValueError(f"{path.name} 的 EXIF 无法读取，请检查焦距、ISO、快门和光圈") from e


def batches(folder: Path, groups: str | None = None) -> list[list[Path]]:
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


def plan(folder: Path, groups: str | None = None) -> list[Batch]:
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
        jobs.append(Batch(paths, settings, name))
    return jobs
