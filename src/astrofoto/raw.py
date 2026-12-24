"""Develop RAW copies in a private darktable workspace and cache 16-bit TIFFs."""

import hashlib
import os
import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import tifffile as tif


def find_darktable(explicit: Path | None = None) -> str:
    dt = (
        explicit
        or shutil.which("darktable-cli")
        or (
            Path(os.environ.get("ProgramFiles", "C:/Program Files"))
            / "darktable/bin/darktable-cli.exe"
        )
    )
    if not Path(dt).is_file():
        raise FileNotFoundError("Cannot find darktable-cli. Use --darktable to specify its path")
    return str(Path(dt).resolve())


def decode(paths: Sequence[Path], root: Path, exe: str | Path) -> list[Path]:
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
        print(f"Developing {len(missing)} ARWs as 16-bit sRGB TIFFs with darktable", flush=True)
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
                raise ValueError(f"darktable did not export {src.name}")
            with tif.TiffFile(f) as t:
                p = t.pages[0]
                if p.dtype != np.uint16 or p.samplesperpixel != 3 or p.compression != 1:
                    raise ValueError(f"Expected uncompressed 16-bit RGB: {f.name}")
                if max(o + n for o, n in zip(p.dataoffsets, p.databytecounts)) > f.stat().st_size:
                    raise ValueError(f"Incomplete TIFF: {f.name}")
            f.replace(target)
    return ready
