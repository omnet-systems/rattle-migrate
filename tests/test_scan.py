import runpy
import unittest
from types import SimpleNamespace
from unittest.mock import patch


class CoverageReport(unittest.TestCase):
    def test_repairs_and_partial_native_results_stay_distinct(self):
        scan = runpy.run_path("scripts/scan")
        options = SimpleNamespace(
            suite="routines", with_host=True, frontend="auto", mode="lazy", native=True
        )
        report = {
            "files": [
                {
                    "source": "x/a.c",
                    "status": "translated",
                    "native_build": "failed",
                    "repairs": ["init"],
                },
                {"source": "x/b.c", "status": "translated", "native_build": "unconfirmed"},
                {
                    "source": "x/c.c",
                    "status": "review",
                    "diagnostic": "incomplete",
                    "repairs": ["other"],
                },
            ],
            "version": "test",
            "native": {"targets": 2, "exit_code": 1, "status": "failed"},
        }
        with (
            patch.dict("os.environ", {"RATTLE_ROOT": "unused"}),
            patch("subprocess.check_output", return_value="abc\n"),
        ):
            result = scan["summarize"](report, options)
        self.assertEqual(result["translated"], 2)
        self.assertEqual(result["translated_with_repairs"], 1)
        self.assertEqual(result["repairs"], {"x/a.c": ["init"]})
        self.assertEqual(result["native"]["failed"], ["x/a.c"])
        self.assertEqual(result["native"]["unconfirmed"], ["x/b.c"])
        self.assertEqual(result["review"], {"x/c.c": "incomplete"})
        self.assertEqual(len(result["manifest_sha256"]), 64)
        self.assertEqual(len(result["preinclude_sha256"]), 64)
