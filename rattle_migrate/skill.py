"""Install the bundled migration instructions in a requested project only."""

from pathlib import Path


def install(agent, project):
    if project.is_symlink() or not project.is_dir():
        raise ValueError("select an existing project directory")
    content = Path(__file__).with_name("rattle-port.md").read_bytes()
    base = project.resolve()
    directory = {"codex": ".agents", "claude": ".claude"}[agent]
    for name in (directory, "skills", "rattle-port"):
        base = base / name
        if base.is_symlink():
            raise ValueError(f"refusing to install through symlink {base}")
        base.mkdir(exist_ok=True)
    target = base / "SKILL.md"
    if target.is_symlink():
        raise ValueError("refusing to overwrite a symlink")
    try:
        with target.open("xb") as stream:
            stream.write(content)
    except FileExistsError:
        if not target.is_file() or target.read_bytes() != content:
            raise ValueError(f"existing skill differs at {target}, leaving it unchanged") from None
    return target
