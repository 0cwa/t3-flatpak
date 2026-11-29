import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "t3code-install-provider"


class InstallProviderTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / "home"
        self.data = self.home / ".local" / "share"
        self.home.mkdir()
        # The helper prepends this prefix and /app/bin to PATH. Put the fake
        # in the prefix so a bundled /app/bin/npm can never run in this test.
        self.fake_bin = self.data / "npm-global" / "bin"
        self.fake_bin.mkdir(parents=True)
        self.marker = self.root / "npm-called"
        npm = self.fake_bin / "npm"
        npm.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$*\" > '{self.marker}'\n")
        npm.chmod(0o755)
        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "XDG_DATA_HOME": str(self.data),
            "XDG_CACHE_HOME": str(self.root / "cache"),
            "PATH": os.environ.get("PATH", ""),
        }

    def run_installer(self, provider="codex"):
        return subprocess.run(
            ["bash", str(INSTALLER), provider], env=self.env,
            text=True, capture_output=True,
        )

    def add_private_codex(self, target=None):
        launcher = self.home / ".local" / "bin" / "codex"
        launcher.parent.mkdir(parents=True)
        if target is None:
            launcher.write_text("legacy launcher\n")
            launcher.chmod(0o755)
        else:
            launcher.symlink_to(target)
        return launcher

    def test_legacy_private_launcher_refuses_before_npm(self):
        launcher = self.add_private_codex()
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(str(launcher), result.stderr)
        self.assertIn("managed mode", result.stderr)
        self.assertFalse(self.marker.exists())
        self.assertEqual(launcher.read_text(), "legacy launcher\n")

    def test_npm_only_install_runs(self):
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("install -g @openai/codex@latest", self.marker.read_text())

    def test_private_link_to_same_npm_install_runs(self):
        npm_codex = self.data / "npm-global" / "bin" / "codex"
        npm_codex.parent.mkdir(parents=True, exist_ok=True)
        npm_codex.write_text("npm codex\n")
        npm_codex.chmod(0o755)
        self.add_private_codex(npm_codex)
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.marker.exists())

    def test_separate_links_to_legacy_release_refuse(self):
        legacy = self.data / "providers" / "codex" / "old" / "bin" / "codex"
        legacy.parent.mkdir(parents=True)
        legacy.write_text("legacy codex\n")
        legacy.chmod(0o755)
        private = self.add_private_codex(legacy)
        npm_codex = self.data / "npm-global" / "bin" / "codex"
        npm_codex.parent.mkdir(parents=True, exist_ok=True)
        npm_codex.symlink_to(legacy)
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.marker.exists())
        self.assertEqual(private.readlink(), legacy)
        self.assertEqual(npm_codex.readlink(), legacy)

    def test_other_provider_is_unchanged(self):
        self.add_private_codex()
        result = self.run_installer("claude")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("@anthropic-ai/claude-code@latest", self.marker.read_text())


if __name__ == "__main__":
    unittest.main()
