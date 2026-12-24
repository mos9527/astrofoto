"""Smoke tests for the public CLI and the lightweight command registry."""

import contextlib
import io
import subprocess
import sys
import unittest
from importlib.metadata import version
from unittest.mock import patch

from astrofoto import cli
from astrofoto.moonstack import command


class CliTests(unittest.TestCase):
    def test_module_entrypoint(self):
        result = subprocess.run(
            [sys.executable, "-m", "astrofoto", "--version"],
            capture_output=True,
            check=True,
            text=True,
        )
        self.assertEqual(result.stdout.strip(), f"astrofoto {version('astrofoto')}")

    def test_moonstack_dispatch(self):
        with patch.object(command, "run") as run:
            cli.main(["moonstack", "--input", "data", "--strength", "0.8", "--dry-run"])
            args = run.call_args.args[0]
            self.assertEqual(str(args.input), "data")
            self.assertEqual(args.strength, 0.8)
            self.assertTrue(args.dry_run)

    def test_moonstack_help(self):
        message = io.StringIO()
        with contextlib.redirect_stdout(message), self.assertRaises(SystemExit) as ctx:
            cli.main(["moonstack", "--help"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("astrofoto moonstack", message.getvalue())
        self.assertIn("Sony ARW", message.getvalue())
        self.assertIn("--groups", message.getvalue())

    def test_subcommand_and_input_are_required(self):
        for argv in ([], ["moonstack"], ["unknown"]):
            with (
                self.subTest(argv=argv),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as ctx,
            ):
                cli.main(argv)
            self.assertEqual(ctx.exception.code, 2)
