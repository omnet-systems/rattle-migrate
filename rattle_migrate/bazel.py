"""Write an external Rattle workspace and optionally build its proof targets."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RATTLE_REVISION = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
BAZEL_VERSION = "9.3.1"


def validate(paths, root):
    for path in paths:
        relative = path.relative_to(root)
        if any(not re.fullmatch(r"[-+.A-Za-z0-9_]+", part) for part in relative.parts):
            raise ValueError(
                f"unsupported Bazel package path {relative}, use --project or omit --bazel"
            )


def write_workspace(output, records, *, optimize=False):
    """Keep the local toolchain path out of the generated workspace and report."""
    (output / ".bazelversion").write_text(BAZEL_VERSION + "\n", encoding="utf8")
    (output / "MODULE.bazel").write_text(
        '# Build with bazel build --override_module=rattle="$RATTLE_ROOT" //units/...\n'
        'bazel_dep(name = "rattle")\n',
        encoding="utf8",
    )
    for entry in records:
        if entry["status"] != "translated":
            continue
        dest = Path(entry["output"])
        package = dest.parent.parent
        rule = "rattle_binary" if dest.name == "main.rt" else "rattle_library"
        flags = ""
        if optimize and rule == "rattle_binary":
            flags = "    fallback = False,\n    o3 = True,\n    whole_program = True,\n"
        (output / package / "BUILD.bazel").write_text(
            f'load("@rattle//bazel:rules.bzl", "{rule}")\n\n'
            f'{rule}(\n    name = "port",\n{flags}    deps = ["@rattle//library/std"],\n)\n',
            encoding="utf8",
        )
        entry["bazel_target"] = f"//{package.as_posix()}:port"


def toolchain():
    """Check the trusted tools before a user-requested native build."""
    executable = shutil.which(os.environ.get("BAZEL", "bazel"))
    location = os.environ.get("RATTLE_ROOT")
    if not executable:
        raise ValueError("install Bazelisk as bazel or set BAZEL to a Bazel executable")
    if not location:
        raise ValueError("set RATTLE_ROOT to the Rattle checkout directory containing bootstrap.sh")
    root = Path(location).resolve()
    if not (root / "MODULE.bazel").is_file() or not os.access(root / "build/rattle", os.X_OK):
        raise ValueError("bootstrap Rattle first, RATTLE_ROOT needs MODULE.bazel and build/rattle")
    return os.path.abspath(executable), root


def build(workspace, targets, *, events=None):
    """Request Rattle's default proof rules. Never run the generated programs."""
    command, root = toolchain()
    startup = []
    cache = []
    if os.environ.get("RATTLE_BAZEL_CACHE"):
        directory = Path(os.environ["RATTLE_BAZEL_CACHE"]).resolve()
        startup.append("--output_user_root=" + str(directory))
        # Each fresh migration has its own output base. Share successful
        # build actions, including the standard library, across those bases.
        cache.append("--disk_cache=" + str(directory / "actions"))
    result = subprocess.run(
        [
            command,
            *startup,
            "--max_idle_secs=180",
            "--host_jvm_args=-Xmx2g",
            "--ignore_all_rc_files",
            "build",
            *cache,
            "--keep_going",
            *(["--build_event_json_file=" + str(events)] if events else []),
            "--jobs=" + os.environ.get("RATTLE_JOBS", "4"),
            "--override_module=rattle=" + str(root),
            *targets,
        ],
        cwd=workspace,
        stdout=sys.stderr,
        check=False,
    )
    return result.returncode


def verify(workspace, targets):
    """Map explicit errors in a failed batch without overstating partial successes."""
    if len(targets) == 1:
        code = build(workspace, targets)
        return code, set(targets) if code else set()
    failed = set()
    with tempfile.TemporaryDirectory(prefix="rattle-events-") as folder:
        events = Path(folder, "build.json")
        code = build(workspace, targets, events=events)
        if code and events.is_file():
            with events.open(encoding="utf8", errors="replace") as lines:
                for line in lines:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        # A failed Bazel process may have left a truncated final line.
                        continue
                    label = event.get("id", {}).get("targetCompleted", {}).get("label")
                    if (
                        label in targets
                        and "completed" in event
                        and not event["completed"].get("success")
                    ):
                        failed.add(label)
    return code, failed
