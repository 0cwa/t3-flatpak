"""Regression checks for the GitHub Pages unsigned artifact handoff contract."""

import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/check-pages-artifact-contract.py"
WORKFLOW = ROOT / ".github/workflows/pages-flatpak-repo.yml"

SPEC = importlib.util.spec_from_file_location("pages_contract", SCRIPT)
CONTRACT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CONTRACT)


class PagesArtifactContractTests(unittest.TestCase):
    def setUp(self):
        self.live_workflow = WORKFLOW.read_text(encoding="utf-8")

    def test_live_workflow_passes_contract_and_cli(self):
        CONTRACT.check_workflow(self.live_workflow)
        result = subprocess.run(
            [sys.executable, str(SCRIPT)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("OK", result.stdout)

    def test_rejects_second_commit_check_after_signing(self):
        site_check = '          test "$(ostree rev-parse --repo=site/repo "$expected_ref")" = "$validated_commit"\n'
        sign_marker = "          flatpak build-sign \\\n"
        self.assertIn(site_check, self.live_workflow)
        self.assertIn(sign_marker, self.live_workflow)

        # Move the second `= "$validated_commit"` check after `flatpak build-sign`,
        # leaving the first check before signing.
        tampered = self.live_workflow.replace(site_check, "", 1)
        after_sign = "          ostree fsck --repo=site/repo --all\n"
        tampered = tampered.replace(after_sign, site_check + after_sign, 1)

        with self.assertRaisesRegex(AssertionError, "before signing"):
            CONTRACT.check_workflow(tampered)

    def test_rejects_missing_commit_validation_or_wildcard_download(self):
        missing_source_check = self.live_workflow.replace(
            'test "$(ostree rev-parse --repo="$source_repo" "$expected_ref")" = "$validated_commit"',
            "true",
            1,
        )
        with self.assertRaisesRegex(AssertionError, "consumer: missing"):
            CONTRACT.check_workflow(missing_source_check)

        missing_site_check = self.live_workflow.replace(
            'test "$(ostree rev-parse --repo=site/repo "$expected_ref")" = "$validated_commit"',
            "true",
            1,
        )
        with self.assertRaisesRegex(AssertionError, "consumer: missing"):
            CONTRACT.check_workflow(missing_site_check)

        wildcard_download = self.live_workflow.replace(
            "          path: inputs/t3code-ostree-x86_64\n",
            "          path: inputs/t3code-ostree-x86_64\n          pattern: t3code-ostree-*\n",
            1,
        )
        with self.assertRaisesRegex(AssertionError, "wildcard"):
            CONTRACT.check_workflow(wildcard_download)

    def test_rejects_archiving_before_installed_gate(self):
        gate = CONTRACT.step(self.live_workflow, "Check installed repository bundle")
        archive = CONTRACT.step(self.live_workflow, "Archive validated architecture repository")
        swapped = self.live_workflow.replace(gate + "\n" + archive, archive + "\n" + gate, 1)
        if swapped == self.live_workflow:
            swapped = self.live_workflow.replace(gate + archive, archive + gate, 1)
        self.assertNotEqual(swapped, self.live_workflow)
        with self.assertRaises(AssertionError):
            CONTRACT.check_workflow(swapped)


if __name__ == "__main__":
    unittest.main()
