#!/usr/bin/env python3
"""Reject the removed direct Antigravity quota API from a bundled app archive."""

import argparse
import json
from pathlib import Path
import struct


MARKERS = (
    "cloudcode-pa.googleapis.com",
    "retrieveUserQuotaSummary",
    "fetchAvailableModels",
)


def load_archive_files(archive):
    """Read every regular file in the ASAR, including assets outside server/dist."""
    def entries(header, prefix=""):
        for name, entry in header.get("files", {}).items():
            filename = f"{prefix}/{name}" if prefix else name
            if "files" in entry:
                yield from entries(entry, filename)
            elif "offset" in entry:
                yield filename, entry

    with Path(archive).open("rb") as stream:
        sizes = struct.unpack("<4I", stream.read(16))
        if sizes[0] != 4 or sizes[3] > 16 * 1024 * 1024:
            raise ValueError("Invalid asar header")
        header = json.loads(stream.read(sizes[3]))
        payload = 8 + sizes[1]
        files = {}
        for name, entry in entries(header):
            stream.seek(payload + int(entry["offset"]))
            data = stream.read(entry["size"])
            if len(data) != entry["size"]:
                raise ValueError(f"Truncated archive file: {name}")
            files[name] = data.decode("utf-8", errors="ignore")
        return files


def find_probe_markers(archive):
    archive = Path(archive)
    sources = load_archive_files(archive)
    unpacked = archive.with_name(archive.name + ".unpacked")
    if unpacked.is_dir():
        for path in unpacked.rglob("*"):
            if path.is_file():
                sources[str(path.relative_to(unpacked))] = path.read_bytes().decode(
                    "utf-8", errors="ignore"
                )
    return [
        (path, marker)
        for path, source in sources.items()
        for marker in MARKERS
        if marker in source
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()

    findings = find_probe_markers(args.archive)
    if findings:
        for path, marker in findings:
            print(f"Forbidden direct Antigravity quota probe marker {marker!r} in {path}")
        raise SystemExit(1)
    print("PASS: bundled app has no direct Google Antigravity quota probe markers")


if __name__ == "__main__":
    main()
