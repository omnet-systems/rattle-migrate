"""Execute only the small, reviewed C fixtures supplied by this test suite."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class Harness(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.src = self.root / "input"
        self.src.mkdir()
        self.count = 0

    def translate(self, files, *options, status=0):
        if isinstance(files, str):
            files = {"demo.c": files}
        for path, text in files.items():
            dest = self.src / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(text, encoding="utf8")
        self.count += 1
        self.out = self.root / f"output{self.count}"
        result = subprocess.run(
            [sys.executable, "-m", "rattle_migrate", self.src, self.out, "--json", *options],
            capture_output=True,
            text=True,
            timeout=40,
        )
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report, json.loads((self.out / "report.json").read_text()))
        return report["files"][0]

    def compile(self, record, extra="", optimized=True):
        source = (self.out / record["output"]).read_text()
        dialect, body = source.split("\n", 1)
        self.assertEqual(dialect, "#![dialect(Rust)]")
        binary = self.root / "candidate"
        build = subprocess.run(
            [
                "rustc",
                "--edition",
                "2021",
                "-Funsafe_code",
                "-Awarnings",
                *(["-O"] if optimized else []),
                "-",
                "-o",
                binary,
            ],
            text=True,
            input=body + extra,
            capture_output=True,
            timeout=40,
        )
        self.assertEqual(build.returncode, 0, build.stderr + body)
        return binary

    def compare(self, files, *options, stdin=b"", args=(), cflags=(), expected=None):
        record = self.translate(files, *options)
        candidate = self.compile(record)
        original = self.root / "original"
        subprocess.run(
            ["cc", "-std=c11", "-O2", *cflags, *sorted(self.src.glob("*.c")), "-o", original],
            check=True,
            timeout=20,
        )
        left, right = [
            subprocess.run([exe, *args], input=stdin, capture_output=True, timeout=10)
            for exe in (original, candidate)
        ]
        self.assertGreaterEqual(left.returncode, 0, left.stderr)
        if expected is not None:
            self.assertEqual(left.stdout, expected)
        self.assertEqual(
            (left.returncode, left.stdout, left.stderr),
            (right.returncode, right.stdout, right.stderr),
        )
        return record
