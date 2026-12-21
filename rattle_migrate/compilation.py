"""Read selected Clang compilation database fields as data. Never run build commands."""

import json
import os
import re
import shlex
from dataclasses import dataclass
from pathlib import Path

STANDARDS = ("c99", "c11", "c17", "gnu99", "gnu11", "gnu17")
DIRECTORIES = ("-I", "-iquote", "-isystem")


def macro(flag, value):
    if (
        not re.fullmatch(r"[A-Za-z_]\w*(?:=[^\0\r\n]*)?", value, re.ASCII)
        or flag == "-U"
        and "=" in value
    ):
        raise ValueError(f"invalid {flag} option")
    return flag + value


def include(root, path):
    directory = path.resolve()
    if not directory.is_relative_to(root) or not directory.is_dir():
        raise ValueError("include paths must name directories inside the input")
    return directory.relative_to(root).as_posix()


def header(root, path):
    source = Path(os.path.abspath(path))
    if (
        source.suffix not in (".h", ".inc", ".inl", ".def")
        or not source.is_relative_to(root)
        or source.resolve() != source
        or not source.is_file()
        or any(name.startswith(".") for name in source.relative_to(root).parts)
    ):
        raise ValueError(
            "preincluded headers must be regular, visible project headers inside the input"
        )
    return source.relative_to(root).as_posix()


@dataclass(frozen=True)
class Configuration:
    standard: str
    flags: tuple

    def command(self, root):
        result = ["-std=" + self.standard]
        for option, value in self.flags:
            if option in DIRECTORIES or option == "-include":
                result.extend((option, str(root / value)))
            else:
                result.append(macro(option, value))
        return result

    def report(self):
        # Store only selected per-unit flags. The original command can include
        # private local paths, linker options and details of unrelated tools.
        return {
            "standard": self.standard,
            "flags": [f"{option}{value}" for option, value in self.flags],
        }


def arguments(entry):
    if "arguments" in entry:
        argv = entry["arguments"]
    elif isinstance(entry.get("command"), str):
        argv = shlex.split(entry["command"])
    else:
        raise ValueError("expected command or arguments")
    if (
        not isinstance(argv, list)
        or len(argv) < 2
        or any(not isinstance(a, str) or "\0" in a for a in argv)
    ):
        raise ValueError("expected a list of compiler arguments")
    return argv[1:]


def parse(entry, root, directory, source, default):
    standard = default
    flags = []
    args = iter(arguments(entry))

    def following(option):
        value = next(args, None)
        if not value or value.startswith("-"):
            raise ValueError("missing argument after " + option)
        return value

    seen = False
    for arg in args:
        if arg in ("-c", "-S", "-MD", "-MMD", "-MP", "-fPIC", "-fpic", "-fPIE", "-fpie"):
            continue
        if arg in ("-o", "-MT", "-MQ", "-MF"):
            following(arg)
            continue
        if re.fullmatch(r"(?:-O[0123gsz]?|-g[0-3]?|-W[\w=-]*|-w|-M[TFQ].+|-o.+)", arg):
            continue
        if arg == "-include":
            flags.append((arg, header(root, directory / following(arg))))
            continue
        if arg.startswith("-std="):
            standard = arg[5:]
            if standard not in STANDARDS:
                raise ValueError(f"unsupported language standard {standard}")
            continue
        if arg.startswith(("-D", "-U", *DIRECTORIES)):
            option = next(p for p in ("-D", "-U", *DIRECTORIES) if arg.startswith(p))
            value = arg[len(option) :] or following(option)
            if option in DIRECTORIES:
                value = include(root, directory / value)
            else:
                macro(option, value)
            flags.append((option, value))
            continue
        if not arg.startswith(("-", "@")) and (directory / arg).resolve() == source:
            seen = True
            continue
        raise ValueError(
            f"unsupported compilation argument {arg!r}, use explicit CLI flags instead"
        )
    if not seen:
        raise ValueError("command must name its own .c source")
    return Configuration(standard, tuple(flags))


def read(path, root, paths, options):
    if not options.project or path.is_symlink() or not path.is_file():
        raise ValueError("--compile-commands needs --project and a regular JSON file")
    path = path.resolve()
    entries = json.loads(path.read_text(encoding="utf8"))
    if not isinstance(entries, list):
        raise ValueError("expected an array in --compile-commands")
    available = {p for p in paths if not p.is_symlink() and p.suffix == ".c"}
    result = {}
    for index, entry in enumerate(entries):
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("file"), str)
            or not isinstance(entry.get("directory"), str)
        ):
            raise ValueError(f"entry {index} needs a file and directory")
        directory = path.parent / entry["directory"]
        raw = directory / entry["file"]
        if raw.suffix != ".c":
            continue
        source = raw.resolve()
        if options.units and source not in available:
            continue
        if raw.is_symlink() or source not in available:
            raise ValueError(f"entry {index} is outside the .c inventory, select files with --unit")
        if source in result:
            raise ValueError(
                f"multiple commands for {source.relative_to(root)}, select one configuration"
            )
        try:
            result[source] = parse(entry, root, directory, source, options.standard)
        except ValueError as error:
            raise ValueError(f"{source.relative_to(root)}: {error}") from error
    if not result or options.units and set(result) != available:
        raise ValueError("missing a selected C source in --compile-commands")
    return result
