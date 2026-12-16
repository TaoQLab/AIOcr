"""Read-only check of all embedded installer files against the release directory."""
import argparse
from hashlib import sha256
import io
from pathlib import Path
from zipfile import ZipFile

from build import HERE, OUTPUT


def verify(executable, payload):
    data = executable.read_bytes()
    if not data.startswith(b"MZ") or b"AIOcrPayload" not in data:
        raise ValueError("Not an AI截图OCR setup executable")
    # csc appends PE resource data after the ZIP, whose comment is empty.
    end = data.rindex(b"PK\x05\x06") + 22
    inventory = ".aiocr-installed"
    with ZipFile(io.BytesIO(data[:end])) as pack:
        names = pack.namelist()
        if len(set(n.casefold() for n in names)) != len(names):
            raise ValueError("Duplicate path in package")
        lines = pack.read(inventory).decode("utf-8").splitlines()
        records = {line[65:]: line[:64] for line in lines[1:] if line[64:65] == "\t"}
        expected = {p.relative_to(payload).as_posix() for p in payload.rglob("*") if p.is_file()}
        if (lines[0] != "AIOcr-v1" or len(records) != len(lines) - 1
                or set(names) != set(records) | {inventory}
                or set(records) != expected | {"Uninstall.exe"}):
            raise ValueError("Inventory, archive and staged payload differ")
        for name, digest in records.items():
            content = pack.read(name)
            if sha256(content).hexdigest() != digest:
                raise ValueError("Integrity check failed: " + name)
            if name == "Uninstall.exe":
                if not content.startswith(b"MZ"):
                    raise ValueError("Bad uninstaller executable")
            elif content != (payload / name).read_bytes():
                raise ValueError("Release mismatch: " + name)
    print("Verified", len(records), "files, SHA-256", sha256(data).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--payload", type=Path, default=HERE.parent / "payload")
    options = parser.parse_args()
    verify(options.output, options.payload)
