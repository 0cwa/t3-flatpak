"""Offline unit tests for the startt3code Flatpak launcher script."""

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "startt3code"
FLATPAK_ID = "com.t3tools.t3code"


class StartT3CodeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "home"
        self.data = self.root / "data"
        self.config = self.root / "config"
        self.cache = self.root / "cache"
        self.runtime = self.root / "runtime"
        for directory in (self.home, self.data, self.config, self.cache, self.runtime):
            directory.mkdir(parents=True)
        self.capture_file = self.root / "capture.json"

    def run_launcher(self, *args, env_overrides=None, unset_vars=()):
        env = {
            "HOME": str(self.home),
            "XDG_DATA_HOME": str(self.data),
            "XDG_CONFIG_HOME": str(self.config),
            "XDG_CACHE_HOME": str(self.cache),
            "XDG_RUNTIME_DIR": str(self.runtime),
            "FLATPAK_ID": FLATPAK_ID,
            "PATH": "/usr/bin:/bin",
            "T3_LAUNCHER": str(LAUNCHER),
            "T3_CAPTURE": str(self.capture_file),
            "T3_PYTHON": sys.executable,
        }
        if env_overrides:
            env.update(env_overrides)
        for key in unset_vars:
            env.pop(key, None)

        wrapper = (
            'zypak-wrapper() {\n'
            '  "$T3_PYTHON" -c '
            "'import json, os, sys; "
            'open(os.environ["T3_CAPTURE"], "w").write('
            'json.dumps({"env": dict(os.environ), "argv": sys.argv[1:]}))'
            '\' "$@"\n'
            '}\n'
            'source "$T3_LAUNCHER" "$@"\n'
        )
        self.capture_file.unlink(missing_ok=True)
        result = subprocess.run(
            ["bash", "-c", wrapper, "startt3code-test", *args],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        captured = json.loads(self.capture_file.read_text())
        return captured["env"], captured["argv"], result

    def _enable_persisted_local_bin(self):
        local_bin = self.home / ".local" / "bin"
        local_bin.mkdir(parents=True, exist_ok=True)
        app_local_bin = self.home / ".var" / "app" / FLATPAK_ID / ".local" / "bin"
        app_local_bin.parent.mkdir(parents=True, exist_ok=True)
        app_local_bin.symlink_to(local_bin)
        return local_bin

    def test_local_bin_included_when_persisted_and_omitted_under_home_override(self):
        # Persisted (--persist=.local/bin): ~/.local/bin is samefile as app-private dir.
        local_bin = self._enable_persisted_local_bin()
        env, _, _ = self.run_launcher()
        path_entries = env["PATH"].split(":")
        npm_bin = str(self.data / "npm-global" / "bin")
        self.assertEqual(path_entries[0], str(local_bin))
        self.assertEqual(path_entries[1], npm_bin)
        self.assertEqual(path_entries[2], "/app/bin")
        self.assertLess(path_entries.index("/app/bin"), path_entries.index("/usr/bin"))

        # Non-persisted (--filesystem=home): ~/.local/bin is a distinct host directory.
        app_local_bin = self.home / ".var" / "app" / FLATPAK_ID / ".local" / "bin"
        app_local_bin.unlink()
        app_local_bin.mkdir()
        env_home, _, _ = self.run_launcher()
        home_path_entries = env_home["PATH"].split(":")
        self.assertNotIn(str(local_bin), home_path_entries)
        self.assertEqual(home_path_entries[0], npm_bin)
        self.assertEqual(home_path_entries[1], "/app/bin")
        self.assertLess(home_path_entries.index("/app/bin"), home_path_entries.index("/usr/bin"))

    def test_pixi_bin_is_last_and_setup_is_opt_in(self):
        env, _, _ = self.run_launcher()
        pixi = self.data / "t3code" / "pixi"
        self.assertEqual(env["PIXI_HOME"], str(pixi))
        self.assertEqual(env["PATH"].split(":")[-1], str(pixi / "bin"))
        self.assertFalse(pixi.exists())

    def test_pixi_setup_rejects_bad_download_and_preserves_existing_install(self):
        env, _, _ = self.run_launcher()
        curl = self.root / "curl"
        curl.write_text("#!/bin/sh\necho invalid > pixi.tar.gz\n")
        curl.chmod(0o755)
        env["PATH"] = f"{self.root}:{env['PATH']}"
        command = ["bash", str(ROOT / "t3code-tools-setup")]
        result = subprocess.run(command, env=env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("pixi.tar.gz: FAILED", result.stdout)
        binary = Path(env["PIXI_HOME"]) / "bin" / "pixi"
        self.assertEqual(list(binary.parent.iterdir()), [])
        binary.write_text("not executable")
        result = subprocess.run(command, env=env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(str(binary), result.stderr)
        self.assertEqual(binary.read_text(), "not executable")

        binary.write_text("updated by user")
        binary.chmod(0o755)
        result = subprocess.run(command, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(binary.read_text(), "updated by user")

    def test_emulator_console_token_created_mode_600_and_never_clobbered(self):
        sdk = self.data / "t3code" / "android" / "sdk" / "current"
        sdk.mkdir(parents=True)

        self.run_launcher()
        console_token = self.data / "t3code" / "android" / "emulator-console-token"
        home_token = self.home / ".emulator_console_auth_token"
        self.assertTrue(console_token.is_file())
        self.assertTrue(home_token.is_file())
        self.assertFalse(home_token.is_symlink())
        self.assertEqual(stat.S_IMODE(console_token.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(home_token.stat().st_mode), 0o600)
        first_token = console_token.read_text()
        self.assertTrue(first_token)
        self.assertEqual(home_token.read_text(), first_token)

        # Second run preserves the existing persistent token and does not clobber
        # an existing home token.
        home_token.write_text("custom-home-token")
        self.run_launcher()
        self.assertEqual(console_token.read_text(), first_token)
        self.assertEqual(home_token.read_text(), "custom-home-token")

        # When home token is absent, it is repopulated from the persistent token.
        home_token.unlink()
        self.run_launcher()
        self.assertEqual(home_token.read_text(), first_token)
        self.assertEqual(stat.S_IMODE(home_token.stat().st_mode), 0o600)

    def test_claude_config_dir_default_and_override(self):
        env_default, _, _ = self.run_launcher()
        self.assertEqual(env_default["CLAUDE_CONFIG_DIR"], str(self.home / ".claude"))

        custom_claude = str(self.root / "custom-claude")
        env_override, _, _ = self.run_launcher(env_overrides={"CLAUDE_CONFIG_DIR": custom_claude})
        self.assertEqual(env_override["CLAUDE_CONFIG_DIR"], custom_claude)

    def test_git_xdg_config_created_without_clobbering_existing_file(self):
        git_config = self.config / "git" / "config"
        self.assertFalse(git_config.exists())
        self.run_launcher()
        self.assertTrue(git_config.is_file())
        self.assertEqual(git_config.read_text(), "")

        existing = "[user]\n\tname = Example\n"
        git_config.write_text(existing)
        self.run_launcher()
        self.assertEqual(git_config.read_text(), existing)

    def test_histfile_fallback_and_overrides(self):
        # Without XDG_STATE_HOME or HISTFILE, falls back to app-private state dir.
        env_fallback, _, _ = self.run_launcher(unset_vars=("XDG_STATE_HOME", "HISTFILE"))
        expected_fallback = (
            self.home / ".var" / "app" / FLATPAK_ID / ".local" / "state" / "bash" / "history"
        )
        self.assertEqual(env_fallback["HISTFILE"], str(expected_fallback))
        self.assertTrue(expected_fallback.parent.is_dir())

        # With XDG_STATE_HOME set, uses $XDG_STATE_HOME/bash/history.
        xdg_state = self.root / "state"
        env_state, _, _ = self.run_launcher(
            env_overrides={"XDG_STATE_HOME": str(xdg_state)},
            unset_vars=("HISTFILE",),
        )
        self.assertEqual(env_state["HISTFILE"], str(xdg_state / "bash" / "history"))
        self.assertTrue((xdg_state / "bash").is_dir())

        # Explicit HISTFILE override is preserved.
        custom_hist = self.root / "custom-history" / "bash_history"
        env_custom, _, _ = self.run_launcher(env_overrides={"HISTFILE": str(custom_hist)})
        self.assertEqual(env_custom["HISTFILE"], str(custom_hist))
        self.assertTrue(custom_hist.parent.is_dir())

    def test_wayland_and_x11_flags_and_forwarded_arguments(self):
        _, argv_x11, result_x11 = self.run_launcher("--user-flag", "value", unset_vars=("WAYLAND_DISPLAY",))
        self.assertIn("Running on X11", result_x11.stdout)
        self.assertEqual(argv_x11, ["/app/bin/t3code/t3code", "--user-flag", "value"])

        _, argv_wayland, result_wayland = self.run_launcher(
            "--user-flag", "value", env_overrides={"WAYLAND_DISPLAY": "wayland-0"}
        )
        self.assertIn("Running on native Wayland", result_wayland.stdout)
        self.assertEqual(argv_wayland[0], "/app/bin/t3code/t3code")
        for flag in (
            "--ozone-platform-hint=auto",
            "--enable-wayland-ime",
            "--wayland-text-input-version=3",
        ):
            self.assertIn(flag, argv_wayland)
        self.assertEqual(argv_wayland[-2:], ["--user-flag", "value"])


if __name__ == "__main__":
    unittest.main()
