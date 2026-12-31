"""Ownership-safe temporary files and manifest-bound transactional publication."""
from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import warnings
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import BinaryIO


def ensure_new_output(path: Path) -> None:
    """Refuse an existing file, directory, symlink, or dangling symlink."""
    if os.path.lexists(path):
        raise FileExistsError("Output already exists; choose a new path to preserve the existing artifact: " + str(path))


def _regular_identity(path: Path) -> tuple[int, int]:
    st = os.lstat(path)
    if not stat.S_ISREG(st.st_mode):
        raise RuntimeError("Expected a regular file, refusing publication: " + str(path))
    return (st.st_dev, st.st_ino)


def _read_regular_digest(path: Path, expected_identity: tuple[int, int]) -> tuple[int, str]:
    """Hash through an opened descriptor and reject path/handle identity changes."""
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        before = os.fstat(fd)
        identity = (before.st_dev, before.st_ino)
        if not stat.S_ISREG(before.st_mode) or identity != expected_identity:
            raise RuntimeError("File identity changed before digest read: " + str(path))
        digest = hashlib.sha256()
        size = 0
        while True:
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
        after = os.fstat(fd)
        if (after.st_dev, after.st_ino) != expected_identity or size != after.st_size:
            raise RuntimeError("File changed while digest was read: " + str(path))
    finally:
        os.close(fd)
    if _regular_identity(path) != expected_identity:
        raise RuntimeError("Path was replaced during digest read: " + str(path))
    return size, digest.hexdigest()


