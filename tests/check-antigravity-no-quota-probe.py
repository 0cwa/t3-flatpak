#!/usr/bin/env python3
"""Reject the removed direct Antigravity quota API from a bundled app archive."""

import argparse
import importlib.util
from pathlib import Path


MARKERS = (
    "cloudcode-pa.googleapis.com",
    "retrieveUserQuotaSummary",
    "fetchAvailableModels",
)


def load_archive_modules(archive):
    patcher_path = Path(__file__).resolve().parents[1] / "scripts/patch-preview-browser.py"
    spec = importlib.util.spec_from_file_location("preview_patch", patcher_path)
    patcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(patcher)
    return patcher.read_archive_modules(archive)


def find_probe_markers(archive):
    return [
        (path, marker)
        for path, source in load_archive_modules(archive).items()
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
