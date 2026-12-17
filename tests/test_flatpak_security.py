"""Regression cases for valid YAML that previously hid unsafe finish arguments."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CHECKER = Path(__file__).resolve().parents[1] / "scripts/check-flatpak-security.py"
SAFE_LAUNCHER = '#!/bin/bash\nexec /app/bin/t3code "$@"\n'
REQUIRED_PERSIST = (".t3", ".pi", ".gemini", ".codex", ".claude", ".ssh", ".local/bin")
REQUIRED_PERSIST_YAML = "".join(f"  - --persist={entry}\n" for entry in REQUIRED_PERSIST)
REQUIRED_PERSIST_LIST = ", ".join(f'"--persist={entry}"' for entry in REQUIRED_PERSIST)


class FlatpakSecurityTests(unittest.TestCase):
    def check_source(self, manifest, allowed, launcher=SAFE_LAUNCHER):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "manifest.yml").write_text(manifest)
            (root / "launcher").write_text(launcher)
            result = subprocess.run(
                [sys.executable, str(CHECKER), str(root / "manifest.yml"), str(root / "launcher")],
                capture_output=True, text=True, check=False,
            )
        self.assertEqual(result.returncode, 0 if allowed else 1, result.stdout + result.stderr)
        if not allowed:
            self.assertIn("FAIL:", result.stderr)

    def test_yaml_scalar_forms_cannot_hide_host_access(self):
        for source in (
            f'permission: &permission --filesystem=home\nfinish-args:\n  - *permission\n  - --persist=.t3\n  - --persist=.pi\n  - --persist=.gemini\n  - --persist=.codex\n  - --persist=.claude\n  - --persist=.ssh\n  - --persist=.local/bin\n',
            f'finish-args:\n  - "--filesystem=\\x68ome"\n  - --persist=.t3\n  - --persist=.pi\n  - --persist=.gemini\n  - --persist=.codex\n  - --persist=.claude\n  - --persist=.ssh\n  - --persist=.local/bin\n',
            f'finish-args:\n  - >-\n    --filesystem=home\n  - --persist=.t3\n  - --persist=.pi\n  - --persist=.gemini\n  - --persist=.codex\n  - --persist=.claude\n  - --persist=.ssh\n  - --persist=.local/bin\n',
            f'finish-args: [{REQUIRED_PERSIST_LIST}, "--filesystem=home:ro"]\n',
            f'defaults: &defaults {{finish-args: [{REQUIRED_PERSIST_LIST}, "--filesystem=home"]}}\n<<: *defaults\n',
        ):
            with self.subTest(source=source):
                self.check_source(source, False)

    def test_wildcard_bus_names_and_split_arguments(self):
        for arguments in (
            '"--talk-name=org.freedesktop.*"',
            '"--own-name=org.*"',
            '"--talk-name", "org.freedesktop.Flatpak"',
            '"--socket", "session-bus"',
            '"--filesystem", "home:ro"',
        ):
            with self.subTest(arguments=arguments):
                self.check_source(f"finish-args: [{REQUIRED_PERSIST_LIST}, {arguments}]\n", False)

    def test_device_grants_reject_all_but_allow_narrow_devices(self):
        for argument in (
            '"--device=all"', '"--device", "all"',
            '"--device=usb"', '"--device", "input"',
        ):
            with self.subTest(argument=argument):
                self.check_source(f"finish-args: [{REQUIRED_PERSIST_LIST}, {argument}]\n", False)
        self.check_source(
            f'finish-args: [{REQUIRED_PERSIST_LIST}, "--device=kvm", "--device=dri"]\n', True
        )

    def test_normalized_credential_paths_and_parent_grants(self):
        for path in (
            "~/./.ssh:ro", "~/.ssh/key:ro", "~/.ssh/../.gnupg:ro",
            "~/.local:ro", "~/.local/share:ro", "~/.local/share/keyrings:ro",
            "~/.config:ro", "xdg-config:ro",
            "/home/alice/.ssh:ro", "/var/home/alice/.gnupg:ro", "/root/.ssh:ro",
            "//home/alice/.ssh:ro", "~/../alice/.ssh:ro", "xdg-config/../.ssh:ro",
        ):
            with self.subTest(path=path):
                self.check_source(f'finish-args: [{REQUIRED_PERSIST_LIST}, "--filesystem={path}"]\n', False)

    def test_host_pi_and_other_app_state_cannot_be_mounted(self):
        for path in (
            "~/.pi", "~/.pi:ro", "~/.pi/agent/auth.json:ro",
            "~/./.pi/agent/settings.json:ro", "home/.pi:ro",
            "home/.pi/agent/sessions:ro", "/home/alice/.pi:ro",
            "/var/home/alice/.pi:ro", "home/.ssh:ro",
            "~/.t3:ro", "~/.codex:ro", "~/.claude:ro",
        ):
            with self.subTest(path=path):
                self.check_source(f'finish-args: [{REQUIRED_PERSIST_LIST}, "--filesystem={path}"]\n', False)

    def test_host_antigravity_state_cannot_be_mounted(self):
        for path in (
            "~/.gemini", "~/.gemini:ro", "~/.gemini/antigravity-cli/settings.json:ro",
            "~/./.gemini/config/skills:ro", "~/.gemini/../.gemini:ro",
            "home/.gemini:ro", "home/.gemini/antigravity-acp/acp_token.json:ro",
            "/home/alice/.gemini:ro", "/var/home/alice/.gemini:ro",
            "//home/alice/.gemini:ro", "/root/.gemini:ro", "/var/roothome/.gemini:ro",
            "~:ro", "home:ro", "/home/alice:ro", "/var/home/alice:ro",
        ):
            with self.subTest(path=path):
                self.check_source(f'finish-args: [{REQUIRED_PERSIST_LIST}, "--filesystem={path}"]\n', False)
        self.check_source(
            f'finish-args: [{REQUIRED_PERSIST_LIST}, "--filesystem=~/.gemini-public-project:ro"]\n',
            True,
        )

    def test_invalid_or_ambiguous_manifests_fail_closed(self):
        for source in (
            "{}\n", "finish-args: false\n", "finish-args: [null]\n",
            "finish-args: [[--share=network]]\n", "finish-args: [\n",
            'finish-args: ["--share=network"]\nfinish-args: ["--filesystem=home"]\n',
            'finish-args: ["--filesystem"]\n',
            'finish-args: ["--filesystem="]\n',
        ):
            with self.subTest(source=source):
                self.check_source(source, False)

    def check_installed_permissions(
        self,
        grant,
        allowed,
        persistent=".t3;.pi;.gemini;.codex;.claude;.ssh;.local/bin;",
        sockets="",
        devices="dri;kvm;",
        bus_policy="",
    ):
        with tempfile.TemporaryDirectory() as directory:
            metadata = Path(directory) / "permissions"
            metadata.write_text(
                f"[Context]\nsockets={sockets}\ndevices={devices}\n"
                f"persistent={persistent}\nfilesystems={grant};\n"
                + (f"[Session Bus Policy]\n{bus_policy}\n" if bus_policy else "")
            )
            result = subprocess.run(
                [sys.executable, str(CHECKER), "--installed", str(metadata)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0 if allowed else 1, result.stdout + result.stderr)
            if not allowed:
                self.assertIn("FAIL:", result.stderr)

    def test_installed_permissions_reject_credential_files_and_parents(self):
        for grant, allowed in (
            ("xdg-documents/projects:rw", True),
            ("~/.pi-public-project:ro", True),
            ("~/.gemini-public-project:ro", True),
            ("~/.pi/agent/auth.json:ro", False),
            ("~/./.pi/agent/auth.json:ro", False),
            ("home/.pi/agent/auth.json:ro", False),
            ("/home/alice/.pi/agent/auth.json:ro", False),
            ("//var/home/alice/.pi/agent/auth.json:ro", False),
            ("/root/.pi/agent/auth.json:ro", False),
            ("~/.gemini", False),
            ("~/.gemini/antigravity-acp/acp_token.json:ro", False),
            ("~/./.gemini/config/skills:ro", False),
            ("home/.gemini/antigravity-cli/settings.json:ro", False),
            ("/home/alice/.gemini:ro", False),
            ("//var/home/alice/.gemini:ro", False),
            ("/root/.gemini:ro", False),
            ("/var/roothome/.gemini:ro", False),
            ("/home/alice:ro", False),
            ("~/.ssh/key:ro", False),
            ("~/.codex/auth.json:ro", False),
            ("~/.local:ro", False),
            ("~:ro", False),
            ("/home:ro", False),
            ("host:ro", False),
            ("xdg-data:ro", False),
            ("~/../alice/.pi:ro", False),
        ):
            with self.subTest(grant=grant):
                self.check_installed_permissions(grant, allowed)

    def test_installed_antigravity_state_requires_persistence(self):
        for persistent in (
            ".t3;.pi;.codex;.claude;.ssh;.local/bin;",
            ".t3;.pi;.gemini/config;.codex;.claude;.ssh;.local/bin;",
        ):
            with self.subTest(persistent=persistent):
                self.check_installed_permissions("", False, persistent)
        self.check_installed_permissions("", True)

    def test_installed_permissions_require_all_persistent_directories(self):
        required = (".t3", ".pi", ".gemini", ".codex", ".claude", ".ssh", ".local/bin")
        for missing in required:
            with self.subTest(missing=missing):
                present = ";".join(entry for entry in required if entry != missing) + ";"
                self.check_installed_permissions("", False, present)
        self.check_installed_permissions("", True, ";".join(required) + ";")

    def test_installed_permissions_reject_ssh_auth_wide_devices_and_bus_portal(self):
        self.check_installed_permissions("", False, sockets="wayland;ssh-auth;")
        self.check_installed_permissions("", False, devices="dri;kvm;all;")
        self.check_installed_permissions("", False, bus_policy="org.freedesktop.Flatpak=talk")
        self.check_installed_permissions("", False, bus_policy="org.freedesktop.*=talk")
        self.check_installed_permissions("", True, bus_policy="org.freedesktop.Flatpak=none")

    def test_safe_yaml_and_app_private_persistence_remain_allowed(self):
        self.check_source(
            'network: &network "--share=network"\n'
            'finish-args:\n'
            '  - *network\n'
            f'{REQUIRED_PERSIST_YAML}'
            '  - --filesystem=xdg-documents/projects:rw\n'
            '  - --filesystem=~/.ssh-public-project:ro\n'
            '  - --talk-name=org.freedesktop.Notifications\n',
            True,
        )
        self.check_source(f"finish-args: [{REQUIRED_PERSIST_LIST}]\n", True)

    def test_source_rejects_ssh_auth_system_bus_devel_and_xdg_data(self):
        for argument in (
            '"--socket=ssh-auth"',
            '"--socket", "ssh-auth"',
            '"--system-talk-name=org.freedesktop.Accounts"',
            '"--system-talk-name", "org.freedesktop.systemd1"',
            '"--system-own-name=com.example.Daemon"',
            '"--system-own-name", "com.example.Daemon"',
            '"--allow=devel"',
            '"--allow", "devel"',
            '"--filesystem=xdg-data"',
            '"--filesystem=xdg-data:ro"',
            '"--filesystem=xdg-data/keyrings:ro"',
            '"--filesystem", "xdg-data"',
        ):
            with self.subTest(argument=argument):
                self.check_source(f"finish-args: [{REQUIRED_PERSIST_LIST}, {argument}]\n", False)
        self.check_source(f'finish-args: [{REQUIRED_PERSIST_LIST}, "--allow=bluetooth"]\n', True)

    def test_source_requires_all_persistent_directories(self):
        for missing in REQUIRED_PERSIST:
            with self.subTest(missing=missing):
                present = ", ".join(
                    f'"--persist={entry}"' for entry in REQUIRED_PERSIST if entry != missing
                )
                self.check_source(f"finish-args: [{present}]\n", False)
        self.check_source("finish-args: []\n", False)
        self.check_source(f"finish-args: [{REQUIRED_PERSIST_LIST}]\n", True)

    def test_launcher_local_bin_requires_app_private_persistence(self):
        launcher = 'export PATH="$HOME/.local/bin:$PATH"\n'
        others = ", ".join(
            f'"--persist={entry}"' for entry in REQUIRED_PERSIST if entry != ".local/bin"
        )
        for manifest in (
            f"finish-args: [{others}, --persist=.local/bin]\n",
            f"finish-args: [{others}, --persist=./.local/bin/]\n",
            f"finish-args: [{others}, --persist, .local/bin]\n",
        ):
            with self.subTest(manifest=manifest):
                self.check_source(manifest, True, launcher)
        for manifest in (
            f"finish-args: [{others}, --persist=.local]\n",
            f"finish-args: [{others}, --persist=.local/bin/tools]\n",
            f'finish-args: [{others}, --persist=.local/bin, "--filesystem=~/.local/bin"]\n',
        ):
            with self.subTest(manifest=manifest):
                self.check_source(manifest, False, launcher)

    def test_known_launcher_bridges_remain_blocked(self):
        for launcher in (
            "#!/bin/bash\nflatpak-spawn --host bash\n",
            'export PATH="$HOME/.local/bin:$PATH"\n',
            'export PATH="${HOME}/.local/bin:$PATH"\n',
        ):
            with self.subTest(launcher=launcher):
                self.check_source("finish-args: []\n", False, launcher)
        self.check_source(
            f"finish-args: [{REQUIRED_PERSIST_LIST}]\n",
            False,
            "#!/bin/bash\nflatpak-spawn --host bash\n",
        )

    def test_unscoped_host_keyring_bus_names_are_blocked(self):
        for bus_name in (
            "org.freedesktop.secrets",
            "org.kde.kwalletd",
            "org.kde.kwalletd5",
            "org.kde.kwalletd6",
            "org.kde.*",
        ):
            with self.subTest(source_bus=bus_name):
                self.check_source(
                    f'finish-args: [{REQUIRED_PERSIST_LIST}, "--talk-name={bus_name}"]\n',
                    False,
                )
            with self.subTest(installed_bus=bus_name):
                self.check_installed_permissions(
                    "",
                    False,
                    bus_policy=f"{bus_name}=talk\n",
                )


if __name__ == "__main__":
    unittest.main()
