"""Runtime regression tests for ownership-safe temporary file cleanup."""
from __future__ import annotations

import os
import tempfile
from unittest import mock
from pathlib import Path

from output_guard import create_owned_temp, cleanup_owned_temp, publish_verified_outputs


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



    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        staged = [root / "stage-unlock.exe", root / "stage-rollback.exe"]
        final = [root / "unlock.exe", root / "rollback.exe"]
        marker = root / "build-complete.json"
        staged[0].write_bytes(b"unlock"); staged[1].write_bytes(b"rollback")
        expected = {p.name: p.read_bytes() for p in staged}
        def verify(path):
            assert path.read_bytes() == expected[path.name]
        publish_verified_outputs(staged, final, marker, b'{"status":"VERIFIED_COMPLETE"}', verify)
        assert [p.read_bytes() for p in final] == [b"unlock", b"rollback"]
        assert marker.read_bytes() == b'{"status":"VERIFIED_COMPLETE"}'

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        staged = [root / "stage-a", root / "stage-b"]
        final = [root / "final-a", root / "final-b"]
        marker = root / "complete.json"
        for p in staged: p.write_bytes(b"candidate")
        sentinel = b"external-collision"
        real_link = os.link
        def collide_second(src, dst):
            if Path(dst) == final[1]:
                Path(dst).write_bytes(sentinel)
                raise FileExistsError("injected second-output collision")
            return real_link(src, dst)
        try:
            with mock.patch("output_guard.os.link", side_effect=collide_second):
                publish_verified_outputs(staged, final, marker, b"marker", lambda p: p.read_bytes())
        except FileExistsError:
            pass
        else:
            raise AssertionError("second output collision must abort publication")
        assert not final[0].exists()
        assert final[1].read_bytes() == sentinel
        assert not marker.exists()

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        staged = root / "stage-race"
        final = root / "final-race"
        marker = root / "race-marker"
        staged.write_bytes(b"owned-stage")
        sentinel = b"external-replacement"
        real_link = os.link
        def link_then_replace(src, dst):
            real_link(src, dst)
            if Path(dst) == final:
                Path(dst).unlink()
                Path(dst).write_bytes(sentinel)
                raise OSError("injected post-link replacement")
        try:
            with mock.patch("output_guard.os.link", side_effect=link_then_replace):
                publish_verified_outputs([staged], [final], marker, b"marker", lambda p: p.read_bytes())
        except OSError:
            pass
        else:
            raise AssertionError("post-link replacement must abort publication")
        assert final.read_bytes() == sentinel
        assert not marker.exists()

    print("PASS ownership-safe temp creation, collision preservation, replacement refusal, and cleanup")


if __name__ == "__main__":
    main()
