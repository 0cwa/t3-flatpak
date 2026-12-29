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
        self.local_bin = self.home / ".local" / "bin"
        self.local_bin.mkdir(parents=True)
        self.persisted_local_bin = (
            self.home / ".var" / "app" / "com.t3tools.t3code" / ".local" / "bin"
        )
        self.persisted_local_bin.parent.mkdir(parents=True)
        self.persisted_local_bin.symlink_to(self.local_bin)
        # The helper prepends this prefix and /app/bin to PATH. Put the fake
        # in the prefix so a bundled /app/bin/npm can never run in this test.
        self.fake_bin = self.data / "npm-global" / "bin"
        self.fake_bin.mkdir(parents=True)
        self.marker = self.root / "npm-called"
        self.prefix_marker = self.root / "npm-prefix"
        npm = self.fake_bin / "npm"
        npm.write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' \"$*\" > '{self.marker}'\n"
            f"printf '%s\\n' \"$NPM_CONFIG_PREFIX\" > '{self.prefix_marker}'\n"
        )
        npm.chmod(0o755)
        self.env = {
            **os.environ,
            "FLATPAK_ID": "com.t3tools.t3code",
            "HOME": str(self.home),
            "XDG_DATA_HOME": str(self.data),
            "XDG_CACHE_HOME": str(self.root / "cache"),
            "PATH": os.environ.get("PATH", ""),
        }

    def run_installer(self, *args):
        if not args:
            args = ("codex",)
        return subprocess.run(
            ["bash", str(INSTALLER), *args], env=self.env,
            text=True, capture_output=True,
        )

    def add_private_binary(self, binary="codex", target=None):
        launcher = self.home / ".local" / "bin" / binary
        launcher.parent.mkdir(parents=True, exist_ok=True)
        if target is None:
            launcher.write_text("legacy launcher\n")
            launcher.chmod(0o755)
        else:
            launcher.symlink_to(target)
        return launcher

    def test_legacy_private_launcher_refuses_before_npm(self):
        launcher = self.add_private_binary("codex")
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(str(launcher), result.stderr)
        self.assertIn("one-click updates in T3 Code", result.stderr)
        self.assertIn(f"remove {launcher}", result.stderr)
        self.assertNotIn("managed mode", result.stderr)
        self.assertFalse(self.marker.exists())
        self.assertEqual(launcher.read_text(), "legacy launcher\n")

    def test_npm_only_install_runs(self):
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("install -g @openai/codex@latest", self.marker.read_text())

    def test_private_link_to_same_npm_install_runs(self):
        for provider in ("codex", "claude", "opencode", "pi"):
            with self.subTest(provider=provider):
                if self.marker.exists():
                    self.marker.unlink()
                npm_bin = self.data / "npm-global" / "bin" / provider
                npm_bin.parent.mkdir(parents=True, exist_ok=True)
                npm_bin.write_text(f"npm {provider}\n")
                npm_bin.chmod(0o755)
                self.add_private_binary(provider, npm_bin)
                result = self.run_installer(provider)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(self.marker.exists())

    def test_separate_links_to_legacy_release_refuse(self):
        legacy = self.data / "providers" / "codex" / "old" / "bin" / "codex"
        legacy.parent.mkdir(parents=True)
        legacy.write_text("legacy codex\n")
        legacy.chmod(0o755)
        private = self.add_private_binary("codex", legacy)
        npm_codex = self.data / "npm-global" / "bin" / "codex"
        npm_codex.parent.mkdir(parents=True, exist_ok=True)
        npm_codex.symlink_to(legacy)
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.marker.exists())
        self.assertEqual(private.readlink(), legacy)
        self.assertEqual(npm_codex.readlink(), legacy)

    def test_other_provider_is_unchanged(self):
        self.add_private_binary("codex")
        result = self.run_installer("claude")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("@anthropic-ai/claude-code@latest", self.marker.read_text())

    def test_shadowing_guard_applies_to_all_providers(self):
        for provider in ("codex", "claude", "opencode", "pi"):
            with self.subTest(provider=provider):
                if self.marker.exists():
                    self.marker.unlink()
                launcher = self.add_private_binary(provider)
                result = self.run_installer(provider)
                self.assertEqual(result.returncode, 1)
                self.assertIn(str(launcher), result.stderr)
                self.assertIn("one-click updates in T3 Code", result.stderr)
                self.assertNotIn("managed mode", result.stderr)
                self.assertFalse(self.marker.exists())

    def test_foreign_npm_bin_symlink_refuses_before_npm(self):
        npm_codex = self.data / "npm-global" / "bin" / "codex"
        npm_codex.symlink_to(self.home / ".local" / "bin" / "codex")
        result = self.run_installer("codex")
        self.assertEqual(result.returncode, 1)
        self.assertIn(str(npm_codex), result.stderr)
        self.assertIn(f"Remove {npm_codex}", result.stderr)
        self.assertFalse(self.marker.exists())
        self.assertEqual(npm_codex.readlink(), self.home / ".local" / "bin" / "codex")

    def test_npm_bin_symlink_through_external_node_modules_link_refuses(self):
        external = self.data / "providers" / "codex" / "old"
        (external / "bin").mkdir(parents=True)
        (external / "bin" / "codex").write_text("legacy codex\n")
        pkg_link = self.data / "npm-global" / "lib" / "node_modules" / "@openai" / "codex"
        pkg_link.parent.mkdir(parents=True)
        pkg_link.symlink_to(external)
        npm_codex = self.data / "npm-global" / "bin" / "codex"
        npm_codex.symlink_to("../lib/node_modules/@openai/codex/bin/codex")
        result = self.run_installer("codex")
        self.assertEqual(result.returncode, 1)
        self.assertIn(str(npm_codex), result.stderr)
        self.assertFalse(self.marker.exists())

    def test_valid_npm_bin_symlink_into_node_modules_runs(self):
        target = (
            self.data / "npm-global" / "lib" / "node_modules"
            / "@openai" / "codex" / "bin" / "codex.js"
        )
        target.parent.mkdir(parents=True)
        target.write_text("#!/usr/bin/env node\n")
        target.chmod(0o755)
        npm_codex = self.data / "npm-global" / "bin" / "codex"
        npm_codex.symlink_to("../lib/node_modules/@openai/codex/bin/codex.js")
        result = self.run_installer("codex")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("install -g @openai/codex@latest", self.marker.read_text())

    def test_pi_uses_ignore_scripts_and_opencode_installs(self):
        pi_result = self.run_installer("pi")
        self.assertEqual(pi_result.returncode, 0, pi_result.stderr)
        self.assertEqual(
            self.marker.read_text().strip(),
            "install -g --ignore-scripts @earendil-works/pi-coding-agent@latest",
        )
        self.assertEqual(
            self.prefix_marker.read_text().strip(),
            str(self.data / "npm-global"),
        )

        opencode_result = self.run_installer("opencode")
        self.assertEqual(opencode_result.returncode, 0, opencode_result.stderr)
        self.assertEqual(
            self.marker.read_text().strip(),
            "install -g opencode-ai@latest",
        )

    def test_invalid_provider_exits_2_with_usage(self):
        result = self.run_installer("invalid")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(
            result.stderr.strip(),
            "usage: t3code-install-provider {codex|claude|opencode|pi}",
        )
        self.assertFalse(self.marker.exists())

    def test_zero_and_two_arguments_exit_2_with_usage(self):
        expected = "usage: t3code-install-provider {codex|claude|opencode|pi}"
        for argv in ((), ("codex", "claude")):
            with self.subTest(argv=argv):
                result = subprocess.run(
                    ["bash", str(INSTALLER), *argv],
                    env=self.env,
                    text=True,
                    capture_output=True,
                )
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stderr.strip(), expected)
                self.assertFalse(self.marker.exists())

    def test_symlinked_home_alias_matches_canonical_target(self):
        # Simulate /home -> /var/home where XDG_DATA_HOME uses the alias path
        # while the ~/.local/bin symlink points to the canonical path.
        var_home = self.root / "var" / "home"
        var_home.mkdir(parents=True)
        canonical_home = var_home / "alice"
        canonical_home.mkdir()
        alias_home = self.root / "alias-home"
        alias_home.symlink_to(canonical_home)

        local_bin = canonical_home / ".local" / "bin"
        local_bin.mkdir(parents=True)
        persisted = canonical_home / ".var" / "app" / "com.t3tools.t3code" / ".local" / "bin"
        persisted.parent.mkdir(parents=True)
        persisted.symlink_to(local_bin)

        canonical_npm_dir = canonical_home / ".local" / "share" / "npm-global" / "bin"
        canonical_npm_dir.mkdir(parents=True)
        npm_stub = canonical_npm_dir / "npm"
        npm_stub.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$*\" > '{self.marker}'\n")
        npm_stub.chmod(0o755)
        canonical_codex = canonical_npm_dir / "codex"
        canonical_codex.write_text("#!/bin/sh\n")
        canonical_codex.chmod(0o755)

        (local_bin / "codex").symlink_to(canonical_codex)

        env = {
            **self.env,
            "HOME": str(alias_home),
            "XDG_DATA_HOME": str(alias_home / ".local" / "share"),
        }
        result = subprocess.run(
            ["bash", str(INSTALLER), "codex"],
            env=env,
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("install -g @openai/codex@latest", self.marker.read_text())

    def test_relative_private_symlink_to_npm_bin_runs(self):
        npm_bin = self.data / "npm-global" / "bin" / "codex"
        npm_bin.write_text("#!/bin/sh\n")
        npm_bin.chmod(0o755)
        self.add_private_binary("codex", Path("../share/npm-global/bin/codex"))
        result = self.run_installer("codex")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("install -g @openai/codex@latest", self.marker.read_text())

    def test_non_persisted_home_local_bin_is_not_treated_as_shadowing(self):
        # Under --filesystem=home, ~/.local/bin is the host directory rather than
        # ~/.var/app/$FLATPAK_ID/.local/bin, so host binaries must not block install.
        self.persisted_local_bin.unlink()
        self.persisted_local_bin.mkdir()
        self.add_private_binary("codex")
        result = self.run_installer("codex")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("install -g @openai/codex@latest", self.marker.read_text())


if __name__ == "__main__":
    unittest.main()
