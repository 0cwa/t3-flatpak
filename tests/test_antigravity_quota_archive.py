"""The quota probe guard scans the complete shipped ASAR payload."""

import importlib.util
import json
from pathlib import Path
import struct
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "quota_check", ROOT / "tests/check-antigravity-no-quota-probe.py"
)
CHECK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CHECK)


def write_archive(path, files):
    header = {"files": {}}
    payload = bytearray()
    for name, data in files.items():
        data = data.encode() if isinstance(data, str) else data
        node = header["files"]
        parts = name.split("/")
        for part in parts[:-1]:
            node = node.setdefault(part, {"files": {}})["files"]
        node[parts[-1]] = {"offset": str(len(payload)), "size": len(data)}
        payload.extend(data)
    encoded = json.dumps(header).encode()
    padding = b"\0" * (-(4 + len(encoded)) % 4)
    size = 4 + len(encoded) + len(padding)
    path.write_bytes(struct.pack("<4I", 4, size + 4, size, len(encoded)) + encoded + padding + payload)


class QuotaArchiveCheckTests(unittest.TestCase):
    def test_finds_probe_outside_server_dist(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "app.asar"
            write_archive(archive, {
                "apps/server/dist/app.mjs": "export const app = true;",
                "resources/provider.js": "retrieveUserQuotaSummary()",
            })
            self.assertEqual(
                CHECK.find_probe_markers(archive),
                [("resources/provider.js", "retrieveUserQuotaSummary")],
            )

    def test_allows_passive_validation_error_domain(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "app.asar"
            write_archive(archive, {
                "apps/server/dist/server.mjs": (
                    'domain: "cloudcode-pa.googleapis.com", '
                    'reason: "VALIDATION_REQUIRED"'
                ),
            })
            self.assertEqual(CHECK.find_probe_markers(archive), [])

    def test_finds_each_retired_quota_operation(self):
        for operation in CHECK.MARKERS:
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as directory:
                archive = Path(directory) / "app.asar"
                write_archive(archive, {"apps/server/dist/app.mjs": operation})
                self.assertEqual(
                    CHECK.find_probe_markers(archive),
                    [("apps/server/dist/app.mjs", operation)],
                )

    def test_accepts_probe_free_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "app.asar"
            write_archive(archive, {
                "apps/server/dist/app.mjs": "export const app = true;",
                "resources/provider.js": b"\x00binary asset\xff",
            })
            self.assertEqual(CHECK.find_probe_markers(archive), [])

    def test_finds_probe_in_shipped_asar_unpacked_code(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "app.asar"
            write_archive(archive, {
                "apps/server/dist/app.mjs": "export const app = true;",
            })
            unpacked = Path(str(archive) + ".unpacked") / "node_modules/provider"
            unpacked.mkdir(parents=True)
            (unpacked / "quota.js").write_text(
                "retrieveUserQuotaSummary()", encoding="utf-8"
            )
            self.assertEqual(
                CHECK.find_probe_markers(archive),
                [("node_modules/provider/quota.js", "retrieveUserQuotaSummary")],
            )


if __name__ == "__main__":
    unittest.main()
