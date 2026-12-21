"""Read typed C syntax trees. No build-system commands or flags from source files."""

import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import compilation, headers
from .c import Rejected


@dataclass(frozen=True)
class Options:
    functions: tuple = ()
    units: tuple = ()
    standard: str = "gnu11"
    includes: tuple = ()
    headers: tuple = ()
    defines: tuple = ()
    undefines: tuple = ()
    strict: bool = False
    project: bool = False
    frontend: str = "auto"
    bazel: bool = False
    verify: bool = False
    database: Path | None = None

    def preprocessor_flags(self, root):
        flags = []
        for source in self.headers:
            name = compilation.header(root, root / source)
            flags.extend(["-include", str(root / name)])
        for directory in self.includes:
            relative = compilation.include(root, root / directory)
            flags.extend(["-I", str(root / relative)])
        for flag, args in [("-D", self.defines), ("-U", self.undefines)]:
            flags.extend(compilation.macro(flag, value) for value in args)
        return flags

    @property
    def needs_clang(self):
        return (
            bool(self.functions)
            or self.project
            or self.frontend == "clang"
            or self.standard != "gnu11"
            or bool(self.headers or self.includes or self.defines or self.undefines)
        )


def compiler():
    """Select a usable local toolchain, falling back to the bundled Clang."""
    failures = []
    for name in ("clang", *(f"clang-{v}" for v in range(23, 15, -1))):
        path = shutil.which(name)
        if path:
            command = [os.path.abspath(path)]
            try:
                resource = subprocess.check_output(
                    command + ["-print-resource-dir"], stderr=subprocess.PIPE, text=True, timeout=10
                )
                directory = Path(resource.strip())
                if not directory.is_absolute() or not (directory / "include").is_dir():
                    raise ValueError("missing Clang resource headers")
                return command, directory
            except (OSError, ValueError, subprocess.SubprocessError):
                failures.append(name)
    try:
        import ziglang
    except ImportError:
        raise Rejected(
            (f"unusable {', '.join(failures)}. " if failures else "")
            + "requires Clang with C headers or pip install 'rattle-migrate[clang]'"
        ) from None
    folder = Path(ziglang.__file__).parent
    return [str(folder / "zig"), "clang"], folder / "lib"


def project_files(root):
    for base, dirs, files in os.walk(root):
        here = Path(base)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not (here / d).is_symlink())
        for item in sorted(files):
            if not item.startswith("."):
                yield here / item


def overlay(root, resource):
    # Restrict preprocessing to the source inventory and toolchain include trees.
    # In particular, an absolute #include must not read an unrelated user file.
    roots = [
        {"type": "directory-remap", "name": str(path), "external-contents": str(path)}
        for path in (Path("/usr/include"), resource / "include")
    ]
    for path in project_files(root):
        if path.suffix not in {".h", ".c", ".inc", ".inl", ".def", ".i"}:
            continue
        if not path.is_symlink() and path.is_file():
            roots.append({"type": "file", "name": str(path), "external-contents": str(path)})
    return {"version": 0, "fallthrough": False, "roots": roots}


def location(n):
    loc = n.get("loc") or n.get("range", {}).get("begin", {})
    return loc.get("expansionLoc", loc)


