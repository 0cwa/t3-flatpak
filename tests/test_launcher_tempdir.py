"""Exercise the Electron handoff and launcher-owned scratch lifecycle."""

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
import unittest


LAUNCHER = Path(__file__).resolve().parents[1] / "startt3code"
APP_ID = "com.t3tools.t3code"


class LauncherTempDirTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.cache = self.root / "cache"
        self.capture = self.root / "capture.json"
        self.env = {
            "PATH": os.defpath,
            "HOME": str(self.root / "home"),
            "XDG_CACHE_HOME": str(self.cache),
            "XDG_RUNTIME_DIR": str(self.root / "missing-runtime"),
            "FLATPAK_ID": APP_ID,
            "CAPTURE": str(self.capture),
            "PYTHON": sys.executable,
        }

    def launch(self, *, env=None, before="", handoff="", after="", status=0):
        self.capture.unlink(missing_ok=True)
        script = before + r'''
zypak-wrapper() {
    "$PYTHON" -c '
import json, os, pathlib, stat
p = pathlib.Path(os.environ["TMPDIR"])
(p / "scratch").write_text("agent scratch")
pathlib.Path(os.environ["CAPTURE"]).write_text(json.dumps({
    "path": str(p), "mode": stat.S_IMODE(p.stat().st_mode),
    "uid": p.stat().st_uid, "physical": str(p.resolve()),
}))'
''' + handoff + f"\nreturn {status}\n}}\n" + 'source "$1"\n' + after
        return subprocess.run(
            ["bash", "-uc", script, "bash", LAUNCHER],
            env=self.env if env is None else env,
            capture_output=True, text=True, check=False,
        )

    def captured(self, result, status=0):
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return json.loads(self.capture.read_text())

    def test_default_is_private_physical_cache_storage_and_cleaned_on_exit(self):
        # A usable runtime directory must not pull the default back onto tmpfs.
        runtime = Path(self.env["XDG_RUNTIME_DIR"])
        (runtime / "app" / APP_ID).mkdir(parents=True)
        physical = self.root / "physical cache ; ' $quoted"
        physical.mkdir()
        self.cache.symlink_to(physical)
        # Cleanup must unlink symlinks in scratch, never follow them.
        outside = self.root / "keep"
        outside.mkdir()
        (outside / "marker").touch()
        result = self.launch(
            before="umask 000\n",
            handoff='ln -s -- "$HOME/../keep" "$TMPDIR/outside"',
        )
        info = self.captured(result)
        path = Path(info["path"])
        self.assertEqual(path.parent, physical / "t3code/tmp")
        self.assertEqual(info["path"], info["physical"])
        self.assertEqual(info["mode"], 0o700)
        self.assertEqual(info["uid"], os.getuid())
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        self.assertFalse(path.exists())
        self.assertTrue((outside / "marker").exists())

    def test_empty_override_uses_default(self):
        info = self.captured(self.launch(env={**self.env, "TMPDIR": ""}))
        self.assertEqual(Path(info["path"]).parent, self.cache / "t3code/tmp")

    def test_missing_xdg_cache_uses_app_private_host_backing(self):
        for value in (None, ""):
            with self.subTest(xdg_cache=value):
                env = {**self.env, "FLATPAK_ID": "org.example.OtherApp"}
                if value is None:
                    del env["XDG_CACHE_HOME"]
                else:
                    env["XDG_CACHE_HOME"] = value
                info = self.captured(self.launch(env=env))
                self.assertEqual(
                    Path(info["path"]).parent,
                    Path(env["HOME"]) / ".var/app/org.example.OtherApp/cache/t3code/tmp",
                )

    def test_explicit_override_is_preserved_and_never_cleaned_or_chmodded(self):
        (Path(self.env["XDG_RUNTIME_DIR"]) / "app" / APP_ID).mkdir(parents=True)
        explicit = self.root / "user scratch ; quoted ' directory"
        explicit.mkdir(mode=0o750)
        mode = stat.S_IMODE(explicit.stat().st_mode)
        for status in (0, 23):
            with self.subTest(status=status):
                info = self.captured(self.launch(
                    env={**self.env, "TMPDIR": str(explicit)}, status=status,
                ), status=status)
                self.assertEqual(info["path"], str(explicit))
                self.assertEqual(info["mode"], mode)
                self.assertTrue((explicit / "scratch").exists())
                self.assertFalse((self.cache / "t3code/tmp").exists())

    def test_explicit_runtime_symlink_retains_codex_compatibility(self):
        runtime = self.root / "run/user/1000"
        physical = self.root / "run/flatpak/app" / APP_ID
        runtime.mkdir(parents=True)
        physical.mkdir(parents=True)
        (runtime / "app").symlink_to("../../flatpak/app")
        info = self.captured(self.launch(env={
            **self.env, "XDG_RUNTIME_DIR": str(runtime),
            "TMPDIR": str(runtime / "app" / APP_ID),
        }))
        self.assertEqual(info["path"], str(physical))
        self.assertTrue((physical / "scratch").exists())

    def test_relative_override_is_resolved(self):
        explicit = self.root / "relative scratch"
        explicit.mkdir()
        info = self.captured(self.launch(env={
            **self.env, "TMPDIR": os.path.relpath(explicit),
        }))
        self.assertEqual(info["path"], str(explicit))

    def test_invalid_override_fails_without_launching_or_falling_back(self):
        not_a_dir = self.root / "file"
        not_a_dir.touch()
        read_only = self.root / "read-only"
        read_only.mkdir(mode=0o500)
        no_search = self.root / "no-search"
        no_search.mkdir(mode=0o600)
        dangling = self.root / "dangling"
        dangling.symlink_to("missing")
        for path in (self.root / "missing", not_a_dir, dangling, read_only, no_search):
            with self.subTest(path=path):
                # Container root may bypass mode bits just like Bash's -w and -x.
                if path in (read_only, no_search) and os.access(path, os.W_OK | os.X_OK):
                    self.skipTest("directory is writable and searchable by this user")
                result = self.launch(env={**self.env, "TMPDIR": str(path)})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(str(path), result.stderr)
                self.assertFalse(self.capture.exists())
                self.assertFalse(self.cache.exists())

    def test_cache_creation_failure_does_not_fall_back_to_tmpfs(self):
        self.cache.touch()
        result = self.launch()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cannot create private temporary storage", result.stderr)
        self.assertFalse(self.capture.exists())

    def test_mktemp_failure_does_not_launch(self):
        result = self.launch(before="mktemp() { return 1; };\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cannot create private temporary storage", result.stderr)
        self.assertFalse(self.capture.exists())

    def test_cleanup_keeps_wrapper_failure_status(self):
        info = self.captured(self.launch(status=23), status=23)
        self.assertFalse(Path(info["path"]).exists())

    def test_cleanup_uses_captured_path_even_if_tmpdir_changes(self):
        explicit = self.root / "keep"
        explicit.mkdir()
        (explicit / "marker").touch()
        info = self.captured(self.launch(after='export TMPDIR="$HOME/../keep"\n'))
        self.assertFalse(Path(info["path"]).exists())
        self.assertTrue((explicit / "marker").exists())

    def test_cleanup_leaves_other_sessions_and_old_files_alone(self):
        parent = self.cache / "t3code/tmp"
        old = parent / "session.old"
        old.mkdir(parents=True)
        (old / "marker").touch()
        os.utime(old, (1, 1))
        # Keep one launcher alive while another starts and exits.
        ready = self.root / "ready"
        first = subprocess.Popen(
            ["bash", "-uc", r'''
zypak-wrapper() {
    printf '%s' "$TMPDIR" > "$HOME/../ready"
    read -r release
}
source "$1"
''', "bash", LAUNCHER], env=self.env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True,
        )
        try:
            deadline = time.monotonic() + 5
            while not ready.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(ready.exists(), "first launcher never reached handoff")
            active = Path(ready.read_text())
            second = self.captured(self.launch())
            self.assertNotEqual(str(active), second["path"])
            self.assertTrue(active.is_dir())
            self.assertTrue((old / "marker").exists())
            out, err = first.communicate("release\n", timeout=5)
            self.assertEqual(first.returncode, 0, out + err)
            self.assertFalse(active.exists())
        finally:
            if first.poll() is None:
                first.kill()
                first.communicate()

    def test_set_u_safe_without_wayland_and_swangle_not_duplicated(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            sdk = root / "android-sdk"
            sdk.mkdir()
            result = subprocess.run(
                [
                    "bash", "-uc",
                    'zypak-wrapper() { :; }; '
                    'source "$1"; '
                    'first="$EXPO_DEVICE_HUB_EMULATOR_EXTRA_ARGS"; '
                    'source "$1"; '
                    'printf "%s\\n%s\\n" "$first" "$EXPO_DEVICE_HUB_EMULATOR_EXTRA_ARGS"',
                    "bash", LAUNCHER,
                ],
                env={
                    "PATH": os.defpath,
                    "HOME": str(root / "home"),
                    "ANDROID_HOME": str(sdk),
                    "FLATPAK_ID": "org.example.TestLauncher",
                },
                check=True,
                capture_output=True,
                text=True,
            )
            lines = result.stdout.splitlines()
            self.assertIn("Running on X11", lines)
            self.assertEqual(lines[-2], "-gpu swangle")
            self.assertEqual(lines[-1], "-gpu swangle")
