"""`orpheus aux-build`: build the aux renderer from an auxlang checkout and
check that it works here. Run it after every change to the checkout."""

from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path

from . import backends, paths
from .constants import SR
from .midi import Note

RENDERER = Path("apps/cli/bin/aux-render.js")


def aux_build(checkout: str | None = None) -> None:
    repo = Path(checkout).expanduser().resolve() if checkout else _known_checkout()
    if not (repo / RENDERER).exists():
        raise FileNotFoundError(
            f"{repo} has no {RENDERER}: is it an auxlang checkout, on a branch "
            "with the CLI? (docs/MAINTENANCE.md)")
    branch = subprocess.run(["git", "-C", repo, "log", "-1", "--format=%h %s (%D)"],
                            capture_output=True, text=True).stdout.strip()
    print(f"building {repo}\n  at {branch}")
    # pinned: newer ones ship a binary that does not start on NixOS
    pnpm = [paths.require_tool("npx"), "--yes", "pnpm@10"]
    subprocess.run([*pnpm, "install", "--frozen-lockfile"], cwd=repo, check=True)
    subprocess.run([*pnpm, "--filter", "@auxlang/cli", "build"], cwd=repo, check=True)
    if checkout:
        _use(repo)
    _check()


def _render_script() -> Path:
    return paths.root() / "aux" / "render"


def _known_checkout() -> Path:
    """The checkout aux/render runs from."""
    script = _render_script()
    found = script.exists() and re.search(
        rf"(\S+)/{re.escape(str(RENDERER))}", script.read_text())
    if not found:
        raise FileNotFoundError(
            "which auxlang? Run once with its path: orpheus aux-build ~/path/to/auxlang")
    return Path(found[1])


def _use(repo: Path) -> None:
    script = _render_script()
    script.parent.mkdir(exist_ok=True)
    script.write_text(
        "#!/usr/bin/env bash\n# written by `orpheus aux-build`\n"
        f'exec node "{repo / RENDERER}" "$@"\n')
    script.chmod(0o755)


def _check() -> None:
    """Start the renderer and play a few notes through every patch."""
    renderer = backends.renderer()
    print(f"renderer {renderer.build} speaks protocol {backends.PROTOCOL}")
    failed = []
    with tempfile.TemporaryDirectory() as tmp:
        for patch in sorted(backends.patch_dir().glob("*.js")):
            # kick, snare, hat and two pitched notes: something for any patch
            notes = [Note(i / 2, 0.4, pitch, 100)
                     for i, pitch in enumerate((36, 38, 42, 48, 60))]
            job, out = Path(tmp) / f"{patch.stem}.json", Path(tmp) / f"{patch.stem}.f32"
            job.write_bytes(backends.build_job(patch.stem, notes, 120, 2, 1, False))
            try:
                renderer.render(job, 0, 2 * SR, 0, out)
                silent = not any(out.read_bytes())
                problem = "is silent" if silent else None
            except Exception as e:
                problem = str(e)
            print(f"  {patch.stem:20s} {problem or 'ok'}")
            if problem:
                failed.append(patch.stem)
    if failed:
        raise RuntimeError("these patches no longer work with this auxlang: "
                           + ", ".join(failed))
    print("done. Stems that use aux will re-render by themselves.")
