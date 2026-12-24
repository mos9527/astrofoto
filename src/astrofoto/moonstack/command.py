"""Align, stack and sharpen 3 to 64 Sony ARW files per burst. Keep the Moon fully in frame."""

import argparse
import os
import subprocess
import tempfile
from pathlib import Path


def register(commands) -> None:
    p = commands.add_parser(
        "moonstack",
        help="align, stack and sharpen a burst of Moon photos",
        description=__doc__,
        allow_abbrev=False,
    )
    p.add_argument(
        "--input", type=Path, required=True, help="ARW folder (read-only, non-recursive)"
    )
    p.add_argument(
        "--groups",
        help="inclusive frame ranges, e.g. 100-112,120-139 (default: all ARW files in one group)",
    )
    p.add_argument(
        "--out",
        type=Path,
        default=Path("Moon_results"),
        help="new output folder (default: %(default)s)",
    )
    p.add_argument("--cache", type=Path, help="keep developed TIFFs here for reuse across runs")
    p.add_argument("--darktable", type=Path, help="path to the darktable-cli executable")
    p.add_argument(
        "--cutoff",
        type=float,
        help="relative detail threshold from 0 to 1 (default: 0.82, or 0.70 at ISO 6400 and above)",
    )
    p.add_argument(
        "--strength", type=float, default=1.0, help="detail enhancement from 0 to 2 (default: 1)"
    )
    p.add_argument(
        "--no-portrait", action="store_true", help="skip the high-ISO portrait composite"
    )
    p.add_argument(
        "--dry-run", action="store_true", help="check groups and EXIF without writing any files"
    )
    p.set_defaults(handler=run, parser=p)


def run(args: argparse.Namespace) -> None:
    from .. import inputs

    p = args.parser
    if not args.input.is_dir():
        p.error(f"input folder not found: {args.input}")
    if not 0 <= args.strength <= 2:
        p.error("--strength must be between 0 and 2")
    if args.cutoff is not None and not 0 <= args.cutoff <= 1:
        p.error("--cutoff must be between 0 and 1")
    try:
        jobs = inputs.plan(args.input, args.groups)
    except (ValueError, OSError) as e:
        p.error(str(e))
    for files, (mm, iso, speed, fnum), name in jobs:
        print(
            f"{name} / {files[0].name} to {files[-1].name} / {len(files)} frames / "
            f"{mm:g} mm  f/{fnum:g}  1/{speed:g} s  ISO {iso}"
        )
    if args.dry_run:
        return
    if args.out.exists():
        p.error(f"output path already exists: {args.out}. Choose a new folder with --out")
    for folder in (args.out, args.cache):
        if folder and folder.resolve().is_relative_to(args.input.resolve()):
            p.error("keep the output and cache folders outside the input folder")
    import cv2 as cv

    from .. import raw
    from .pipeline import run_group

    cv.setNumThreads(min(6, os.cpu_count() or 2))
    try:
        dt = raw.find_darktable(args.darktable)
        args.out.mkdir(parents=True, exist_ok=False)
        for batch in jobs:
            with tempfile.TemporaryDirectory(prefix="moon-", dir=args.out) as tmp:
                run_group(
                    batch,
                    args.out / batch.name,
                    args.cache or Path(tmp),
                    dt,
                    cutoff=args.cutoff,
                    strength=args.strength,
                    make_portrait=not args.no_portrait,
                )
    except (ValueError, OSError, subprocess.CalledProcessError, cv.error) as e:
        p.exit(1, f"Processing failed: {e}\n")
    print("Processing complete", flush=True)
