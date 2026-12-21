import json
import subprocess
import sys
from pathlib import Path

from harness import Harness


class CommandLine(Harness):
    def test_bazel_package(self):
        lib = self.translate({"a/ops.c": "int sum(int a,int b){return a+b;}"}, "--bazel")
        self.assertEqual(lib["bazel_target"], "//units/a/ops.c:port")
        self.assertIn("rattle_library", (self.out / "units/a/ops.c/BUILD.bazel").read_text())
        report = json.loads((self.out / "report.json").read_text())
        self.assertEqual(report["summary"], {"translated": 1, "declarations": 0, "review": 0})
        self.assertEqual(report["schema_version"], 1)
        self.assertNotIn(str(self.root), (self.out / "MODULE.bazel").read_text())
        self.assertEqual(
            (self.out / ".bazelversion").read_text().strip(), report["bazel"]["version"]
        )
        app = self.translate("int main(void){return 0;}", "--bazel", "--project")
        self.assertEqual(app["bazel_target"], "//units/project:port")
        self.assertIn("rattle_binary", (self.out / "units/project/BUILD.bazel").read_text())

    def test_bad_options_leave_no_output(self):
        (self.src / "a.c").write_text("int main(void){return 0;}")
        out = self.root / "new"
        for flags in [
            ["-I.."],
            ["-I/missing"],
            ["-D-X"],
            ["-UN=4"],
            ["--frontend", "portable", "--project"],
            ["--from", "cpp"],
        ]:
            with self.subTest(flags=flags):
                result = subprocess.run(
                    [sys.executable, "-m", "rattle_migrate", self.src, out, *flags],
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                self.assertEqual(result.returncode, 2)
                self.assertNotIn("Traceback", result.stderr)
                self.assertFalse(out.exists())

    def test_single_file_and_json(self):
        src = self.src / "input file.c"
        src.write_text("""#include "helper.h"
int use(void){return STEP;}
""")
        (self.src / "helper.h").write_text("#define STEP 3\n")
        out = self.root / "result folder"
        result = subprocess.run(
            [sys.executable, "-m", "rattle_migrate", src, out, "--json"],
            capture_output=True,
            text=True,
            timeout=20,
            check=True,
        )
        self.assertEqual(result.stdout, (out / "report.json").read_text())
        self.assertEqual(json.loads(result.stdout)["files"][0]["exports"], ["c_use"])

    def test_doctor(self):
        result = subprocess.run(
            [sys.executable, "-m", "rattle_migrate", "--doctor", "--json"],
            capture_output=True,
            text=True,
            timeout=20,
            check=True,
        )
        report = json.loads(result.stdout)
        self.assertTrue(report["ready"])
        self.assertIn("rustc", report)
        self.assertIn("clang", report)

    def test_agent_skill_install(self):
        skill = Path("skills/rattle-port/SKILL.md").read_text()
        for agent, directory in [("codex", ".agents"), ("claude", ".claude")]:
            cmd = [sys.executable, "-m", "rattle_migrate", "--install-skill", agent, self.src]
            path = self.src / directory / "skills/rattle-port/SKILL.md"
            for _ in range(2):
                result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(path.read_text(), skill)
            path.write_text("local edits")
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(path.read_text(), "local edits")

    def test_agent_skill_refuses_link(self):
        outside = self.root / "outside"
        outside.mkdir()
        (self.src / ".agents").symlink_to(outside, target_is_directory=True)
        result = subprocess.run(
            [sys.executable, "-m", "rattle_migrate", "--install-skill", "codex", self.src],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(list(outside.iterdir()), [])

    def test_project_units(self):
        files = {
            "include/a.h": "int get(void);",
            "src/lib.c": '#include "a.h"\nint get(void){return 42;}',
            "src/app.c": '#include "a.h"\nint main(void){return get();}',
            "tests/main.c": "#error separate test application",
        }
        flags = ["--project", "--unit", "src/lib.c", "--unit", "src/app.c", "-Iinclude"]
        selected = self.translate(files, *flags)
        self.assertEqual(selected["inputs"], ["src/app.c", "src/lib.c"])
        self.assertEqual(subprocess.run([self.compile(selected)], timeout=5).returncode, 42)
        for bad in (
            ["--unit", "src/lib.c"],
            ["--project", "--unit", "../outside.c"],
            ["--project", "--unit", "include/a.h"],
            ["--project", "--unit", "missing.c"],
        ):
            with self.subTest(bad=bad):
                r = subprocess.run(
                    [sys.executable, "-m", "rattle_migrate", self.src, self.root / "bad", *bad],
                    capture_output=True,
                    timeout=10,
                )
                self.assertEqual(r.returncode, 2)
                self.assertFalse((self.root / "bad").exists())

    def test_proof_report_states(self):
        from unittest.mock import patch

        from rattle_migrate import cli
        from rattle_migrate.clang import Options

        (self.src / "a.c").write_text("int answer(void){return 42;}")
        for exit_code, expected in [(0, "passed"), (1, "failed")]:
            out = self.root / expected
            with (
                patch.object(cli.bazel, "toolchain"),
                patch.object(cli.bazel, "build", return_value=exit_code) as build,
            ):
                files = cli.translate(self.src, out, options=Options(verify=True))
            build.assert_called_once_with(out, ["//units/a.c:port"])
            self.assertEqual(files[0]["native_build"], expected)
            report = json.loads((out / "report.json").read_text())
            self.assertEqual(
                report["native"], {"status": expected, "targets": 1, "exit_code": exit_code}
            )

    def test_proof_requires_toolchain(self):
        import os

        out = self.root / "port"
        (self.src / "a.c").write_text("int answer(void){return 42;}")
        result = subprocess.run(
            [sys.executable, "-m", "rattle_migrate", self.src, out, "--verify"],
            capture_output=True,
            text=True,
            timeout=10,
            env={**os.environ, "BAZEL": str(self.root / "missing")},
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("Bazel", result.stderr)
        self.assertFalse(out.exists())

    def test_native_batch_error_does_not_label_every_target_failed(self):
        from unittest.mock import patch

        from rattle_migrate import cli
        from rattle_migrate.clang import Options

        (self.src / "a.c").write_text("int answer(void){return 42;}")
        (self.src / "b.c").write_text("int other(void){return 1;}")

        def stub_build(workspace, targets, *, events):
            events.write_text(
                "\n".join(
                    json.dumps(
                        {
                            "id": {"targetCompleted": {"label": target}},
                            "completed": {"success": i == 0},
                        }
                    )
                    for i, target in enumerate(targets)
                )
            )
            return 1

        with patch.object(cli.bazel, "toolchain"), patch.object(cli.bazel, "build", stub_build):
            files = cli.translate(self.src, self.root / "out", options=Options(verify=True))
        self.assertEqual([x["native_build"] for x in files], ["unconfirmed", "failed"])

    def test_native_doctor_names_expected_revisions(self):
        import os

        result = subprocess.run(
            [sys.executable, "-m", "rattle_migrate", "--doctor", "--verify", "--json"],
            text=True,
            capture_output=True,
            timeout=20,
            env={**os.environ, "BAZEL": str(self.root / "absent")},
        )
        from rattle_migrate import bazel

        self.assertEqual(result.returncode, 2)
        report = json.loads(result.stdout)
        self.assertFalse(report["ready"])
        self.assertEqual(report["expected_rattle"], bazel.RATTLE_REVISION)
        self.assertEqual(report["expected_bazel"], bazel.BAZEL_VERSION)

    def test_share_local_proof_cache_only_when_requested(self):
        import os
        from unittest.mock import patch

        from rattle_migrate import bazel

        target = "//units/a:port"
        for configured in (True, False):
            cache = self.root / "cache dir"
            env = {"RATTLE_BAZEL_CACHE": str(cache)} if configured else {}
            with (
                patch.dict(os.environ, env, clear=True),
                patch.object(bazel, "toolchain", return_value=("bazel", self.src)),
                patch.object(bazel.subprocess, "run") as run,
            ):
                bazel.build(self.root, [target])
                command = run.call_args.args[0]
                flags = [x for x in command if x.startswith("--disk_cache=")]
                self.assertEqual(flags, [f"--disk_cache={cache}/actions"] if configured else [])
                self.assertIn(target, command)
                self.assertIn("--ignore_all_rc_files", command)
