"""将一组包含完整月盘的 Sony ARW 连拍照片配准、堆栈并锐化。"""

import argparse
import os
import subprocess
import tempfile
from pathlib import Path


def register(commands) -> None:
    p = commands.add_parser(
        "stack", help="配准、堆栈并锐化月面连拍", description=__doc__, allow_abbrev=False
    )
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
    p.set_defaults(handler=run, parser=p)


def run(args: argparse.Namespace) -> None:
    from .. import inputs

    p = args.parser
    if not args.input.is_dir():
        p.error(f"找不到输入目录 {args.input}")
    if not 0 <= args.strength <= 2:
        p.error("--strength 取值为 0 至 2")
    if args.cutoff is not None and not 0 <= args.cutoff <= 1:
        p.error("--cutoff 取值为 0 至 1")
    try:
        jobs = inputs.plan(args.input, args.groups)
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
        p.exit(1, f"处理失败，{e}\n")
    print("处理完成", flush=True)
