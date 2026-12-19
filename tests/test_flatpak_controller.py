import contextlib
from importlib.machinery import SourceFileLoader
import importlib.util
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
CONTROLLER = ROOT / "scripts/t3-flatpak-ctl"
APP = "com.t3tools.t3code"
REF = f"app/{APP}/x86_64/master"
TOOLS = f"{APP}.Tools"

_SPEC = importlib.util.spec_from_loader(
    "t3_flatpak_ctl", SourceFileLoader("t3_flatpak_ctl", str(CONTROLLER))
)
ctl = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(ctl)


class ControllerTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.responses_path = self.root / "responses.json"
        shim = self.root / "flatpak"
        shim.write_text(
            f"#!{sys.executable}\n"
            "import json, os, pathlib, sys\n"
            "answers = json.loads(pathlib.Path(os.environ['RESPONSES']).read_text())\n"
            "sys.stdout.write(answers[' '.join(sys.argv[1:])])\n"
        )
        shim.chmod(0o755)
        self.home = self.root / "home"
        self.home.mkdir()
        self.env = {
            **os.environ,
            "PATH": f"{self.root}:{os.environ['PATH']}",
            "RESPONSES": str(self.responses_path),
            "XDG_RUNTIME_DIR": str(self.root),
            "HOME": str(self.home),
        }
        self.app_root = self.root / REF
        self.responses = {
            f"info --user --show-ref {APP}": REF,
            f"info --user --show-metadata {REF}":
                f"[Extension {TOOLS}]\nversion=26.08\n[Context]\nsockets=wayland;\n",
            f"info --user --show-commit {REF}": "new-commit",
            f"info --user --show-location {REF}": str(self.app_root / "new-commit"),
            f"info --user --show-permissions {REF}":
                "[Context]\nfilesystems=/projects;!/projects/private;\n"
                "[Session Bus Policy]\norg.freedesktop.Flatpak=talk\n"
                "[Environment]\nAPI_TOKEN=never-print-this\n",
            "override --user --show": "[Context]\nfilesystems=/projects;\n",
            f"override --user --show {APP}":
                "[Session Bus Policy]\norg.freedesktop.Flatpak=talk\n",
            "override --system --show": "",
            f"override --system --show {APP}": "",
            "list --runtime --columns=ref:f,installation:f,origin:f":
                f"{TOOLS}.Good/x86_64/26.08\tuser\ttools\n"
                f"{TOOLS}.Old/x86_64/25.08\tsystem\ttools\n",
            "ps --columns=instance:f,application:f": f"10\t{APP}\n20\t{APP}\n30\t{APP}\n",
        }
        for ident, commit, sandbox in (("10", "old-commit", ""), ("20", "new-commit", "sandbox=true\n")):
            info = self.root / ".flatpak" / ident / "info"
            info.parent.mkdir(parents=True)
            info.write_text(
                f"[Instance]\napp-path={self.app_root / commit / 'files'}\n"
                f"app-commit={commit}\n{sandbox}app-extensions={TOOLS}.Good=abc;\n"
                "[Context]\nfilesystems=/running;\n[Environment]\nAPI_TOKEN=another-secret\n"
            )

    def run_ctl(self, *args, succeeds=True, flatpak_info=None):
        self.responses_path.write_text(json.dumps(self.responses))
        info_path = self.root / "missing-flatpak-info" if flatpak_info is None else flatpak_info
        stdout = io.StringIO()
        stderr = io.StringIO()
        returncode = 0
        with (
            mock.patch.dict(os.environ, self.env, clear=True),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            try:
                ctl.main([str(arg) for arg in args], flatpak_info=info_path)
            except SystemExit as exc:
                returncode = exc.code if isinstance(exc.code, int) else 1
        result = SimpleNamespace(
            returncode=returncode,
            stdout=stdout.getvalue(),
            stderr=stderr.getvalue(),
        )
        self.assertEqual(result.returncode == 0, succeeds, result.stderr)
        return result

    def test_status_separates_layers_and_running_state(self):
        output = self.run_ctl("status", "--json").stdout
        self.assertNotIn("API_TOKEN", output)
        self.assertNotIn("never-print-this", output)
        self.assertNotIn("another-secret", output)
        data = json.loads(output)
        layers = data["permission_layers"]
        self.assertEqual(layers["manifest"]["sockets"], ["wayland"])
        self.assertEqual(layers["user global override"]["filesystems"], ["/projects"])
        self.assertEqual(
            layers["user app override"]["host_portal_rules"],
            {"org.freedesktop.Flatpak": "talk"},
        )
        self.assertIn("!/projects/private", data["next_launch_defaults"]["filesystems"])
        app, child = data["running_instances"]
        self.assertTrue(app["restart_for_installed_build"])
        self.assertEqual(app["permissions"]["filesystems"], ["/running"])
        self.assertEqual(app["mounted_tools"], [f"{TOOLS}.Good=abc"])
        self.assertEqual(child["kind"], "restricted child")
        self.assertIsNone(child["restart_for_installed_build"])
        self.assertTrue(data["installed_tools"][0]["matches_arch_and_branch"])
        self.assertFalse(data["installed_tools"][1]["matches_arch_and_branch"])

    def test_human_report_identifies_host_portal_and_restart(self):
        output = self.run_ctl("status").stdout
        self.assertTrue(output.startswith("Host portal rules for next launch:"))
        self.assertIn("Restart needed for installed build: yes", output)
        self.assertNotIn("another-secret", output)

    def test_path_uses_flatpak_for_each_spelling_and_keeps_denial(self):
        destination = self.root / "projects/private"
        destination.mkdir(parents=True)
        alias = self.root / "alias"
        alias.symlink_to(destination)
        self.responses[f"info --user --file-access={alias} {REF}"] = "read-only\n"
        self.responses[f"info --user --file-access={destination} {REF}"] = "hidden\n"
        output = self.run_ctl("check-path", alias).stdout
        self.assertIn(f"{alias}: read-only", output)
        self.assertIn(f"{destination}: hidden", output)

    def test_project_plan_quotes_the_path_and_never_applies_it(self):
        project = self.home / "project with spaces"
        project.mkdir()
        command, _ = self.run_ctl("plan", "project", project).stdout.splitlines()
        self.assertEqual(shlex.split(command), [
            "flatpak", "override", "--user", f"--filesystem={project}:ro", APP,
        ])
        rw_command, _ = self.run_ctl("plan", "project", "--rw", project).stdout.splitlines()
        self.assertEqual(shlex.split(rw_command), [
            "flatpak", "override", "--user", f"--filesystem={project}:rw", APP,
        ])
        self.run_ctl("plan", "project", self.home, succeeds=False)

    def test_refuses_to_run_when_flatpak_info_is_present(self):
        present_info = self.root / "flatpak-info"
        present_info.write_text("[Application]\nname=com.t3tools.t3code\n")
        result = self.run_ctl("status", succeeds=False, flatpak_info=present_info)
        self.assertIn("outside Flatpak", result.stderr)

        if Path("/.flatpak-info").is_file():
            cli = subprocess.run(
                [sys.executable, str(CONTROLLER), "status"],
                capture_output=True, text=True, env=self.env,
            )
            self.assertEqual(cli.returncode, 1)
            self.assertIn("outside Flatpak", cli.stderr)

    def test_extension_plan_uses_the_declared_tools_branch(self):
        output = self.run_ctl("plan", "extension", "tools", f"{TOOLS}.Good").stdout
        self.assertIn(f"runtime/{TOOLS}.Good/x86_64/26.08", output)
        self.assertNotIn("/master", output)
        self.run_ctl("plan", "extension", "tools", "org.example.Unrelated", succeeds=False)

    def _set_doctor_permissions(self, *, persistent=None, sockets=()):
        if persistent is None:
            persistent = ctl.REQUIRED_PERSISTENT_DIRS
        lines = ["[Context]"]
        if persistent:
            lines.append("persistent=" + ";".join(persistent) + ";")
        if sockets:
            lines.append("sockets=" + ";".join(sockets) + ";")
        lines.append("[Environment]\nAPI_TOKEN=never-print-this\n")
        self.responses[f"info --user --show-permissions {REF}"] = "\n".join(lines) + "\n"

    def _clear_running_instances(self):
        self.responses["ps --columns=instance:f,application:f"] = ""

    def _base_probe_data(self, **overrides):
        data = {
            "broken_links": [],
            "shadowed": [],
            "ssh_returncode": None,
            "gh_protocol": "https",
            "github_ssh_repos": [],
            "host_exec": "missing",
            "state_db": {
                "exists": True,
                "size_bytes": 10 * 1024 * 1024,
                "free_bytes": 500 * 1024 * 1024,
            },
        }
        data.update(overrides)
        return data

    def _checks_by_id(self, report):
        return {item["id"]: item for item in report["checks"]}

    def _run_probe_script(self, sandbox_home, xdg_data_home, bin_dir, *, check_ssh=False, extra_env=None):
        env = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "HOME": str(sandbox_home),
            "XDG_DATA_HOME": str(xdg_data_home),
            "XDG_CONFIG_HOME": str(sandbox_home / ".config"),
            "LC_ALL": "C",
        }
        if extra_env:
            env.update(extra_env)
        proc = subprocess.run(
            [sys.executable, "-c", ctl.SANDBOX_PROBE, "1" if check_ssh else "0"],
            check=True,
            capture_output=True,
            text=True,
            env=env,
        )
        return json.loads(proc.stdout), proc.stdout

    def test_doctor_all_ok_and_json_contract(self):
        self._set_doctor_permissions(sockets=("wayland",))
        self._clear_running_instances()
        with mock.patch.object(ctl, "run_sandbox_probe", return_value=(self._base_probe_data(), None)) as probe:
            result = self.run_ctl("doctor", "--json", succeeds=True)
        probe.assert_called_once_with("--user", False)
        self.assertNotIn("API_TOKEN", result.stdout)
        self.assertNotIn("never-print-this", result.stdout)
        report = json.loads(result.stdout)
        self.assertTrue(report["ok"])
        self.assertEqual(report["installation"], "user")
        self.assertEqual(report["ref"], REF)
        checks = self._checks_by_id(report)
        self.assertEqual(
            set(checks),
            {
                "app_and_probe",
                "persistent_dirs",
                "provider_broken_links",
                "provider_shadowed",
                "host_exec_shim",
                "ssh_agent",
                "github_remote_protocol",
                "running_build_stale",
                "state_db_size",
            },
        )
        for item in report["checks"]:
            self.assertEqual(set(item), {"id", "level", "message", "fix"})
            self.assertIn(item["level"], {"ok", "info", "warning", "error"})
        self.assertEqual(checks["app_and_probe"]["level"], "ok")
        self.assertEqual(checks["persistent_dirs"]["level"], "ok")
        self.assertEqual(checks["provider_broken_links"]["level"], "ok")
        self.assertEqual(checks["provider_shadowed"]["level"], "ok")
        self.assertEqual(checks["ssh_agent"]["level"], "info")
        self.assertEqual(checks["github_remote_protocol"]["level"], "ok")
        self.assertEqual(checks["running_build_stale"]["level"], "ok")
        self.assertEqual(checks["state_db_size"]["level"], "info")
        self.assertNotIn("VACUUM", result.stdout.upper())

    def test_doctor_warnings_exit_zero_and_human_output(self):
        self._set_doctor_permissions(sockets=("wayland", "ssh-auth"))
        probe_data = self._base_probe_data(
            shadowed=["claude"],
            ssh_returncode=2,
            gh_protocol="https",
            github_ssh_repos=["my-app"],
            state_db={"exists": True, "size_bytes": 500, "free_bytes": 100},
        )
        with mock.patch.object(ctl, "run_sandbox_probe", return_value=(probe_data, None)) as probe:
            json_res = self.run_ctl("doctor", "--json", succeeds=True)
            human_res = self.run_ctl("doctor", succeeds=True)
        self.assertEqual(probe.call_args_list[0].args, ("--user", True))
        report = json.loads(json_res.stdout)
        self.assertTrue(report["ok"])
        checks = self._checks_by_id(report)
        self.assertEqual(checks["provider_shadowed"]["level"], "warning")
        self.assertIn("claude", checks["provider_shadowed"]["message"])
        self.assertEqual(checks["ssh_agent"]["level"], "warning")
        self.assertEqual(checks["github_remote_protocol"]["level"], "warning")
        self.assertIn("may fail", checks["github_remote_protocol"]["message"])
        self.assertIn("my-app", checks["github_remote_protocol"]["message"])
        self.assertIn(
            'git config --global url."https://github.com/".insteadOf "git@github.com:" '
            '&& git config --global --add url."https://github.com/".insteadOf "ssh://git@github.com/"',
            checks["github_remote_protocol"]["fix"],
        )
        self.assertEqual(checks["running_build_stale"]["level"], "warning")
        self.assertEqual(checks["state_db_size"]["level"], "warning")
        self.assertNotIn("VACUUM", json_res.stdout.upper())
        self.assertNotIn("VACUUM", human_res.stdout.upper())
        self.assertIn("[WARN] provider_shadowed:", human_res.stdout)
        self.assertIn("  Fix:", human_res.stdout)

    def test_doctor_errors_exit_one(self):
        self._set_doctor_permissions(persistent=(".t3", ".ssh"))
        self._clear_running_instances()
        probe_data = self._base_probe_data(
            broken_links=[{"dir": "~/.local/bin", "name": "codex", "reason": "broken"}],
        )
        with mock.patch.object(ctl, "run_sandbox_probe", return_value=(probe_data, None)):
            result = self.run_ctl("doctor", "--json", succeeds=False)
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        self.assertFalse(report["ok"])
        checks = self._checks_by_id(report)
        self.assertEqual(checks["persistent_dirs"]["level"], "error")
        self.assertIn(".gemini", checks["persistent_dirs"]["message"])
        self.assertIn("--persist=.gemini", checks["persistent_dirs"]["fix"])
        self.assertEqual(checks["provider_broken_links"]["level"], "error")
        self.assertIn("codex", checks["provider_broken_links"]["message"])

    def test_doctor_app_missing_returns_error_json(self):
        del self.responses[f"info --user --show-ref {APP}"]
        result = self.run_ctl("doctor", "--json", succeeds=False)
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        self.assertFalse(report["ok"])
        self.assertIsNone(report["ref"])
        checks = self._checks_by_id(report)
        self.assertEqual(checks["app_and_probe"]["level"], "error")

    def test_doctor_probe_timeout_and_failure(self):
        self._set_doctor_permissions()
        self._clear_running_instances()
        with mock.patch.object(
            ctl.subprocess,
            "run",
            side_effect=subprocess.TimeoutExpired(cmd=["flatpak"], timeout=15),
        ):
            data, err = ctl.run_sandbox_probe("--user", False)
        self.assertIsNone(data)
        self.assertIn("timed out", err)

        with mock.patch.object(ctl, "run_sandbox_probe", return_value=(None, "Sandbox probe timed out after 15s")):
            result = self.run_ctl("doctor", "--json", succeeds=False)
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        self.assertFalse(report["ok"])
        checks = self._checks_by_id(report)
        self.assertEqual(checks["app_and_probe"]["level"], "error")
        self.assertIn("timed out", checks["app_and_probe"]["message"])
        self.assertIn("persistent_dirs", checks)
        self.assertIn("running_build_stale", checks)

        bad_proc = SimpleNamespace(returncode=1, stdout="", stderr="boom")
        with mock.patch.object(ctl.subprocess, "run", return_value=bad_proc):
            data, err = ctl.run_sandbox_probe("--user", False)
        self.assertIsNone(data)
        self.assertIn("status 1", err)
        self.assertNotIn("boom", err)

        good_proc = SimpleNamespace(returncode=0, stdout='{"broken_links": []}\n', stderr="")
        with mock.patch.object(ctl.subprocess, "run", return_value=good_proc) as run_mock:
            data, err = ctl.run_sandbox_probe("--system", True)
        self.assertEqual(data, {"broken_links": []})
        self.assertIsNone(err)
        argv = run_mock.call_args[0][0]
        self.assertEqual(argv[:4], ["flatpak", "run", "--system", "--command=python3"])
        self.assertEqual(argv[-1], "1")

        for bad_stdout, expected in (
            ("not-json", "invalid JSON"),
            ('["not-a-dict"]', "unexpected output"),
        ):
            with mock.patch.object(
                ctl.subprocess,
                "run",
                return_value=SimpleNamespace(returncode=0, stdout=bad_stdout, stderr=""),
            ):
                data, err = ctl.run_sandbox_probe("--user", False)
            self.assertIsNone(data)
            self.assertIn(expected, err)

    def test_doctor_system_scope(self):
        self._clear_running_instances()
        for key in list(self.responses):
            if " --user " in key:
                self.responses[key.replace(" --user ", " --system ")] = self.responses[key]
        self.responses[f"info --system --show-permissions {REF}"] = (
            "[Context]\n"
            "sockets=ssh-auth;\n"
            "persistent=.t3;.pi;.gemini;.codex;.claude;.ssh;\n"
        )
        probe_data = self._base_probe_data()
        with mock.patch.object(ctl, "run_sandbox_probe", return_value=(probe_data, None)) as probe_mock:
            result = self.run_ctl("--system", "doctor", "--json", succeeds=False)
        self.assertEqual(result.returncode, 1)
        probe_mock.assert_called_once_with("--system", True)
        report = json.loads(result.stdout)
        self.assertEqual(report["installation"], "system")
        checks = self._checks_by_id(report)
        self.assertEqual(checks["persistent_dirs"]["level"], "error")
        self.assertIn("--system", checks["persistent_dirs"]["fix"])

    def test_doctor_ssh_agent_exit_codes(self):
        self._set_doctor_permissions(sockets=("ssh-auth",))
        self._clear_running_instances()
        for code, expected_level in ((0, "ok"), (1, "ok"), (2, "warning")):
            probe_data = self._base_probe_data(ssh_returncode=code)
            with mock.patch.object(ctl, "run_sandbox_probe", return_value=(probe_data, None)):
                res = self.run_ctl("doctor", "--json", succeeds=True)
            checks = self._checks_by_id(json.loads(res.stdout))
            self.assertEqual(checks["ssh_agent"]["level"], expected_level, f"code={code}")

    def test_doctor_refuses_flatpak_info(self):
        present_info = self.root / "flatpak-info"
        present_info.write_text("[Application]\nname=com.t3tools.t3code\n")
        result = self.run_ctl("doctor", succeeds=False, flatpak_info=present_info)
        self.assertIn("outside Flatpak", result.stderr)

    def test_sandbox_probe_symlinks_and_shadowing_false_positive_guard(self):
        sandbox_home = self.root / "sandbox-home"
        xdg_data = self.root / "xdg-data"
        bin_dir = self.root / "probe-bin"
        local_bin = sandbox_home / ".local" / "bin"
        npm_bin = xdg_data / "npm-global" / "bin"
        for d in (sandbox_home, xdg_data, bin_dir, local_bin, npm_bin):
            d.mkdir(parents=True)

        # Valid shared target: npm-global/bin/claude -> ~/.local/bin/claude (NOT shadowed)
        target_claude = xdg_data / "claude-v1"
        target_claude.write_text("#!/bin/sh\n")
        target_claude.chmod(0o755)
        (local_bin / "claude").symlink_to(target_claude)
        (npm_bin / "claude").symlink_to(local_bin / "claude")

        # Hardlink to same inode (NOT shadowed)
        hardlinked = local_bin / "same-inode"
        hardlinked.write_text("#!/bin/sh\n")
        hardlinked.chmod(0o755)
        os.link(hardlinked, npm_bin / "same-inode")

        # Non-executable duplicate (NOT shadowed)
        (local_bin / "disabled-tool").write_text("#!/bin/sh\n")
        (npm_bin / "disabled-tool").write_text("#!/bin/sh\n")
        (npm_bin / "disabled-tool").chmod(0o755)

        # Two different executable copies: shadowed
        (local_bin / "codex").write_text("copy-a")
        (local_bin / "codex").chmod(0o755)
        (npm_bin / "codex").write_text("copy-b")
        (npm_bin / "codex").chmod(0o755)

        # Broken symlink
        (local_bin / "gemini").symlink_to(sandbox_home / "does-not-exist")

        # Circular symlink
        (npm_bin / "pi").symlink_to(npm_bin / "pi-loop")
        (npm_bin / "pi-loop").symlink_to(npm_bin / "pi")

        data, _ = self._run_probe_script(sandbox_home, xdg_data, bin_dir, check_ssh=False)
        self.assertEqual(data["shadowed"], ["codex"])
        broken_by_name = {item["name"]: item for item in data["broken_links"]}
        self.assertEqual(broken_by_name["gemini"]["reason"], "broken")
        self.assertEqual(broken_by_name["pi"]["reason"], "circular")
        self.assertEqual(broken_by_name["pi-loop"]["reason"], "circular")
        self.assertNotIn("claude", data["shadowed"])
        self.assertNotIn("same-inode", data["shadowed"])
        self.assertNotIn("disabled-tool", data["shadowed"])

    def test_sandbox_probe_ssh_add_never_leaks_key_comments(self):
        sandbox_home = self.root / "sandbox-ssh"
        xdg_data = sandbox_home / "data"
        bin_dir = sandbox_home / "bin"
        for d in (sandbox_home, xdg_data, bin_dir):
            d.mkdir(parents=True)

        ssh_add = bin_dir / "ssh-add"
        for code in (0, 1, 2):
            ssh_add.write_text(
                f"#!{sys.executable}\n"
                "import sys\n"
                "sys.stdout.write('256 SHA256:abc secret-comment@corp.example (ED25519)\\n')\n"
                "sys.stderr.write('secret-stderr-comment@corp.example\\n')\n"
                f"sys.exit({code})\n"
            )
            ssh_add.chmod(0o755)
            data, raw = self._run_probe_script(sandbox_home, xdg_data, bin_dir, check_ssh=True)
            self.assertEqual(data["ssh_returncode"], code)
            self.assertNotIn("secret-comment@corp.example", raw)
            self.assertNotIn("secret-stderr-comment@corp.example", raw)
            self.assertNotIn("SHA256:abc", raw)

    def test_sandbox_probe_github_remote_protocol_and_insteadof_guard(self):
        sandbox_home = self.root / "sandbox-git"
        xdg_data = sandbox_home / "data"
        xdg_config = sandbox_home / ".config"
        bin_dir = sandbox_home / "bin"
        projects = sandbox_home / ".t3" / "projects"
        for d in (sandbox_home, xdg_data, xdg_config, bin_dir, projects):
            d.mkdir(parents=True)

        gh_shim = bin_dir / "gh"
        gh_shim.write_text("#!/bin/sh\necho https\n")
        gh_shim.chmod(0o755)

        def make_repo(name, origin_url, extra_config=None):
            repo = projects / name
            repo.mkdir()
            git_env = {**os.environ, "HOME": str(sandbox_home), "XDG_CONFIG_HOME": str(xdg_config)}
            subprocess.run(["git", "init", "-q", str(repo)], check=True, env=git_env)
            subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", origin_url], check=True, env=git_env)
            if extra_config:
                for key, val in extra_config:
                    subprocess.run(["git", "-C", str(repo), "config", key, val], check=True, env=git_env)

        make_repo("scp-ssh-repo", "git@github.com:owner/scp-ssh-repo.git")
        make_repo("scheme-ssh-repo", "ssh://git@github.com/owner/scheme-ssh-repo.git")
        make_repo(
            "rewritten-repo",
            "git@github.com:owner/rewritten-repo.git",
            extra_config=[('url.https://github.com/.insteadOf', 'git@github.com:')],
        )
        make_repo("cred-https-repo", "https://user:super-secret-pat@github.com/owner/cred-https-repo.git")
        make_repo("gitlab-ssh-repo", "git@gitlab.com:owner/gitlab-ssh-repo.git")

        data, raw = self._run_probe_script(sandbox_home, xdg_data, bin_dir, check_ssh=False)
        self.assertEqual(data["gh_protocol"], "https")
        self.assertEqual(data["github_ssh_repos"], ["scheme-ssh-repo", "scp-ssh-repo"])
        self.assertNotIn("rewritten-repo", data["github_ssh_repos"])
        self.assertNotIn("super-secret-pat", raw)

    def test_doctor_reports_host_exec_states(self):
        probe = {"__name__": "probe"}
        exec(ctl.SANDBOX_PROBE, probe)
        packaged = self.root / "packaged-host-exec"
        packaged.write_text("new\n")
        other = self.root / "other-host-exec"
        other.write_text("other\n")
        self._set_doctor_permissions()
        self._clear_running_instances()
        cases = (
            ("missing", "info", None, False),
            ("different", "warning", lambda p: p.write_text("old\n"), True),
            ("copied", "warning", lambda p: p.write_text("new\n"), True),
            ("broken_link", "warning", lambda p: p.symlink_to(self.root / "nonexistent"), False),
            ("foreign_link", "warning", lambda p: p.symlink_to(other), False),
            ("linked", "ok", lambda p: p.symlink_to(packaged), False),
        )
        for state, level, setup, expects_replace in cases:
            with self.subTest(state=state):
                installed = self.root / f"installed-host-exec-{state}"
                if setup is not None:
                    setup(installed)
                self.assertEqual(probe["host_exec_state"](installed, packaged), state)
                data = self._base_probe_data(host_exec=state)
                with mock.patch.object(ctl, "run_sandbox_probe", return_value=(data, None)):
                    result = self.run_ctl("doctor", "--json", succeeds=True)
                check = self._checks_by_id(json.loads(result.stdout))["host_exec_shim"]
                self.assertEqual(check["level"], level)
                self.assertEqual("--replace" in (check["fix"] or ""), expects_replace)

    def test_sandbox_probe_state_db_size(self):
        sandbox_home = self.root / "sandbox-db"
        xdg_data = sandbox_home / "data"
        bin_dir = sandbox_home / "bin"
        db_file = sandbox_home / ".t3" / "userdata" / "statev2.sqlite"
        for d in (sandbox_home, xdg_data, bin_dir, db_file.parent):
            d.mkdir(parents=True)

        data_missing, _ = self._run_probe_script(sandbox_home, xdg_data, bin_dir)
        self.assertFalse(data_missing["state_db"]["exists"])

        db_file.write_bytes(b"x" * 4096)
        data_present, _ = self._run_probe_script(sandbox_home, xdg_data, bin_dir)
        self.assertTrue(data_present["state_db"]["exists"])
        self.assertEqual(data_present["state_db"]["size_bytes"], 4096)
        self.assertIsInstance(data_present["state_db"]["free_bytes"], int)
        self.assertGreaterEqual(data_present["state_db"]["free_bytes"], 0)

        # Simulate os.statvfs raising OSError inside the probe.
        ns = {}
        exec(ctl.SANDBOX_PROBE, ns)
        stdout = io.StringIO()
        probe_env = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "HOME": str(sandbox_home),
            "XDG_DATA_HOME": str(xdg_data),
            "XDG_CONFIG_HOME": str(sandbox_home / ".config"),
            "LC_ALL": "C",
        }
        with (
            mock.patch.dict(os.environ, probe_env, clear=True),
            mock.patch.object(sys, "argv", ["probe", "0"]),
            mock.patch.object(os, "statvfs", side_effect=OSError("statvfs unsupported")),
            contextlib.redirect_stdout(stdout),
        ):
            ns["main"]()
        data_statvfs_err = json.loads(stdout.getvalue())
        self.assertEqual(
            data_statvfs_err["state_db"],
            {"exists": True, "size_bytes": 4096, "free_bytes": None},
        )

    def test_doctor_state_db_missing_and_unknown_free_space(self):
        self._set_doctor_permissions()
        self._clear_running_instances()
        for state_db, expected_snippet in (
            ({"exists": False, "size_bytes": 0, "free_bytes": None}, "does not exist yet"),
            ({"exists": True, "size_bytes": 4096, "free_bytes": None}, "4.0 KiB"),
        ):
            with self.subTest(state_db=state_db):
                probe_data = self._base_probe_data(state_db=state_db)
                with mock.patch.object(ctl, "run_sandbox_probe", return_value=(probe_data, None)):
                    res = self.run_ctl("doctor", "--json", succeeds=True)
                check = self._checks_by_id(json.loads(res.stdout))["state_db_size"]
                self.assertEqual(check["level"], "info")
                self.assertIn(expected_snippet, check["message"])
                self.assertNotIn("free", check["message"])

    def test_check_persistent_dirs_normalizes_paths(self):
        status_data = {
            "next_launch_defaults": {
                "persistent": [
                    "./.t3/",
                    "./.agents/",
                    ".pi/",
                    ".gemini",
                    "./.codex",
                    ".claude",
                    ".ssh",
                    "./.local/bin/",
                ]
            }
        }
        check = ctl.check_persistent_dirs("--user", status_data)
        self.assertEqual(check["level"], "ok")

    def test_sandbox_probe_flatpak_id_local_bin_persistence_guard(self):
        sandbox_home = self.root / "sandbox-flatpak-id"
        xdg_data = self.root / "xdg-data-flatpak-id"
        bin_dir = self.root / "probe-bin-flatpak-id"
        local_bin = sandbox_home / ".local" / "bin"
        npm_bin = xdg_data / "npm-global" / "bin"
        persisted = sandbox_home / ".var" / "app" / APP / ".local" / "bin"
        for d in (sandbox_home, xdg_data, bin_dir, local_bin, npm_bin, persisted.parent):
            d.mkdir(parents=True)

        (local_bin / "codex").write_text("local-copy")
        (local_bin / "codex").chmod(0o755)
        (local_bin / "broken").symlink_to(sandbox_home / "missing-target")
        (npm_bin / "codex").write_text("npm-copy")
        (npm_bin / "codex").chmod(0o755)

        # Persisted (--persist=.local/bin): samefile is True, so ~/.local/bin is scanned.
        persisted.symlink_to(local_bin)
        data_persisted, _ = self._run_probe_script(
            sandbox_home, xdg_data, bin_dir, extra_env={"FLATPAK_ID": APP}
        )
        self.assertEqual(data_persisted["shadowed"], ["codex"])
        self.assertEqual(
            [item["name"] for item in data_persisted["broken_links"]],
            ["broken"],
        )

        # Non-persisted (--filesystem=home): samefile is False, so host ~/.local/bin is skipped.
        persisted.unlink()
        persisted.mkdir()
        data_home_override, _ = self._run_probe_script(
            sandbox_home, xdg_data, bin_dir, extra_env={"FLATPAK_ID": APP}
        )
        self.assertEqual(data_home_override["shadowed"], [])
        self.assertEqual(data_home_override["broken_links"], [])

    def test_sandbox_probe_is_github_ssh_url_edge_cases(self):
        ns = {}
        exec(ctl.SANDBOX_PROBE, ns)
        is_github_ssh_url = ns["is_github_ssh_url"]
        for url, expected in (
            ("git@github.com:owner/repo.git", True),
            ("  GIT@GITHUB.COM:Owner/Repo.git\n", True),
            ("ssh://git@github.com/owner/repo.git", True),
            ("ssh://git@github.com:22/owner/repo.git", True),
            ("ssh://github.com/owner/repo.git", True),
            ("https://github.com/owner/repo.git", False),
            ("git@github.com.evil.example:owner/repo.git", False),
            ("ssh://git@github.com.evil.example/owner/repo.git", False),
            ("ssh://git@notgithub.com/owner/repo.git", False),
            ("git@gitlab.com:owner/repo.git", False),
            ("", False),
        ):
            with self.subTest(url=url):
                self.assertEqual(is_github_ssh_url(url), expected)


if __name__ == "__main__":
    unittest.main()
