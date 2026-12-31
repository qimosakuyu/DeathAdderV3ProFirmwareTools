"""Pure-stdlib regression for non-destructive updater output creation."""
from pathlib import Path
import tempfile

import build_dav3pro_exe_offline as builder


def main() -> None:
    with tempfile.TemporaryDirectory() as td:
        output = Path(td) / "existing.exe"
        sentinel = b"preserve-existing-output"
        output.write_bytes(sentinel)
        try:
            builder.build_sfx(Path(td) / "missing-official.exe", output, None, "1.99.00")
        except FileExistsError:
            pass
        else:
            raise AssertionError("builder must refuse an existing output")
        assert output.read_bytes() == sentinel
    print("PASS DA V3 Pro output no-overwrite guard")


if __name__ == "__main__":
    main()
