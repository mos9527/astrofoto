"""Regression tests with synthetic data. No camera files or darktable required."""

import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import numpy as np
import tifffile as tif

from astrofoto import cli, imaging, inputs, raw
from astrofoto.moonstack import alignment, combine, render, report


class InputTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "Burst ☾"
        self.folder.mkdir()
        for n in range(1, 7):
            (self.folder / f"DSC{n:05d}.arw").touch()
        (self.folder / "DSC00007.JPG").touch()

    def test_folder_and_numbered_groups(self):
        (all_files,) = inputs.batches(self.folder)
        self.assertEqual(len(all_files), 6)
        self.assertEqual(inputs.batches(self.folder, "1-3, 4-6"), [all_files[:3], all_files[3:]])
        all_files[0].rename(self.folder / "my-burst-1.ARW")
        self.assertEqual(len(inputs.batches(self.folder)[0]), 6)

    def test_invalid_groups(self):
        for group in ["1-2", "6-1", "1", "1-7", "1-4,4-6", "1-65", "1-3,"]:
            with self.subTest(group=group), self.assertRaises(ValueError):
                inputs.batches(self.folder, group)

    def test_mixed_exposures_rejected_before_rendering(self):
        with (
            patch.object(
                inputs, "metadata", side_effect=[(500, 800, 800, 6.7), (500, 1600, 800, 6.7)]
            ),
            self.assertRaisesRegex(ValueError, "DSC00002"),
        ):
            inputs.plan(self.folder, None)

    @patch.object(inputs, "metadata", return_value=(500, 800, 800, 6.7))
    def test_dry_run_skips_decoder_and_writes_nothing(self, _):
        out = self.folder.parent / "new"
        with patch.object(raw, "find_darktable") as dt, redirect_stdout(io.StringIO()) as log:
            cli.main(["moonstack", "--input", str(self.folder), "--out", str(out), "--dry-run"])
            dt.assert_not_called()
        self.assertIn("6 frames", log.getvalue())
        self.assertFalse(out.exists())
        jobs = inputs.plan(self.folder, "1-3,4-6")
        self.assertEqual([job[2] for job in jobs], ["500mm", "500mm_DSC00004"])

    @patch.object(inputs, "metadata", return_value=(500, 800, 800, 6.7))
    def test_protect_inputs_and_outputs(self, _):
        for path in (self.folder / "new", self.folder.parent):
            with (
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as ctx,
            ):
                cli.main(["moonstack", "--input", str(self.folder), "--out", str(path)])
            self.assertEqual(ctx.exception.code, 2)
        self.assertFalse((self.folder / "new").exists())


class ProcessingTests(unittest.TestCase):
    def test_srgb_roundtrip(self):
        x = np.linspace(0, 1, 4096, dtype=imaging.F)
        np.testing.assert_allclose(imaging.srgb(imaging.linear(x)), x, atol=2e-7)

    def test_flat_image_has_no_disc(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "blank.tif"
            imaging.write16(path, np.zeros((640, 640, 3), imaging.F))
            with self.assertRaisesRegex(ValueError, "lunar disc"):
                alignment.disc(path)

    def test_subpixel_shift(self):
        rng = np.random.default_rng(42)
        image = imaging.blur(rng.standard_normal((240, 240)).astype(imaging.F), 2.5)
        x, y = imaging.coords(240)
        other = imaging.remap(image, x - 3.25, y + 1.75)
        dx, dy, corr = alignment.offset(image, other, 120, 120, 80, 8)
        np.testing.assert_allclose((dx, dy), (3.25, -1.75), atol=0.12)
        self.assertGreater(corr, 0.95)

    def test_handheld_burst(self):
        # Shift a textured disc by tens of pixels and add independent noise each time.
        rng = np.random.default_rng(503)
        size = 768
        x, y = imaging.coords(size)
        mask = np.hypot(x - 384, y - 384) < 140
        texture = imaging.blur(rng.standard_normal(mask.shape).astype(imaging.F), 2)
        target = np.where(mask, 0.61 + 0.40 * texture, 0.08).astype(imaging.F)
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for i, (dx, dy) in enumerate([(-44, 18), (39, -23), (0, 0), (6, 26), (-19, -14)]):
                shifted = np.roll(target, (dy, dx), axis=(0, 1))
                noisy = shifted + rng.normal(0, 0.011, size=target.shape).astype(imaging.F)
                path = Path(tmp) / f"example-{i}.tif"
                imaging.write16(path, np.repeat(noisy[..., None], 3, axis=2))
                paths.append(path)
            with redirect_stdout(io.StringIO()):
                result = combine.stack_burst(paths, 1600)
            self.assertAlmostEqual(result["radius"], 140, delta=1.5)
            self.assertGreaterEqual(result["n"], 3)
            self.assertAlmostEqual(sum(result["weights"]), 1, places=6)
            self.assertEqual(result["info"][0][0], "example-0.tif")
            stack = result["stack"]
            self.assertLess(
                report.sky_noise(stack, 140), 0.8 * report.sky_noise(result["single"], 140)
            )
            k = len(stack) // 2
            roi = stack[k - 85 : k + 85, k - 85 : k + 85, 1]
            expected = target[299:469, 299:469]
            self.assertGreater(np.corrcoef(roi.ravel(), expected.ravel())[0, 1], 0.95)
            out = render.finish(stack, result["radius"], 1600)
            self.assertTrue(np.isfinite(out).all())
            final = Path(tmp) / "stack.tif"
            imaging.write16(final, out)
            with tif.TiffFile(final) as t:
                self.assertEqual(t.pages[0].dtype, np.uint16)
                self.assertIn(34675, t.pages[0].tags)


if __name__ == "__main__":
    unittest.main()
