"""Safe ownership-aware temporary files for offline artifact builders."""
from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path
from typing import BinaryIO


def ensure_new_output(path: Path) -> None:
    """Refuse an existing file, directory, symlink, or dangling symlink."""
    if os.path.lexists(path):
        raise FileExistsError("Output already exists; choose a new path to preserve the existing artifact: " + str(path))


def create_owned_temp(target: str | os.PathLike[str]) -> tuple[Path, BinaryIO, tuple[int, int]]:
    """Create a unique same-directory temporary file and return its identity."""
    target_path = Path(target)
    fd, name = tempfile.mkstemp(prefix="." + target_path.name + ".", suffix=".tmp", dir=str(target_path.parent))
    st = os.fstat(fd)
    identity = (st.st_dev, st.st_ino)
    try:
        stream = os.fdopen(fd, "wb")
    except BaseException:
        os.close(fd)
        cleanup_owned_temp(Path(name), identity)
        raise
    return Path(name), stream, identity


def cleanup_owned_temp(path: Path, identity: tuple[int, int]) -> None:
    """Remove only the regular-file inode created by create_owned_temp."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    if not stat.S_ISREG(st.st_mode) or (st.st_dev, st.st_ino) != identity:
        raise RuntimeError("Temporary path ownership changed; refusing cleanup: " + str(path))
    os.unlink(path)
