# astrofoto Python API

For CLI installation, capture tips and sample commands, see the [README](README.md).

Use `uv add astrofoto` to install the published package in a Python 3.11–3.14 project. The `astrofoto.moonstack` module was introduced after v0.1.0. To work against a local checkout, run `uv add --editable ../astrofoto` from a neighboring project or [set up the repository](#development).

Only the ARW examples need [darktable](https://www.darktable.org/install/). If you already have developed TIFFs, [start with those](#stack-existing-tiffs).

## Process a burst

Use `run_group` for the same TIFFs, previews, comparisons and frame diagnostics as `astrofoto moonstack`. This example treats all ARW files in `photos/` as one burst.

```python
from pathlib import Path

from astrofoto.inputs import plan
from astrofoto.moonstack.pipeline import run_group
from astrofoto.raw import find_darktable

batches = plan(Path("photos"))
darktable = find_darktable()
for batch in batches:
    run_group(batch, Path("results") / batch.name, Path("cache"), darktable)
```

- `plan(folder, groups=None)` validates every group before development. It returns a list of `Batch` objects with ordered `paths`, exposure `settings` and a suggested output `name`. To select two bursts by Sony frame number, pass `groups="100-112,120-139"`.
- `find_darktable()` checks `PATH` and the default Windows installation. Pass a `Path` to select a specific `darktable-cli` executable.
- `run_group` creates the target directory, which must be new. Keep the target and cache outside the input directory. The caller manages cache lifetime. Use `tempfile.TemporaryDirectory` for a disposable cache.
- Pass `cutoff=0.90`, `strength=0.75` or `make_portrait=False` as keyword arguments to adjust frame selection, reduce sharpening or skip the portrait. See [CLI options](README.md#tune-the-result) for defaults and ranges.

## Export just the unsharpened stack

Call `decode` and `stack_burst` separately to control which files you write. `decode` develops temporary copies of the ARWs and returns cached TIFF paths in input order. Passing `sources` preserves the original filenames in the diagnostics.

```python
from pathlib import Path

from astrofoto.imaging import write16
from astrofoto.inputs import plan
from astrofoto.moonstack.combine import stack_burst
from astrofoto.raw import decode, find_darktable

(batch,) = plan(Path("photos"))
files = decode(batch.paths, Path("cache"), find_darktable())
result = stack_burst(files, batch.settings.iso, sources=batch.paths)
write16(Path("stack.tif"), result["stack"])
```

## Stack existing TIFFs

Supply at least three uncompressed, memory-mappable 16-bit RGB TIFFs in sRGB, all from the same burst. Pass `Path` objects in capture order and the ISO used for the burst. The example assumes zero-padded filenames that sort chronologically.

```python
from pathlib import Path

from astrofoto.imaging import write16
from astrofoto.moonstack.combine import stack_burst
from astrofoto.moonstack.render import finish

files = sorted(Path("developed").glob("*.tif"))
iso = 1600
result = stack_burst(files, iso)
finished = finish(result["stack"], result["radius"], iso, strength=0.75)
write16(Path("finished.tif"), finished)
```

`stack_burst(files, iso, cutoff=None, *, sources=None)` returns a dictionary. Frame indices and per-frame values follow the input order.

| Key | Value |
| --- | --- |
| `stack` | Unsharpened, aligned sRGB image. |
| `single` | Native crop of the selected frame with the highest relative detail score. |
| `best`, `n` | Zero-based index of that frame and number of frames with positive weights. |
| `centers`, `radius` | Per-frame `(x, y, radius)` measurements and median disc radius, in pixels. |
| `weights` | Normalized contribution of each frame before per-pixel outlier rejection. |
| `info` | One diagnostic row per input, in the [`frames.csv` column order](src/astrofoto/moonstack/pipeline.py). |

Both images are floating-point NumPy arrays of shape `(height, width, 3)` in RGB order with values in `[0, 1]`. `write16` converts them to unsigned 16-bit TIFFs with an embedded sRGB profile.

## How moonstack works

1. **Detect the disc.** darktable develops ARW copies into 16-bit sRGB TIFFs. The detector locates the bright disc in the green channel and samples its edge along radial lines.
2. **Align the surface.** Coarse registration uses lunar texture. Overlapping patches then constrain translation, rotation, small scale changes and local offsets. The final alignment uses the observed lunar edge across frames.
3. **Rank frames.** Each frame earns credit for fine detail that also appears in the other frames. This reduces the influence of random high-ISO noise. The highest `relative_detail` is 1. If fewer than three frames meet the detail cutoff and alignment residual limit, the selection also includes the three best combined scores.
4. **Combine in linear light.** The stacker removes the sRGB transfer curve, matches brightness, computes a weighted mean and converts back to sRGB. With at least five selected frames, it also downweights outlier pixels.
5. **Finish the image.** The pipeline saves the unsharpened stack separately. `finish` applies Richardson–Lucy deconvolution to luminance, enhances local contrast at several scales and adjusts tone and color.

### Interpreting sky variation

Two handheld bursts were processed separately on Windows with Python 3.13, darktable 5.6.2 and a Sony ILCE-7M5. In the 443 mm burst the Moon was about 858 pixels across and moved about 610 pixels horizontally.

| Focal length | Exposure | Selected / total | Sky variation, single frame → unsharpened stack |
| --- | --- | --- | --- |
| 443 mm | f/6.3 · 1/1000 s · ISO 1600 | 7 / 13 | 1.00 → 0.42 |
| 500 mm | f/6.7 · 1/800 s · ISO 12800 | 15 / 20 | 7.16 → 2.03 |

`astrofoto.moonstack.report.sky_noise` measures high-frequency variation in a ring of sky between 1.12 and 1.30 lunar radii from the center. It reports 1.4826 times the median absolute deviation of the high-pass residual on a 0–255 luminance scale. Lower values usually mean less visible sky grain. Clouds and resampling also affect the result, so the numbers cannot tell you how much lunar resolution improved.

## Development

```powershell
git clone https://github.com/mos9527/astrofoto.git
cd astrofoto
uv sync --locked
uv run --locked astrofoto moonstack --help
uv run --locked python -m unittest discover -s tests -v
uv build --no-sources
```

The tests generate textured discs with independent noise and simulated camera movement. They run without camera files or darktable.

To add a command, expose `register(commands)` in its command module and call it from [`astrofoto.cli`](src/astrofoto/cli.py). Keep numerical imports inside the handler so the top-level help stays lightweight. Reuse [`inputs`](src/astrofoto/inputs.py) for discovery and EXIF validation, [`raw`](src/astrofoto/raw.py) for isolated development and caching, and [`imaging`](src/astrofoto/imaging.py) for color conversion, cropping, resampling and image I/O.

### Release

Update the version in `pyproject.toml`, refresh `uv.lock` and merge both changes into `main`. Push the corresponding `v<version>` tag. [CI](.github/workflows/ci.yml) checks the tag and commit, runs the tests, builds both distributions and smoke-tests the installed wheel. The [release workflow](.github/workflows/release.yml) uses [Trusted Publishing](https://docs.pypi.org/trusted-publishers/using-a-publisher/) in the `pypi` environment, then attaches the same wheel and source archive to the GitHub release.
