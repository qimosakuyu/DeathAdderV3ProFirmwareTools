"""Pure-stdlib regression for non-destructive updater output creation."""
from pathlib import Path
import tempfile

from output_guard import ensure_new_output


def main() -> None:
    with tempfile.TemporaryDirectory() as td:
        output = Path(td) / "existing.exe"
        sentinel = b"preserve-existing-output"
        output.write_bytes(sentinel)
        try:
            ensure_new_output(output)
        except FileExistsError:
            pass
        else:
            raise AssertionError("output guard must refuse an existing path")
        assert output.read_bytes() == sentinel
        ensure_new_output(Path(td) / "new.exe")

    source = Path(__file__).with_name("build_dav3pro_exe_offline.py").read_text(encoding="utf-8")
    guard_at = source.index("ensure_new_output(output_exe)")
    read_at = source.index("official_exe.read_bytes()", source.index("def build_sfx"))
    assert guard_at < read_at, "builder must guard output before reading/building input"
    print("PASS DA V3 Pro output guard and preflight ordering")


if __name__ == "__main__":
    main()
