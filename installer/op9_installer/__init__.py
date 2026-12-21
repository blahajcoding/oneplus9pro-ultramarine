"""Automated installer backend and libadwaita GUI for Ultramarine Linux 45 on OnePlus 9 Pro."""

from __future__ import annotations

from pathlib import Path

__version__ = "0.1.0"
DEFAULT_REPO = "blahajcoding/oneplus9pro-ultramarine"
DEFAULT_DISTROBOX_NAME = "op9-fedora45"
DEFAULT_DISTROBOX_IMAGE = "registry.fedoraproject.org/fedora:45"


def find_repo_root(start: Path | None = None) -> Path:
    """Locate the oneplus9pro-ultramarine repository root."""
    candidates = []
    if start is not None:
        candidates.append(start.resolve())
    candidates.append(Path(__file__).resolve().parent)
    candidates.append(Path.cwd().resolve())

    for base in candidates:
        for parent in (base, *base.parents):
            if (parent / "scripts" / "build-rootfs.sh").is_file() and (
                parent / "tools" / "pil-squash.py"
            ).is_file():
                return parent
    raise FileNotFoundError(
        "Could not locate repository root containing scripts/build-rootfs.sh and tools/pil-squash.py"
    )
