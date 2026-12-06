import os
from pathlib import Path
import subprocess
import tempfile
import unittest


LAUNCHER = Path(__file__).resolve().parents[1] / "startt3code"
APP_ID = "com.t3tools.t3code"


class LauncherTempDirTest(unittest.TestCase):
    def test_passes_the_physical_runtime_directory_to_electron(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            runtime = root / "run" / "user" / "1000"
            physical = root / "run" / "flatpak" / "app" / APP_ID
            runtime.mkdir(parents=True)
            physical.mkdir(parents=True)
            (runtime / "app").symlink_to("../../flatpak/app")

            result = subprocess.run(
                [
                    "bash", "-c",
                    'zypak-wrapper() { printf "%s\\n" "$TMPDIR"; }; source "$1"',
                    "bash", LAUNCHER,
                ],
                env={
                    "PATH": os.defpath,
                    "HOME": str(root / "home"),
                    "XDG_RUNTIME_DIR": str(runtime),
                    "FLATPAK_ID": APP_ID,
                },
                check=True,
                capture_output=True,
                text=True,
            )

            self.assertEqual(result.stdout.splitlines()[-1], str(physical))

    def test_tmpdir_falls_back_from_unset_or_missing_runtime_dir(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            missing_runtime = root / "missing-runtime"
            missing_runtime.mkdir()

            for xdg_runtime in (None, "", str(missing_runtime)):
                with self.subTest(xdg_runtime=xdg_runtime):
                    env = {
                        "PATH": os.defpath,
                        "HOME": str(root / "home"),
                        "FLATPAK_ID": "org.example.MissingRuntimeApp",
                    }
                    if xdg_runtime is not None:
                        env["XDG_RUNTIME_DIR"] = xdg_runtime
                    result = subprocess.run(
                        [
                            "bash", "-c",
                            'zypak-wrapper() { printf "%s\\n" "$TMPDIR"; }; source "$1"',
                            "bash", LAUNCHER,
                        ],
                        env=env,
                        check=True,
                        capture_output=True,
                        text=True,
                    )
                    tmpdir = result.stdout.splitlines()[-1]
                    self.assertEqual(tmpdir, "/tmp")
                    self.assertFalse(tmpdir.startswith("/app/"))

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
