"""Exercise benchmark bookkeeping with synthetic clocks and no workloads."""

import json
import runpy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


class MeasurementChecks(unittest.TestCase):
    def setUp(self):
        self.module = runpy.run_path("scripts/benchmark")
        self.clock = SimpleNamespace(perf_counter_ns=Mock(side_effect=range(0, 100000000, 1000000)))

    def test_warmup_rotation_and_checksum(self):
        trial = self.module["bench"]
        run = Mock(return_value="42")
        with patch.dict(trial.__globals__, time=self.clock, output=run):
            stats = trial("utf8", {"c": "a", "rustc": "b", "rattle": "c"}, 3)
        self.assertEqual("".join(c.args[0][0] for c in run.call_args_list), "abcbcacababc")
        self.assertEqual(stats["checksum"], "42")
        self.assertEqual(stats["milliseconds"]["c"], [1, 1, 1])
        self.assertEqual(stats["median_ms"]["rustc"], 1)
        self.assertEqual(stats["time_relative_to_c"]["rattle"], 1)

    def test_mismatch_aborts_before_reporting(self):
        trial = self.module["bench"]
        run = Mock(side_effect=["10", "10", "11"])
        with patch.dict(trial.__globals__, time=self.clock, output=run):
            with self.assertRaisesRegex(SystemExit, "expected '10'"):
                trial("sensors", {"c": "a", "rustc": "b", "rattle": "c"}, 1)

    def test_migration_must_emit_the_same_code_every_time(self):
        migrate = self.module["migrate"]

        def changing(cmd, **kwargs):
            folder = cmd[4]
            folder.mkdir()
            (folder / "lib.rt").write_text(folder.name)
            return json.dumps(
                {"files": [{"frontend": "clang", "status": "translated", "output": "lib.rt"}]}
            )

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(migrate.__globals__, time=self.clock, output=changing):
                with self.assertRaisesRegex(SystemExit, "generated source changed"):
                    migrate("inih", Path(tmp), 1)
