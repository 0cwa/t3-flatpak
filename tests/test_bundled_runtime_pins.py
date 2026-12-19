"""Exercise bundled runtime pin discovery, version comparison, and manifest rewriting offline."""

import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/update-bundled-runtime-pins.js"

PIXI_URL = "https://github.com/prefix-dev/pixi/releases"
PIXI_ARCHIVE = "pixi-x86_64-unknown-linux-musl.tar.gz"
NODE_INDEX_URL = "https://nodejs.org/dist/index.json"
GIT_SUMS_URL = "https://cdn.kernel.org/pub/software/scm/git/sha256sums.asc"
OPENSSH_NOTES_URL = "https://www.openssh.org/releasenotes.html"


def sha256_hex(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


def sha256_b64(hex_digest: str) -> str:
    return base64.b64encode(bytes.fromhex(hex_digest)).decode("ascii")


class BundledRuntimePinsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.manifest = self.root / "com.t3tools.t3code.yml"
        self.setup = self.root / "t3code-tools-setup"
        self.setup.write_text(f"version=v0.85.0\nsha256={sha256_hex('pixi')}\n")
        self.output = self.root / "output"
        self.calls = self.root / "calls.jsonl"

    def build_manifest(
        self,
        node_ver="v24.22.3",
        node_sha=None,
        git_ver="2.56.1",
        git_sha=None,
        openssh_ver="10.6p2",
        openssh_sha=None,
        appimage_url="https://github.com/pingdotgg/t3code/releases/download/v0.1.11/T3-Code-x86_64.AppImage",
        extra_node="",
    ) -> str:
        node_sha = node_sha or sha256_hex(f"node-{node_ver}")
        git_sha = git_sha or sha256_hex(f"git-{git_ver}")
        openssh_sha = openssh_sha or sha256_hex(f"openssh-{openssh_ver}")
        return (
            "id: com.t3tools.t3code\n"
            "modules:\n"
            "  - name: nodejs\n"
            "    sources:\n"
            "      - type: archive\n"
            f"        url: https://nodejs.org/dist/{node_ver}/node-{node_ver}-linux-x64.tar.xz\n"
            f"        sha256: {node_sha}\n"
            "        only-arches: [x86_64]\n"
            f"{extra_node}"
            "  - name: git\n"
            "    sources:\n"
            "      - type: archive\n"
            f"        url: https://cdn.kernel.org/pub/software/scm/git/git-{git_ver}.tar.xz\n"
            f"        sha256: {git_sha}\n"
            "  - name: make\n"
            "    sources:\n"
            "      - type: archive\n"
            "        url: https://ftp.gnu.org/gnu/make/make-4.4.1.tar.gz\n"
            f"        sha256: {sha256_hex('make-4.4.1')}\n"
            "  - name: openssh\n"
            "    sources:\n"
            "      - type: archive\n"
            f"        url: https://cdn.openbsd.org/pub/OpenBSD/OpenSSH/portable/openssh-{openssh_ver}.tar.gz\n"
            f"        sha256: {openssh_sha}\n"
            "  - name: t3code\n"
            "    sources:\n"
            "      - type: file\n"
            f"        url: {appimage_url}\n"
            "        dest-filename: T3-Code.AppImage\n"
            f"        sha256: {sha256_hex('appimage')}\n"
            "        only-arches: [x86_64]\n"
        )

    def default_routes(self) -> dict[str, dict]:
        node_24_10 = sha256_hex("node-v24.10.0")
        node_24_22_10 = sha256_hex("node-v24.22.10")
        node_26_1 = sha256_hex("node-v26.1.0")
        return {
            f"{PIXI_URL}/latest": {"url": f"{PIXI_URL}/tag/v0.85.0"},
            f"{PIXI_URL}/download/v0.85.0/{PIXI_ARCHIVE}.sha256": {
                "body": f"{sha256_hex('pixi')}  {PIXI_ARCHIVE}\n",
            },
            NODE_INDEX_URL: {
                "status": 200,
                "body": json.dumps([
                    {"version": "v26.1.0", "lts": "Lithium", "files": ["linux-x64"]},
                    {"version": "v25.4.0", "lts": False, "files": ["linux-x64"]},
                    {"version": "v24.23.0", "lts": "Krypton", "files": ["darwin-arm64"]},
                    {"version": "v24.22.10", "lts": "Krypton", "files": ["linux-x64"]},
                    {"version": "v24.22.9-rc1", "lts": "Krypton", "files": ["linux-x64"]},
                    {"version": "v24.22.3", "lts": "Krypton", "files": ["linux-x64"]},
                    {"version": "v24.10.0", "lts": "Krypton", "files": ["linux-x64"]},
                    {"version": "v24.9.0", "lts": "Krypton", "files": ["linux-x64"]},
                    {"version": "v24.24.0", "lts": False, "files": ["linux-x64"]},
                ]),
            },
            "https://nodejs.org/dist/v24.22.10/SHASUMS256.txt": {
                "status": 200,
                "body": (
                    f"{sha256_hex('other')}  node-v24.22.10-linux-arm64.tar.xz\n"
                    f"{node_24_22_10}  node-v24.22.10-linux-x64.tar.xz\n"
                ),
            },
            "https://nodejs.org/dist/v24.10.0/SHASUMS256.txt": {
                "status": 200,
                "body": f"{node_24_10}  node-v24.10.0-linux-x64.tar.xz\n",
            },
            "https://nodejs.org/dist/v26.1.0/SHASUMS256.txt": {
                "status": 200,
                "body": f"{node_26_1}  node-v26.1.0-linux-x64.tar.xz\n",
            },
            GIT_SUMS_URL: {
                "status": 200,
                "body": (
                    "-----BEGIN PGP SIGNED MESSAGE-----\n"
                    "Hash: SHA256\n\n"
                    f"{sha256_hex('git-3.0.0')}  git-3.0.0.tar.xz\n"
                    f"{sha256_hex('git-2.57.0-rc1')}  git-2.57.0-rc1.tar.xz\n"
                    f"{sha256_hex('git-2.99.0-gz')}  git-2.99.0.tar.gz\n"
                    f"{sha256_hex('git-2.56.10')}  git-2.56.10.tar.xz\n"
                    f"{sha256_hex('git-2.56.2')}  git-2.56.2.tar.xz\n"
                    f"{sha256_hex('git-2.9.5')}  git-2.9.5.tar.xz\n"
                    "-----BEGIN PGP SIGNATURE-----\n"
                ),
            },
            OPENSSH_NOTES_URL: {
                "status": 200,
                "body": (
                    "<html><body>\n"
                    f"SHA256 (<a href='https://cdn.openbsd.org/pub/OpenBSD/OpenSSH/portable/openssh-11.0p1.tar.gz'>openssh-11.0p1.tar.gz</a>) = {sha256_b64(sha256_hex('openssh-11.0p1'))}\n"
                    f"SHA256 (<a href='https://cdn.openbsd.org/pub/OpenBSD/OpenSSH/portable/openssh-10.10p1.tar.gz'>openssh-10.10p1.tar.gz</a>) = {sha256_b64(sha256_hex('openssh-10.10p1'))}\n"
                    f"SHA256 (<a href='https://cdn.openbsd.org/pub/OpenBSD/OpenSSH/portable/openssh-10.6p10.tar.gz'>openssh-10.6p10.tar.gz</a>) = {sha256_b64(sha256_hex('openssh-10.6p10'))}\n"
                    f"SHA256 (<a href='https://cdn.openbsd.org/pub/OpenBSD/OpenSSH/portable/openssh-10.6p2.tar.gz'>openssh-10.6p2.tar.gz</a>) = {sha256_b64(sha256_hex('openssh-10.6p2'))}\n"
                    "</body></html>\n"
                ),
            },
        }

    def run_updater(self, routes: dict[str, dict], allow_major: str | None = None):
        fixture = self.root / "routes.json"
        fixture.write_text(json.dumps(routes))
        preload = self.root / "fetch.cjs"
        preload.write_text(r"""
const fs = require("node:fs");
const routes = JSON.parse(fs.readFileSync(process.env.T3_TEST_ROUTES, "utf8"));
global.fetch = async (url) => {
  fs.appendFileSync(process.env.T3_TEST_CALLS, JSON.stringify(url) + "\n");
  const entry = routes[url];
  if (!entry) {
    throw new Error("Unexpected request: " + url);
  }
  const response = new Response(entry.body || "", {
    status: entry.status || 200,
    statusText: entry.statusText || "OK",
  });
  if (entry.url) Object.defineProperty(response, "url", { value: entry.url });
  return response;
};
""")
        env = {
            **os.environ,
            "GITHUB_OUTPUT": str(self.output),
            "T3_TEST_ROUTES": str(fixture),
            "T3_TEST_CALLS": str(self.calls),
        }
        if allow_major is None:
            env.pop("ALLOW_MAJOR", None)
        else:
            env["ALLOW_MAJOR"] = allow_major
        result = subprocess.run(
            ["node", "--require", str(preload), str(SCRIPT)],
            cwd=self.root,
            env=env,
            text=True,
            capture_output=True,
        )
        calls = (
            [json.loads(line) for line in self.calls.read_text().splitlines()]
            if self.calls.exists()
            else []
        )
        outputs = {}
        if self.output.exists():
            for line in self.output.read_text().splitlines():
                key, value = line.split("=", 1)
                outputs[key] = value
        return result, calls, outputs

    def test_updates_within_current_major_and_compares_versions_numerically(self):
        self.manifest.write_text(self.build_manifest())
        result, calls, outputs = self.run_updater(self.default_routes())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            outputs,
            {
                "changed": "true",
                "node": "v24.22.10",
                "git": "2.56.10",
                "openssh": "10.10p1",
                "pixi": "v0.85.0",
            },
        )
        expected = self.build_manifest(
            node_ver="v24.22.10",
            git_ver="2.56.10",
            openssh_ver="10.10p1",
        )
        self.assertEqual(self.manifest.read_text(), expected)
        self.assertIn("https://nodejs.org/dist/v24.22.10/SHASUMS256.txt", calls)

    def test_compare_versions_prefers_10_6p10_over_10_6p2_and_v24_10_over_v24_9(self):
        routes = self.default_routes()
        routes[NODE_INDEX_URL]["body"] = json.dumps([
            {"version": "v24.9.0", "lts": "Krypton", "files": ["linux-x64"]},
            {"version": "v24.10.0", "lts": "Krypton", "files": ["linux-x64"]},
            {"version": "v24.2.0", "lts": "Krypton", "files": ["linux-x64"]},
        ])
        routes[OPENSSH_NOTES_URL]["body"] = (
            f"SHA256 (<a href='https://cdn.openbsd.org/pub/OpenBSD/OpenSSH/portable/openssh-10.6p2.tar.gz'>openssh-10.6p2.tar.gz</a>) = {sha256_b64(sha256_hex('openssh-10.6p2'))}\n"
            f"SHA256 (<a href='https://cdn.openbsd.org/pub/OpenBSD/OpenSSH/portable/openssh-10.6p10.tar.gz'>openssh-10.6p10.tar.gz</a>) = {sha256_b64(sha256_hex('openssh-10.6p10'))}\n"
            f"SHA256 (<a href='https://cdn.openbsd.org/pub/OpenBSD/OpenSSH/portable/openssh-10.6p9.tar.gz'>openssh-10.6p9.tar.gz</a>) = {sha256_b64(sha256_hex('openssh-10.6p9'))}\n"
        )
        self.manifest.write_text(self.build_manifest(node_ver="v24.2.0"))
        result, _, outputs = self.run_updater(routes)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(outputs["node"], "v24.10.0")
        self.assertEqual(outputs["openssh"], "10.6p10")

    def test_allow_major_enables_cross_major_updates(self):
        for flag in ("true", "1", "yes"):
            with self.subTest(flag=flag):
                self.output.unlink(missing_ok=True)
                self.calls.unlink(missing_ok=True)
                self.manifest.write_text(self.build_manifest())
                result, _, outputs = self.run_updater(self.default_routes(), allow_major=flag)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    outputs,
                    {
                        "changed": "true",
                        "node": "v26.1.0",
                        "git": "3.0.0",
                        "openssh": "11.0p1",
                        "pixi": "v0.85.0",
                    },
                )
                self.assertEqual(
                    self.manifest.read_text(),
                    self.build_manifest(
                        node_ver="v26.1.0",
                        git_ver="3.0.0",
                        openssh_ver="11.0p1",
                    ),
                )

    def test_non_lts_current_node_allows_non_lts_updates_while_lts_current_requires_lts(self):
        routes = self.default_routes()
        routes[NODE_INDEX_URL]["body"] = json.dumps([
            {"version": "v24.24.0", "lts": False, "files": ["linux-x64"]},
            {"version": "v24.22.3", "lts": False, "files": ["linux-x64"]},
        ])
        routes["https://nodejs.org/dist/v24.24.0/SHASUMS256.txt"] = {
            "status": 200,
            "body": f"{sha256_hex('node-v24.24.0')}  node-v24.24.0-linux-x64.tar.xz\n",
        }
        self.manifest.write_text(self.build_manifest())
        result, _, outputs = self.run_updater(routes)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(outputs["node"], "v24.24.0")

    def test_unchanged_pins_report_changed_false_and_preserve_manifest(self):
        current = self.build_manifest(
            node_ver="v24.22.10",
            git_ver="2.56.10",
            openssh_ver="10.10p1",
        )
        self.manifest.write_text(current)
        result, _, outputs = self.run_updater(self.default_routes())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            outputs,
            {
                "changed": "false",
                "node": "v24.22.10",
                "git": "2.56.10",
                "openssh": "10.10p1",
                "pixi": "v0.85.0",
            },
        )
        self.assertEqual(self.manifest.read_text(), current)

    def test_pixi_only_update_changes_setup_and_rejects_replaced_assets(self):
        manifest = self.build_manifest(node_ver="v24.22.10", git_ver="2.56.10", openssh_ver="10.10p1")
        self.manifest.write_text(manifest)
        routes = self.default_routes()
        routes[f"{PIXI_URL}/latest"]["url"] = f"{PIXI_URL}/tag/v0.86.0"
        sums = f"{PIXI_URL}/download/v0.86.0/{PIXI_ARCHIVE}.sha256"
        routes[sums] = {"body": f"{sha256_hex('new')}  {PIXI_ARCHIVE}\n"}
        result, _, outputs = self.run_updater(routes)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(outputs["changed"], "true")
        self.assertEqual(self.manifest.read_text(), manifest)
        self.assertEqual(self.setup.read_text(), f"version=v0.86.0\nsha256={sha256_hex('new')}\n")

        routes[sums]["body"] = f"{sha256_hex('replaced')}  {PIXI_ARCHIVE}\n"
        result, _, _ = self.run_updater(routes)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Pixi digest changed", result.stderr)

    def test_rejects_missing_shasum_entry_and_invalid_openssh_digest(self):
        self.manifest.write_text(self.build_manifest())

        routes = self.default_routes()
        routes["https://nodejs.org/dist/v24.22.10/SHASUMS256.txt"]["body"] = ""
        result, _, _ = self.run_updater(routes)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SHASUMS256.txt", result.stderr)

        routes = self.default_routes()
        bad_b64 = base64.b64encode(b"too-short").decode("ascii")
        routes[OPENSSH_NOTES_URL]["body"] = (
            f"SHA256 (<a href='https://cdn.openbsd.org/pub/OpenBSD/OpenSSH/portable/openssh-10.10p1.tar.gz'>openssh-10.10p1.tar.gz</a>) = {bad_b64}\n"
        )
        result, _, _ = self.run_updater(routes)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("64 lowercase hex characters", result.stderr)

    def test_rejects_duplicate_source_blocks_moving_appimage_and_http_errors(self):
        duplicate_node = (
            "      - type: archive\n"
            "        url: https://nodejs.org/dist/v24.22.3/node-v24.22.3-linux-x64.tar.xz\n"
            f"        sha256: {sha256_hex('node-v24.22.3')}\n"
        )
        dup_manifest = self.build_manifest(extra_node=duplicate_node)
        self.manifest.write_text(dup_manifest)
        result, _, _ = self.run_updater(self.default_routes())
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Expected exactly one Node.js source block", result.stderr)
        self.assertEqual(self.manifest.read_text(), dup_manifest)

        moving_manifest = self.build_manifest(
            appimage_url="https://github.com/pingdotgg/t3code/releases/latest/download/T3-Code-x86_64.AppImage"
        )
        self.manifest.write_text(moving_manifest)
        result, _, _ = self.run_updater(self.default_routes())
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("moving T3 Code AppImage", result.stderr)
        self.assertEqual(self.manifest.read_text(), moving_manifest)

        routes = self.default_routes()
        routes[GIT_SUMS_URL] = {"status": 503, "statusText": "Service Unavailable", "body": ""}
        normal_manifest = self.build_manifest()
        self.manifest.write_text(normal_manifest)
        result, _, _ = self.run_updater(routes)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("503 Service Unavailable", result.stderr)
        self.assertEqual(self.manifest.read_text(), normal_manifest)

    def test_rejects_downgrades_from_stale_upstream_feeds(self):
        cases = (
            ("Node.js", self.build_manifest(node_ver="v24.99.0")),
            ("Git", self.build_manifest(git_ver="2.99.0")),
            ("OpenSSH", self.build_manifest(openssh_ver="10.99p1")),
        )
        for label, manifest_text in cases:
            with self.subTest(runtime=label):
                self.output.unlink(missing_ok=True)
                self.calls.unlink(missing_ok=True)
                self.manifest.write_text(manifest_text)
                result, _, _ = self.run_updater(self.default_routes())
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"{label} update would downgrade version", result.stderr)
                self.assertEqual(self.manifest.read_text(), manifest_text)


if __name__ == "__main__":
    unittest.main()
