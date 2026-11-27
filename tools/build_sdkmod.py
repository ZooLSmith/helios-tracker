# Builds helios_tracker.sdkmod - a zip holding helios_tracker/... (git's files: tracked, or new and not ignored, as
# they are in the working tree, without the dev ones) - into _work/dist/. Put it in the game's sdk_mods to run it.
#   python tools/build_sdkmod.py
import re
import subprocess
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = "helios_tracker"
DEV_FILES = {"reload.py"}  # (logs, .cache/, autoexec scripts: gitignored, so never listed)


def build(out: Path | None = None, version: str | None = None, quiet: bool = False) -> Path:
    """The .sdkmod (default: _work/dist/); `version`: its pyproject's instead (a test release's)."""
    listed = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", PACKAGE], cwd=ROOT, capture_output=True, check=True)
    names = sorted(n for n in listed.stdout.decode("utf-8").split("\0") if n)
    out = out or ROOT / "_work" / "dist" / f"{PACKAGE}.sdkmod"
    out.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name in names:
            rel = name[len(PACKAGE) + 1 :]
            if rel in DEV_FILES or "__pycache__" in name:
                continue
            src = ROOT / name
            if not src.is_file():  # (deleted in the working tree, not committed yet)
                continue
            if version and rel == "pyproject.toml":
                text = src.read_text(encoding="utf-8")
                z.writestr(name, re.sub(r'(?m)^version = ".*"$', f'version = "{version}"', text, count=1))
            else:
                z.write(src, name)
            count += 1
    if not quiet:
        print(f"{out} ({count} files, {out.stat().st_size // 1024} KB)")
    return out


if __name__ == "__main__":
    build()
