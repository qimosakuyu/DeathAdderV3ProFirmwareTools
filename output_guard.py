"""Atomic output path preflight shared by offline artifact builders."""
import os
from pathlib import Path


def ensure_new_output(path: Path) -> None:
    """Refuse an existing file, directory, symlink, or dangling symlink."""
    if os.path.lexists(path):
        raise FileExistsError(
            f"Output already exists; choose a new path to preserve the existing artifact: {path}"
        )
