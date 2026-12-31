"""Runtime regression tests for ownership-safe temporary file cleanup."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from output_guard import create_owned_temp, cleanup_owned_temp


def main() -> None:
    builder_source = Path(__file__).with_name("build_dav3pro_exe_offline.py").read_text(encoding="utf-8")
    assert "os.getpid()" not in builder_source
    assert "create_owned_temp(" in builder_source
    assert "cleanup_owned_temp(" in builder_source


    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        target = root / "candidate.exe"
        legacy_collision = root / (".%s.%s.tmp" % (target.name, os.getpid()))
        sentinel = b"do-not-delete-preexisting-collision"
        legacy_collision.write_bytes(sentinel)


        temp_path, stream, identity = create_owned_temp(target)
        with stream:
            stream.write(b"owned temporary bytes")
            stream.flush()
            os.fsync(stream.fileno())
        assert temp_path != legacy_collision
        assert temp_path.read_bytes() == b"owned temporary bytes"
        cleanup_owned_temp(temp_path, identity)
        assert not temp_path.exists()
        assert legacy_collision.read_bytes() == sentinel


        swapped, stream, swapped_identity = create_owned_temp(target)
        stream.close()
        swapped.unlink()
        swapped.mkdir()
        try:
            cleanup_owned_temp(swapped, swapped_identity)
        except RuntimeError:
            pass
        else:
            raise AssertionError("cleanup must reject a replaced temporary path")
        assert swapped.is_dir()


        existing = root / "existing.exe"
        existing.write_bytes(sentinel)
        staged, stream, staged_identity = create_owned_temp(existing)
        with stream:
            stream.write(b"new candidate")
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(staged, existing)
        except FileExistsError:
            pass
        else:
            raise AssertionError("no-overwrite publication must reject a late collision")
        cleanup_owned_temp(staged, staged_identity)
        assert existing.read_bytes() == sentinel


        gone, stream, gone_identity = create_owned_temp(target)
        stream.close()
        gone.unlink()
        cleanup_owned_temp(gone, gone_identity)


    print("PASS ownership-safe temp creation, collision preservation, replacement refusal, and cleanup")


if __name__ == "__main__":
    main()
