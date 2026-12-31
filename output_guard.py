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

from collections.abc import Callable, Sequence


def _regular_identity(path: Path) -> tuple[int, int]:
    st = os.lstat(path)
    if not stat.S_ISREG(st.st_mode):
        raise RuntimeError("Expected regular staged file: " + str(path))
    return (st.st_dev, st.st_ino)


def _cleanup_published(path: Path, identity: tuple[int, int]) -> None:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    if not stat.S_ISREG(st.st_mode) or (st.st_dev, st.st_ino) != identity:
        return
    os.unlink(path)


def publish_verified_outputs(staged_paths: Sequence[Path], final_paths: Sequence[Path],
                             marker_path: Path, marker_bytes: bytes,
                             verify: Callable[[Path], object]) -> None:
    if not staged_paths or len(staged_paths) != len(final_paths):
        raise ValueError("Staged and final output sets must have the same non-zero length")
    finals = [Path(p) for p in final_paths]
    marker = Path(marker_path)
    if len(set(finals + [marker])) != len(finals) + 1:
        raise ValueError("Final output and marker paths must be distinct")
    for path in (*finals, marker):
        ensure_new_output(path)
    identities = []
    for path in staged_paths:
        identity = _regular_identity(Path(path))
        verify(Path(path))
        if _regular_identity(Path(path)) != identity:
            raise RuntimeError("Staged output changed during verification: " + str(path))
        identities.append(identity)
    published = []
    marker_tmp = None
    marker_identity = None
    try:
        for staged, final, identity in zip(staged_paths, finals, identities):
            published.append((final, identity))
            os.link(staged, final)
            if _regular_identity(final) != identity:
                raise RuntimeError("Published output identity mismatch: " + str(final))
        for final, identity in zip(finals, identities):
            if _regular_identity(final) != identity:
                raise RuntimeError("Published output replaced before verification: " + str(final))
            verify(final)
            if _regular_identity(final) != identity:
                raise RuntimeError("Published output replaced during verification: " + str(final))
        marker_tmp, stream, marker_identity = create_owned_temp(marker)
        with stream as f:
            f.write(marker_bytes)
            f.flush()
            os.fsync(f.fileno())
        published.append((marker, marker_identity))
        os.link(marker_tmp, marker)
        if _regular_identity(marker) != marker_identity or marker.read_bytes() != marker_bytes:
            raise RuntimeError("Completion marker readback or identity mismatch")
    except BaseException:
        cleanup_errors = []
        for path, identity in reversed(published):
            try:
                _cleanup_published(path, identity)
            except BaseException as exc:
                cleanup_errors.append(f"{path}: {exc}")
        if cleanup_errors:
            raise RuntimeError("Output-set rollback incomplete: " + "; ".join(cleanup_errors))
        raise
    finally:
        if marker_tmp is not None and marker_identity is not None:
            cleanup_owned_temp(marker_tmp, marker_identity)
