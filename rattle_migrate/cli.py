"""A frontend returns the body of one standalone Rattle crate or raises Rejected."""

import argparse
import json
from pathlib import Path

from . import c

FRONTENDS = {"c": c}


def translate(source, output, frontend):
    source, output = source.resolve(), output.resolve()
    if not source.is_dir() or output.is_relative_to(source):
        raise ValueError("use a source directory and a fresh output outside it")
    paths = sorted(
        p
        for p in source.rglob("*")
        if p.suffix in frontend.extensions
        and not any(x.startswith(".") for x in p.relative_to(source).parts)
    )
    if not paths:
        raise ValueError("no matching source files")
    output.mkdir(parents=True, exist_ok=False)
    files = []
    for path in paths:
        rel = path.relative_to(source)
        record = {"source": rel.as_posix()}
        files.append(record)
        try:
            if path.is_symlink() or not path.is_file() or path.resolve() != path:
                raise frontend.Rejected("expected a regular file")
            body = frontend.translate(path.read_text(encoding="utf8"))
            if body:
                dest = (
                    Path("units")
                    / rel
                    / ("src/main.rt" if "\nfn main()" in body else "src/lib.rt")
                )
                (output / dest).parent.mkdir(parents=True)
                (output / dest).write_text(
                    "#![dialect(Rust)]\n\n" + body + "\n", encoding="utf8"
                )
                record.update(status="translated", output=dest.as_posix())
            else:
                record.update(status="declarations")
        except (frontend.Rejected, UnicodeError) as error:
            record.update(status="review", diagnostic=str(error))
    report = {"language": frontend.language, "files": files}
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    return files


def main():
    parser = argparse.ArgumentParser(
        description="Create standalone Rattle units and report.json"
    )
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--from", dest="language", choices=FRONTENDS, default="c")
    args = parser.parse_args()
    try:
        files = translate(args.source, args.output, FRONTENDS[args.language])
    except (OSError, ValueError) as error:
        parser.error(str(error))
    for item in files:
        print(item["status"], item["source"], item.get("diagnostic", ""))
    return int(
        any(f["status"] == "review" for f in files)
        or not any(f["status"] == "translated" for f in files)
    )
