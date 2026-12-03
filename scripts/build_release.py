"""Build release ZIPs using only the tracked runtime at a Git revision."""

import argparse
import hashlib
import json
import subprocess
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = "custom_components/ede/"


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(ROOT), *args])


def _write(path: Path, files: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        for name, contents in sorted(files.items()):
            member = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            member.create_system = 3
            member.external_attr = 0o100644 << 16
            archive.writestr(member, contents, compress_type=zipfile.ZIP_STORED)
    with zipfile.ZipFile(path) as archive:
        assert archive.testzip() is None
        assert {name: archive.read(name) for name in archive.namelist()} == files


def build(revision: str, output: Path) -> None:
    commit = git("rev-parse", f"{revision}^{{commit}}").decode().strip()
    files = {}
    for row in git("ls-tree", "-r", "-z", commit, "--", RUNTIME).split(b"\0"):
        if not row:
            continue
        header, name = row.split(b"\t", 1)
        mode, kind, sha = header.decode().split()
        member = name.decode().removeprefix(RUNTIME)
        if (
            mode != "100644"
            or kind != "blob"
            or Path(member).suffix not in {".py", ".json", ".js", ".png"}
            or any(part.startswith(".") or part == "__pycache__" for part in Path(member).parts)
        ):
            raise ValueError(f"Unexpected distributable member: {member}")
        files[member] = git("cat-file", "blob", sha)
    required = {
        "manifest.json",
        "__init__.py",
        "config_flow.py",
        "sensor.py",
        "binary_sensor.py",
        "runtime.py",
        "diagnostics.py",
        "translations/en.json",
        "frontend/ede-panel.js",
        "brand/icon.png",
        "core/assurance.py",
        "schemas/config-v1.schema.json",
    }
    if missing := required - files.keys():
        raise ValueError(f"Runtime is incomplete: {sorted(missing)}")
    manifest = json.loads(files["manifest.json"])
    hacs = json.loads(git("show", f"{commit}:hacs.json"))
    if not hacs.get("zip_release") or hacs.get("filename") != "ede.zip":
        raise ValueError("hacs.json must name the built integration ZIP")

    for name in ("LICENSE", "NOTICE"):
        files[name] = git("show", f"{commit}:{name}")

    output.mkdir(parents=True, exist_ok=True)
    integration = output / "ede.zip"
    recovery = output / f"ede-v{manifest['version']}-recovery.zip"
    _write(integration, files)
    _write(recovery, {RUNTIME + name: content for name, content in files.items()})
    checksums = "".join(
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n"
        for path in (integration, recovery)
    )
    (output / "SHA256SUMS").write_text(checksums, encoding="ascii", newline="\n")
    print(f"Built {commit} into {output.resolve()}")
    print(checksums, end="")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", default="HEAD")
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / "d0")
    arguments = parser.parse_args()
    build(arguments.revision, arguments.output)