class Parser:
    """One preprocessor configuration per translation run."""

    def __init__(self, root, options):
        self.root = root
        command, resource = compiler()
        self.resource = resource
        self.recover = not options.strict
        self.snippet = self.recover and not options.project
        self.documented_types = self.snippet and not options.headers
        self.compiler = command
        self.map = tempfile.TemporaryDirectory(prefix="rattle-includes-")
        vfs = Path(self.map.name) / "vfs.json"
        self.forward = Path(self.map.name) / "forward.h"
        mapping = overlay(root, resource)
        mapping["roots"].append(
            {"type": "file", "name": str(self.forward), "external-contents": str(self.forward)}
        )
        vfs.write_text(json.dumps(mapping), encoding="utf8")
        self.command = [
            *command,
            "--no-default-config",
            "-resource-dir",
            str(resource),
            "-ivfsoverlay",
            str(vfs),
            "-x",
            "c",
            "-target",
            "x86_64-linux-gnu",
            "-fsyntax-only",
            "-fno-color-diagnostics",
            "-ferror-limit=3",
            "-Xclang",
            "-ast-dump=json",
            # Ask glibc for function declarations instead of locale table macros.
            "-D__NO_CTYPE=1",
            "-Werror=implicit-function-declaration",
            "-Werror=incompatible-pointer-types",
            "-Werror=format",
            "-Wall",
            "-Wno-unused",
            "-Wno-unused-parameter",
        ]
        self.default = compilation.Configuration(options.standard, ())
        self.flags = options.preprocessor_flags(root)

    def close(self):
        self.map.cleanup()

    def parse(self, path, config=None):
        flags = (config or self.default).command(self.root)
        rel = path.relative_to(self.root).as_posix()
        added = set()
        declarations = {}
        record = None
        for attempt in range(7):
            includes = []
            if self.snippet and self.default.standard.startswith("gnu"):
                # Accept Clang's legacy C integer declarations only with
                # a reported diagnostic, never for a strict project.
                includes.append("-Wno-error=implicit-int")
            if added or declarations or record:
                lines = headers.preamble(added, flags + self.flags)
                lines.extend(declarations.values())
                if record:
                    lines.append(record)
                self.forward.write_text("\n".join(lines) + "\n", encoding="utf8")
                includes.extend(["-include", str(self.forward)])
            result, diagnostics, messages = self.run(rel, flags + includes)
            if result.returncode == 0:
                if record:
                    messages.insert(0, f"{rel}: supplied documented host declaration {record}")
                if declarations:
                    names = ", ".join(sorted(declarations))
                    messages.insert(
                        0, f"{rel}: used later definitions for forward calls to {names}"
                    )
                if added:
                    names = ", ".join(f"<{name}.h>" for name in sorted(added))
                    messages.insert(
                        0, f"{rel}: supplied missing standard declarations from {names}"
                    )
                return self.nodes(result.stdout), messages
            errors = [s for s in messages if "error:" in s]
            more = headers.missing(errors) - added
            if self.recover and not more and attempt < 6 and result.stdout:
                if self.documented_types and not record and any("incomplete" in e for e in errors):
                    record = headers.documented_record(path.read_text(encoding="utf8"), errors)
                    if record:
                        continue
                forward = headers.prototypes(errors, self.nodes(result.stdout), rel)
                if forward.keys() - declarations.keys():
                    declarations.update(forward)
                    continue
            if not self.recover or not more or attempt == 6:
                raise Rejected(
                    "Clang: "
                    + (errors or messages or diagnostics.splitlines() or ["parse failed"])[0]
                )
            added.update(more)

    def run(self, rel, flags):
        try:
            result = subprocess.run(
                [*self.command, *flags, *self.flags, "./" + rel],
                cwd=self.root,
                capture_output=True,
                timeout=30,
                env={
                    k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "LC_ALL", "TMPDIR")
                },
            )
        except subprocess.TimeoutExpired:
            raise Rejected("Clang parsing timed out") from None
        diagnostics = result.stderr.decode("utf8", "replace").replace(str(self.root) + "/", "")
        diagnostics = diagnostics.replace(str(self.forward), "<inferred-declarations>")
        diagnostics = diagnostics.replace(str(self.resource / "include") + "/", "<clang>/")
        messages = [s for s in diagnostics.splitlines() if "error:" in s or "warning:" in s]
        return result, diagnostics, messages

    def nodes(self, data):
        try:
            nodes = json.loads(data)["inner"]
        except (ValueError, KeyError, RecursionError):
            raise Rejected("could not read the Clang syntax tree") from None
        # Clang abbreviates repeated file locations. Track the last explicit file
        # so a declaration from a project header stays distinct from a libc one.
        current = None
        for n in nodes:
            loc = location(n)
            if "file" in loc:
                current = (self.root / loc["file"]).resolve()
            n["local"] = bool(
                current and current.is_relative_to(self.root) and not n.get("isImplicit")
            )
            if n["local"]:
                n["source"] = current.relative_to(self.root).as_posix()
            elif current == self.forward and n.get("kind") == "RecordDecl":
                n["local"] = True
        return nodes
