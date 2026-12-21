"""Translate C files to standalone safe Rattle crates and a machine-readable report."""

import argparse
import json
import platform
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import __version__, bazel, c, compilation, skill
from .clang import Options, Parser, project_files
from .program import Program

FRONTENDS = {"c": c}


def check(body, binary, *, format_code):
    """Type and borrow check before publishing. No linking or execution."""
    with tempfile.TemporaryDirectory(prefix="rattle-check-") as tmp:
        if format_code and shutil.which("rustfmt"):
            config = Path(tmp, "rustfmt.toml")
            config.write_text("skip_children = true\n")
            formatted = subprocess.run(
                ["rustfmt", "--edition", "2021", "--config-path", str(config), "--emit", "stdout"],
                cwd=tmp,
                input=body,
                capture_output=True,
                text=True,
                timeout=20,
            )
            if formatted.returncode == 0:
                body = formatted.stdout.rstrip()
        result = subprocess.run(
            [
                "rustc",
                "--edition",
                "2021",
                "--crate-name",
                "migration",
                "--crate-type",
                "bin" if binary else "lib",
                "-A",
                "warnings",
                "-F",
                "unsafe_code",
                "--error-format=short",
                "--emit=metadata",
                "-",
            ],
            cwd=tmp,
            input=body,
            text=True,
            capture_output=True,
            timeout=60,
        )
        if result.returncode:
            errors = result.stderr.strip().splitlines()
            raise c.Rejected(
                "Rust compatibility check: " + (errors[0] if errors else "compiler failed")
            )
    return body


def read(path):
    if path.is_symlink() or not path.is_file() or path.resolve() != path:
        raise c.Rejected("expected a regular file")
    return path.read_text(encoding="utf8")


class Migration:
    def __init__(self, root, options, configurations=None):
        self.configurations = configurations or {}
        self.root = root
        self.options = options
        self.parser = None

    def close(self):
        if self.parser:
            self.parser.close()

    def unit(self, paths, record, *, force_clang=False):
        options = self.options
        program = Program(options)
        for path in paths:
            text = read(path)
            if not options.needs_clang and not force_clang:
                try:
                    compact = c.translate(text)
                except c.Rejected:
                    if options.frontend == "portable":
                        raise
                else:
                    if options.strict:
                        if not self.parser:
                            self.parser = Parser(self.root, options)
                        _, messages = self.parser.parse(path)
                        if messages:
                            raise c.Rejected(messages[0])
                    record["frontend"] = "portable"
                    if re.search(r"^pub fn [^{}]*&", compact, re.MULTILINE):
                        record["warnings"] = [
                            "Pointer parameters are checked borrows. Writable references must be disjoint."
                        ]
                    return compact
            if not self.parser:
                self.parser = Parser(self.root, options)
            record["frontend"] = "clang"
            program.add(
                path.relative_to(self.root).as_posix(),
                *self.parser.parse(path, self.configurations.get(path)),
            )
        try:
            return program.emit()
        finally:
            if program.warnings:
                record["warnings"] = program.warnings
            if program.repairs:
                record["repairs"] = program.repairs


def doctor(as_json, verify=False):
    """Check the real header, preprocessor and type-checking path in isolation."""
    report = {
        "version": __version__,
        "system": platform.system() + " " + platform.machine(),
        "python": platform.python_version(),
        "rustfmt": bool(shutil.which("rustfmt")),
    }
    if verify:
        report.update(expected_rattle=bazel.RATTLE_REVISION, expected_bazel=bazel.BAZEL_VERSION)
    try:
        if platform.system() != "Linux" or platform.machine() != "x86_64":
            raise c.Rejected("this release targets x86-64 Linux")
        if not shutil.which("rustc"):
            raise c.Rejected("install Rust including rustc")
        report["rustc"] = subprocess.check_output(["rustc", "-V"], text=True, timeout=10).strip()
        with tempfile.TemporaryDirectory(prefix="rattle-doctor-") as tmp:
            root = Path(tmp)
            src = root / "test.c"
            src.write_text(
                "#include <stdint.h>\n#include <stdio.h>\n#include <stdlib.h>\n"
                "#define FIRST 0\nuint32_t first(const uint32_t *p){return p[FIRST];}\n"
            )
            migration = Migration(root, Options(frontend="clang"))
            try:
                body = migration.unit([src], {})
                check(body, False, format_code=True)
                report["clang"] = subprocess.check_output(
                    [*migration.parser.compiler, "--version"], text=True, timeout=10
                ).splitlines()[0]
            finally:
                migration.close()
        if verify:
            bazel.toolchain()
            report["native_toolchain"] = "found"
        report["ready"] = True
    except (c.Rejected, OSError, ValueError, subprocess.SubprocessError, IndexError) as error:
        report.update(ready=False, diagnostic=str(error))
    if as_json:
        print(json.dumps(report, indent=2))
    else:
        for k, value in report.items():
            print(k, value)
    return 0 if report["ready"] else 2