def _completion_manifest(marker_bytes: bytes, records: list[dict[str, object]]) -> bytes:
    """Preserve caller metadata while binding the marker to final artifact names and hashes."""
    try:
        payload = json.loads(marker_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        payload = {"caller_marker_utf8": marker_bytes.decode("utf-8", errors="replace")}
    if not isinstance(payload, dict):
        payload = {"caller_metadata": payload}
    payload["status"] = "VERIFIED_COMPLETE"
    payload["manifest_version"] = 1
    payload["artifacts"] = records
    canonical = json.dumps(records, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    payload["artifacts_sha256"] = hashlib.sha256(canonical).hexdigest()
    return (json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def verify_completion_manifest(marker_path: Path, final_paths: Sequence[Path]) -> bool:
    """Consumer-side verification: never trust a completion marker without rehashing outputs."""
    try:
        payload = json.loads(Path(marker_path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("Completion manifest is missing or invalid") from exc
    if not isinstance(payload, dict) or payload.get("status") != "VERIFIED_COMPLETE" or payload.get("manifest_version") != 1:
        raise RuntimeError("Completion manifest status or version is invalid")
    records = payload.get("artifacts")
    if not isinstance(records, list):
        raise RuntimeError("Completion manifest has no artifact records")
    by_name = {record.get("name"): record for record in records if isinstance(record, dict) and isinstance(record.get("name"), str)}
    paths = [Path(path) for path in final_paths]
    if len(by_name) != len(records) or len(paths) != len(records) or len({path.name for path in paths}) != len(paths):
        raise RuntimeError("Completion manifest artifact set does not match requested outputs")
    for path in paths:
        record = by_name.get(path.name)
        if record is None:
            raise RuntimeError("Output is absent from completion manifest: " + str(path))
        identity = _regular_identity(path)
        size, digest = _read_regular_digest(path, identity)
        if size != record.get("size_bytes") or digest != record.get("sha256"):
            raise RuntimeError("Output does not match completion manifest: " + str(path))
    canonical = json.dumps(records, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if hashlib.sha256(canonical).hexdigest() != payload.get("artifacts_sha256"):
        raise RuntimeError("Completion manifest digest is invalid")
    return True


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


def _cleanup_published(path: Path, identity: tuple[int, int]) -> None:
    """Remove only a directory entry this call successfully created and still owns."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    if not stat.S_ISREG(st.st_mode) or (st.st_dev, st.st_ino) != identity:
        return
    os.unlink(path)


def publish_verified_outputs(
    staged_paths: Sequence[Path],
    final_paths: Sequence[Path],
    marker_path: Path,
    marker_bytes: bytes,
    verify: Callable[[Path], object],
) -> str:
    """Publish a manifest-bound output set; return a distinct committed-cleanup warning state."""
    if not staged_paths or len(staged_paths) != len(final_paths):
        raise ValueError("staged_paths and final_paths must have the same non-zero length")
    staged_set = [Path(path) for path in staged_paths]
    final_set = [Path(path) for path in final_paths]
    marker = Path(marker_path)
    if len(set(final_set + [marker])) != len(final_set) + 1:
        raise ValueError("Final output and completion marker paths must be distinct")
    if len(set(staged_set)) != len(staged_set) or len({path.name for path in final_set}) != len(final_set):
        raise ValueError("Staged paths and final artifact names must be distinct")
    for path in (*final_set, marker):
        ensure_new_output(path)

    staged_identities: list[tuple[int, int]] = []
    records: list[dict[str, object]] = []
    for staged, final in zip(staged_set, final_set):
        identity = _regular_identity(staged)
        verify(staged)
        if _regular_identity(staged) != identity:
            raise RuntimeError("Staged output identity changed during verification: " + str(staged))
        size, digest = _read_regular_digest(staged, identity)
        staged_identities.append(identity)
        records.append({"name": final.name, "size_bytes": size, "sha256": digest})

    # A path is rollback-owned only after os.link returns successfully.
    created: list[tuple[Path, tuple[int, int]]] = []
    marker_tmp: Path | None = None
    marker_identity: tuple[int, int] | None = None

    def validate_final(final: Path, identity: tuple[int, int], record: dict[str, object]) -> None:
        if _regular_identity(final) != identity:
            raise RuntimeError("Published output was replaced: " + str(final))
        verify(final)
        if _regular_identity(final) != identity:
            raise RuntimeError("Published output was replaced during verification: " + str(final))
        size, digest = _read_regular_digest(final, identity)
        if size != record["size_bytes"] or digest != record["sha256"]:
            raise RuntimeError("Published output differs from staged manifest: " + str(final))

    try:
        for staged, final, identity in zip(staged_set, final_set, staged_identities):
            os.link(staged, final)
            created.append((final, identity))
            if _regular_identity(final) != identity:
                raise RuntimeError("Published output identity differs from staged inode: " + str(final))

        for final, identity, record in zip(final_set, staged_identities, records):
            validate_final(final, identity, record)

        marker_tmp, marker_stream, marker_identity = create_owned_temp(marker)
        manifest_bytes = _completion_manifest(marker_bytes, records)
        with marker_stream as stream:
            stream.write(manifest_bytes)
            stream.flush()
            os.fsync(stream.fileno())

        # Revalidate every final output after marker staging, immediately before commit.
        for final, identity, record in zip(final_set, staged_identities, records):
            validate_final(final, identity, record)

        os.link(marker_tmp, marker)
        created.append((marker, marker_identity))
        if _regular_identity(marker) != marker_identity:
            raise RuntimeError("Completion marker identity differs from staged inode: " + str(marker))
        if marker.read_bytes() != manifest_bytes:
            raise RuntimeError("Completion marker readback mismatch")

        # Catch late replacement before returning. Consumers must still verify the
        # manifest at use time because no multi-path filesystem commit is atomic.
        for final, identity, record in zip(final_set, staged_identities, records):
            validate_final(final, identity, record)
        verify_completion_manifest(marker, final_set)
    except BaseException as original:
        cleanup_errors: list[str] = []
        for path, identity in reversed(created):
            try:
                _cleanup_published(path, identity)
            except BaseException as cleanup_exc:
                cleanup_errors.append(str(path) + ": " + str(cleanup_exc))
        if marker_tmp is not None and marker_identity is not None:
            try:
                cleanup_owned_temp(marker_tmp, marker_identity)
            except BaseException as cleanup_exc:
                cleanup_errors.append(str(marker_tmp) + ": " + str(cleanup_exc))
        if cleanup_errors:
            raise RuntimeError("Output-set publication failed and rollback/cleanup was incomplete: " + "; ".join(cleanup_errors)) from original
        raise

    if marker_tmp is not None and marker_identity is not None:
        try:
            cleanup_owned_temp(marker_tmp, marker_identity)
        except BaseException as cleanup_exc:
            warnings.warn(
                "COMMITTED_CLEANUP_WARNING: outputs and completion manifest are verified, "
                "but the marker temporary file could not be removed: " + str(cleanup_exc),
                RuntimeWarning,
                stacklevel=2,
            )
            return "COMMITTED_CLEANUP_WARNING"
    return "VERIFIED_COMPLETE"
