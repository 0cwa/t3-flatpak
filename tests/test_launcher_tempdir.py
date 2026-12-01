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