def translate(source, output, frontend=c, options=None):
    options = options or Options()
    if source.is_symlink() or output.is_symlink():
        raise ValueError("input and output must not be symlinks")
    source, output = source.resolve(), output.resolve()
    if not shutil.which("rustc"):
        raise ValueError("install rustc for the required safe-code compatibility check")
    if source.is_file() and source.suffix in frontend.extensions:
        root = source.parent
        paths = [source]
    elif source.is_dir() and not output.is_relative_to(source):
        root = source
        paths = sorted(p for p in project_files(root) if p.suffix in frontend.extensions)
    else:
        raise ValueError("use a .c/.h file or directory and a fresh output outside the input")
    if options.units:
        if not options.project or source.is_file():
            raise ValueError("--unit needs a project directory and --project")
        available = {
            p.relative_to(root): p for p in paths if p.suffix == ".c" and not p.is_symlink()
        }
        selected = set()
        for unit in options.units:
            path = Path(unit)
            if path not in available:
                raise ValueError(
                    f"--unit must name a local .c file relative to the project: {unit}"
                )
            selected.add(available[path])
        paths = sorted(selected)
    configurations = {}
    if options.database:
        if not source.is_dir():
            raise ValueError("--compile-commands needs a project directory")
        configurations = compilation.read(options.database, root, paths, options)
        paths = sorted(configurations)
    if not paths:
        raise ValueError("no matching source files")
    if options.frontend == "portable" and (options.needs_clang or options.strict):
        raise ValueError("portable mode does not accept project, preprocessor or strict options")
    options.preprocessor_flags(root)
    if options.verify:
        bazel.toolchain()
    if (options.bazel or options.verify) and not options.project:
        bazel.validate(paths, root)
    if options.project:
        paths = [p for p in paths if p.suffix == ".c"] or paths
    groups = [paths] if options.project else [[p] for p in paths]
    output.mkdir(parents=True, exist_ok=False)
    files = []
    migration = Migration(root, options, configurations)
    try:
        for group in groups:
            rel = Path("project") if options.project else group[0].relative_to(root)
            record = {"source": rel.as_posix()}
            if options.project:
                record["inputs"] = [p.relative_to(root).as_posix() for p in group]
            files.append(record)
            try:
                body = migration.unit(group, record)
                if not body:
                    record["status"] = "declarations"
                    continue
                binary = "\nfn main()" in body
                try:
                    body = check(body, binary, format_code=record["frontend"] == "clang")
                except c.Rejected:
                    if record["frontend"] != "portable" or options.frontend != "auto":
                        raise
                    record.pop("warnings", None)
                    body = migration.unit(group, record, force_clang=True)
                    if not body:
                        raise c.Rejected("frontends disagree on whether the file defines code")
                    binary = "\nfn main()" in body
                    body = check(body, binary, format_code=True)
                dest = Path("units") / rel / ("src/main.rt" if binary else "src/lib.rt")
                (output / dest).parent.mkdir(parents=True)
                (output / dest).write_text("#![dialect(Rust)]\n\n" + body + "\n", encoding="utf8")
                exports = re.findall(r"^pub fn (\w+)", body, re.MULTILINE)
                record.update(
                    status="translated",
                    output=dest.as_posix(),
                    check="rustc -F unsafe_code",
                    exports=exports,
                )
            except (c.Rejected, UnicodeError) as error:
                record.update(status="review", diagnostic=str(error))
            except subprocess.TimeoutExpired:
                record.update(status="review", diagnostic="compiler or formatter timed out")
            except (KeyError, IndexError, ValueError, RecursionError) as error:
                record.update(
                    status="review", diagnostic=f"unsupported syntax tree ({type(error).__name__})"
                )
    finally:
        migration.close()
    counts = {
        status: sum(record["status"] == status for record in files)
        for status in ("translated", "declarations", "review")
    }
    report = {
        "schema_version": 1,
        "version": __version__,
        "language": frontend.language,
        "mode": "error" if options.strict else "lazy",
        "standard": options.standard,
        "summary": counts,
        "files": files,
    }
    if options.bazel or options.verify:
        bazel.write_workspace(output, files)
        report["bazel"] = {"version": bazel.BAZEL_VERSION, "rattle_revision": bazel.RATTLE_REVISION}
    if configurations:
        report["compilation"] = {
            path.relative_to(root).as_posix(): config.report()
            for path, config in sorted(configurations.items())
        }
    if options.functions:
        report["selected_functions"] = options.functions
    if options.headers or options.includes or options.defines or options.undefines:
        report["preprocessor"] = {
            "headers": options.headers,
            "includes": options.includes,
            "defines": options.defines,
            "undefines": options.undefines,
        }
    if options.verify:
        targets = [f["bazel_target"] for f in files if f["status"] == "translated"]
        verification = {"status": "no_targets", "targets": len(targets)}
        report["native"] = verification
        if targets:
            verification["status"] = "pending"
            (output / "report.json").write_text(
                json.dumps(report, indent=2) + "\n", encoding="utf8"
            )
            code, failed = bazel.verify(output, targets)
            verification.update(status="failed" if code else "passed", exit_code=code)
            for entry in files:
                if entry["status"] == "translated":
                    if code:
                        entry["native_build"] = (
                            "failed" if entry["bazel_target"] in failed else "unconfirmed"
                        )
                    else:
                        entry["native_build"] = "passed"
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
    return files


def main():
    parser = argparse.ArgumentParser(
        description="Translate C into checked Rattle Rust-dialect sources and report.json"
    )
    parser.add_argument("--version", action="version", version=f"rattle-migrate {__version__}")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument(
        "--install-skill",
        choices=["codex", "claude"],
        help="install the rattle-port skill into one project directory",
    )
    actions.add_argument(
        "--doctor",
        action="store_true",
        help="check Clang, C headers and rustc without migrating input",
    )
    parser.add_argument("source", nargs="?", type=Path, help="a C directory, .c file or .h file")
    parser.add_argument("output", nargs="?", type=Path, help="new directory outside the input tree")
    parser.add_argument("--from", dest="language", choices=FRONTENDS, default="c")
    parser.add_argument(
        "--mode",
        choices=["lazy", "error"],
        default="lazy",
        help="apply reported safe repairs (default) or require review for them",
    )
    parser.add_argument(
        "--function",
        action="append",
        default=[],
        metavar="NAME",
        help="translate this function and dependencies only (repeatable)",
    )
    parser.add_argument(
        "--project",
        action="store_true",
        help="combine .c files into one crate, following local includes",
    )
    parser.add_argument(
        "--compile-commands",
        type=Path,
        metavar="FILE",
        help="in --project, select C units and preprocessing flags from compile_commands.json",
    )
    parser.add_argument(
        "--unit",
        action="append",
        default=[],
        metavar="FILE",
        help="in --project, include this relative .c path (repeatable, default all)",
    )
    parser.add_argument(
        "--frontend",
        choices=["auto", "portable", "clang"],
        default="auto",
        help="try the compact translator then Clang, or force a frontend",
    )
    parser.add_argument("--std", choices=compilation.STANDARDS, default="gnu11")
    parser.add_argument(
        "--include",
        action="append",
        default=[],
        metavar="FILE",
        help="preinclude a project header relative to the input root (repeatable)",
    )
    parser.add_argument(
        "-I",
        action="append",
        default=[],
        metavar="DIR",
        help="include directory under the input root",
    )
    parser.add_argument("-D", action="append", default=[], metavar="NAME[=VALUE]")
    parser.add_argument("-U", action="append", default=[], metavar="NAME")
    parser.add_argument(
        "--bazel", action="store_true", help="write a Bazel workspace and native Rattle targets"
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="also build all translated targets with Rattle proofs (implies --bazel)",
    )
    parser.add_argument("--json", action="store_true", help="also write the JSON report to stdout")
    args = parser.parse_args()
    if args.install_skill:
        if args.output or not args.source:
            parser.error("--install-skill takes an agent and one existing project directory")
        try:
            path = skill.install(args.install_skill, args.source)
        except (OSError, ValueError) as error:
            parser.error(str(error))
        print(json.dumps({"agent": args.install_skill, "path": str(path)}) if args.json else path)
        return 0
    if args.doctor:
        if args.source or args.output:
            parser.error("--doctor takes no paths")
        return doctor(args.json, args.verify)
    if not (args.source and args.output):
        parser.error("source and output are required")
    options = Options(
        functions=tuple(args.function),
        units=tuple(args.unit),
        standard=args.std,
        includes=tuple(args.I),
        headers=tuple(args.include),
        defines=tuple(args.D),
        undefines=tuple(args.U),
        strict=args.mode == "error",
        project=args.project,
        frontend=args.frontend,
        bazel=args.bazel or args.verify,
        verify=args.verify,
        database=args.compile_commands,
    )
    try:
        files = translate(args.source, args.output, FRONTENDS[args.language], options)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if args.json:
        print((args.output / "report.json").read_text(encoding="utf8"), end="")
    else:
        for item in files:
            print(item["status"], item["source"], item.get("output", item.get("diagnostic", "")))
            if "bazel_target" in item:
                print(
                    "  bazel",
                    item["bazel_target"],
                    *([item["native_build"]] if "native_build" in item else []),
                )
            for category in ("repairs", "warnings"):
                for message in item.get(category, []):
                    print(" ", category, message)
    native = [f["native_build"] for f in files if "native_build" in f]
    failed = any(status != "passed" for status in native)
    if args.verify and not args.json:
        print("native build", "failed" if failed else "passed" if native else "no_targets")
    return int(
        failed
        or any(f["status"] == "review" for f in files)
        or not any(f["status"] == "translated" for f in files)
    )
