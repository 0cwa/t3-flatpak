"""Check live-module discovery, integration contracts, and atomic asar rewrites."""

import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("preview_patch", ROOT / "scripts/patch-preview-browser.py")
PATCH = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PATCH)

def write_archive(path, modules):
    header = {"files": {}}
    payload = bytearray()
    for name, source in modules.items():
        data = source.encode() if isinstance(source, str) else source
        files = header["files"]
        parts = name.split("/")
        for part in parts[:-1]:
            files = files.setdefault(part, {"files": {}})["files"]
        files[parts[-1]] = {"offset": str(len(payload)), "size": len(data)}
        payload.extend(data)
    encoded = json.dumps(header).encode()
    padding = b"\0" * (-(4 + len(encoded)) % 4)
    size = 4 + len(encoded) + len(padding)
    path.write_bytes(struct.pack("<4I", 4, size + 4, size, len(encoded)) + encoded + padding + payload)


def integration_modules(suffix="new", symbol="901"):
    """Small contract fixtures with regenerated filenames and symbol numbers."""
    server = PATCH.MODULE_ROOT + f"server-{suffix}.mjs"
    runtime = PATCH.MODULE_ROOT + f"runtime-{suffix}.mjs"
    server_source = "\n".join([
        f'import {{ evaluatePullRequestWatch }} from "./runtime-{suffix}.mjs";',
        "const runServer = null; export { runServer };",
        *(before for before, _ in PATCH.REPLACEMENTS),
        f'spawner.spawn(make${symbol}(input.executable, [\n\t\t"--headless=new",',
    ])
    runtime_source = "\n".join([
        "function evaluatePullRequestWatch() {}",
        "const makeDeviceHubOperations = () => {};",
        "const noticeKind = command.notification?.source.kind;",
        "const SCREENSHOT_TIMEOUT = seconds$8(20);",
        PATCH.PR_WATCH_GOAL_BEFORE, PATCH.PR_WATCH_GOAL_GATE_BEFORE,
        *(before[0] if isinstance(before, tuple) else before for before, _ in PATCH.PR_WATCH_COMPLETION_REPLACEMENTS),
        PATCH.ANDROID_HUB_SPAWN_BEFORE, PATCH.ANDROID_SHUTDOWN_BEFORE,
        json.dumps(PATCH.ANDROID_MISSING_SDK_BEFORE),
    ])
    modules = {
        PATCH.ENTRYPOINT: 'await import("./cli.mjs");',
        PATCH.MODULE_ROOT + "cli.mjs": f'export {{ runServer }} from "./server-{suffix}.mjs"; import "./local-cli.mjs";',
        server: server_source,
        runtime: runtime_source,
        # The CLI imports a second runtime. The live server does not use it.
        PATCH.MODULE_ROOT + "local-cli.mjs": runtime_source,
        # Unreferenced chunks must not be selected just because anchors match.
        PATCH.MODULE_ROOT + "unused-server.mjs": server_source,
        PATCH.MODULE_ROOT + "unused-runtime.mjs": runtime_source,
    }
    return modules, server, runtime


class PreviewPatchTests(unittest.TestCase):
    def test_android_hub_patch_rejects_moved_or_duplicated_sites(self):
        sites = (PATCH.ANDROID_HUB_SPAWN_BEFORE, PATCH.ANDROID_SHUTDOWN_BEFORE)
        source = "\n".join((*sites, json.dumps(PATCH.ANDROID_MISSING_SDK_BEFORE), "const SCREENSHOT_TIMEOUT = seconds(20);"))
        result = PATCH.patch_android_device_operations(source)
        self.assertIn(PATCH.ANDROID_HUB_SPAWN_AFTER, result)
        self.assertIn(PATCH.ANDROID_SHUTDOWN_AFTER, result)
        for site in sites:
            with self.subTest(site=site):
                with self.assertRaisesRegex(ValueError, "exactly one reviewed hub site"):
                    PATCH.patch_android_device_operations(source.replace(site, "changed upstream"))
                with self.assertRaisesRegex(ValueError, "exactly one reviewed hub site"):
                    PATCH.patch_android_device_operations(source + site)

    def test_android_node_arguments_preserve_platform_preloads_and_shutdown_timeout(self):
        for suffix in ("", "$8"):
            with self.subTest(suffix=suffix):
                source = "\n".join((
                    PATCH.ANDROID_NODE_ARGS_BEFORE,
                    f"const ANDROID_SHUTDOWN_TIMEOUT = seconds{suffix}(45);",
                    'hubJson(request, HubActionResult, "shutdown", ANDROID_SHUTDOWN_TIMEOUT).pipe(catch_((cause) => emulatorExited(cause)))',
                    json.dumps(PATCH.ANDROID_MISSING_SDK_BEFORE_013),
                    f"const SCREENSHOT_TIMEOUT = seconds{suffix}(20);",
                ))
                result = PATCH.patch_android_device_operations(source)
                self.assertIn(PATCH.ANDROID_NODE_ARGS_AFTER, result)
                self.assertIn('platform === "linux" ? ["--import", "/app/lib/t3-android/device-hub.mjs", entryPath]', result)
                self.assertIn('platform === "win32" ? [\n\t"--import",\n\t`data:text/javascript,${encodeURIComponent(WINDOWS_EMULATOR_PRELOAD)}`,\n\tentryPath', result)
                self.assertIn(': [entryPath];', result)
                self.assertIn(f"const ANDROID_SHUTDOWN_TIMEOUT = seconds{suffix}(45);", result)
                self.assertEqual(result.count("ANDROID_SHUTDOWN_TIMEOUT).pipe"), 1)

        base_source = "\n".join((
            PATCH.ANDROID_NODE_ARGS_BEFORE,
            "const ANDROID_SHUTDOWN_TIMEOUT = seconds$8(45);",
            'hubJson(request, HubActionResult, "shutdown", ANDROID_SHUTDOWN_TIMEOUT).pipe(catch_((cause) => emulatorExited(cause)))',
            json.dumps(PATCH.ANDROID_MISSING_SDK_BEFORE_013),
            "const SCREENSHOT_TIMEOUT = seconds$8(20);",
        ))
        for invalid in (base_source.replace(PATCH.ANDROID_NODE_ARGS_BEFORE, "changed helper"),
                        base_source + PATCH.ANDROID_NODE_ARGS_BEFORE,
                        base_source.replace("const ANDROID_SHUTDOWN_TIMEOUT = seconds$8(45);", ""),
                        base_source.replace("const ANDROID_SHUTDOWN_TIMEOUT = seconds$8(45);", "const ANDROID_SHUTDOWN_TIMEOUT = seconds$9(45);"),
                        base_source.replace("ANDROID_SHUTDOWN_TIMEOUT).pipe(catch_((cause) => emulatorExited(cause)))", "")):
            with self.subTest(invalid=invalid[-80:]):
                with self.assertRaisesRegex(ValueError, "exactly one reviewed hub site / missing-SDK reason"):
                    PATCH.patch_android_device_operations(invalid)

    def test_pr_watch_completion_supports_v013_and_v014_owed_expressions(self):
        for variant_name, owed_line in (
            ("v0.1.13", PATCH.PR_WATCH_OWED_BEFORE_013),
            ("v0.1.14", PATCH.PR_WATCH_OWED_BEFORE_014),
        ):
            with self.subTest(variant=variant_name):
                modules, server, runtime = integration_modules()
                modules[runtime] = modules[runtime].replace(PATCH.PR_WATCH_OWED_BEFORE_013, owed_line)
                with tempfile.TemporaryDirectory() as directory:
                    archive = Path(directory) / "app.asar"
                    write_archive(archive, modules)
                    PATCH.patch_archive(archive)
                    updated = PATCH.read_archive_modules(archive)
                    self.assertNotIn(owed_line.strip(), updated[runtime])
                    self.assertIn(PATCH.PR_WATCH_COMPLETION_REPLACEMENTS[0][1], updated[runtime])
                    self.assertIn(PATCH.PR_WATCH_COMPLETION_REPLACEMENTS[1][1], updated[runtime])

        base_completion = "\n".join(
            before[0] if isinstance(before, tuple) else before
            for before, _ in PATCH.PR_WATCH_COMPLETION_REPLACEMENTS
        )
        for invalid in (
            base_completion.replace(PATCH.PR_WATCH_OWED_BEFORE_013, ""),
            base_completion + "\n" + PATCH.PR_WATCH_OWED_BEFORE_014,
            base_completion.replace(PATCH.PR_WATCH_OWED_BEFORE_013, "// " + PATCH.PR_WATCH_OWED_BEFORE_014),
        ):
            with self.subTest(invalid=invalid[-80:]):
                with self.assertRaisesRegex(ValueError, "exactly one reviewed completion site"):
                    PATCH.patch_pr_watch_completion(invalid)

    def test_pr_watch_goal_delivery_preserves_routing_guards(self):
        source = PATCH.PR_WATCH_GOAL_BEFORE + "\n" + PATCH.PR_WATCH_GOAL_GATE_BEFORE
        result = PATCH.patch_pr_watch_delivery(source)
        self.assertIn(PATCH.PR_WATCH_GOAL_AFTER, result)
        self.assertIn(PATCH.PR_WATCH_GOAL_GATE_AFTER, result)
        for site in (PATCH.PR_WATCH_GOAL_BEFORE, PATCH.PR_WATCH_GOAL_GATE_BEFORE):
            with self.subTest(site=site):
                with self.assertRaisesRegex(ValueError, "exactly one reviewed routing site"):
                    PATCH.patch_pr_watch_delivery(source.replace(site, "changed upstream"))
                with self.assertRaisesRegex(ValueError, "exactly one reviewed routing site"):
                    PATCH.patch_pr_watch_delivery(source + site)

    def test_renamed_chunks_and_renumbered_symbols_preserve_integration(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "app.asar"
            for suffix, symbol in (("first", "901"), ("renamed", "2076")):
                modules, server, runtime = integration_modules(suffix, symbol)
                # An unrelated implementation change must not create a version lock.
                modules[server] += "\nconst unrelatedNewFeature = true;\n"
                write_archive(archive, modules)
                resolved = PATCH.resolve_archive(archive)
                self.assertEqual((resolved["server"], resolved["runtime"]), (server, runtime))
                PATCH.patch_archive(archive)
                updated = PATCH.read_archive_modules(archive)
                # The installed-package checks resolve this already-patched
                # archive before runtime instrumentation. Keep that boundary
                # covered alongside the original build-time resolution.
                installed = PATCH.resolve_archive(archive)
                self.assertEqual((installed["server"], installed["runtime"]), (server, runtime))
                self.assertIn(f'spawner.spawn(make${symbol}("{PATCH.HELPER}",', updated[server])
                self.assertIn("const unrelatedNewFeature = true;", updated[server])
                self.assertIn("seconds$8(45)", updated[runtime])
                self.assertIn(PATCH.ANDROID_HUB_SPAWN_AFTER, updated[runtime])
                self.assertIn(PATCH.ANDROID_MISSING_SDK_AFTER, updated[runtime])
                self.assertIn(PATCH.PR_WATCH_COMPLETION_REPLACEMENTS[0][1], updated[runtime])
                self.assertIn(PATCH.PR_WATCH_GOAL_AFTER, updated[runtime])
                for filename in modules.keys() - {server, runtime}:
                    self.assertEqual(updated[filename], modules[filename])

    def test_changed_contracts_leave_the_entire_archive_untouched(self):
        modules, server, runtime = integration_modules()
        cases = (
            (server, PATCH.REPLACEMENTS[0][0], 'const loadPlaywright = () => require("different-library");'),
            (server, 'input.executable, [\n\t\t"--headless=new",', 'input.otherExecutable, [\n\t\t"--headless=new",'),
            (runtime, PATCH.PR_WATCH_COMPLETION_REPLACEMENTS[0][0], "changed completion behavior"),
            (runtime, PATCH.PR_WATCH_GOAL_GATE_BEFORE, "changed delivery behavior"),
            (runtime, PATCH.ANDROID_HUB_SPAWN_BEFORE, "changed device hub arguments"),
            (runtime, "const SCREENSHOT_TIMEOUT = seconds$8(20);", "const SCREENSHOT_TIMEOUT = otherDuration(20);"),
            (server, PATCH.REPLACEMENTS[0][0], "/* " + PATCH.REPLACEMENTS[0][0] + " */"),
            (runtime, PATCH.PR_WATCH_GOAL_GATE_BEFORE, "`" + PATCH.PR_WATCH_GOAL_GATE_BEFORE + "`"),
        )
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "app.asar"
            for filename, before, after in cases:
                with self.subTest(site=before):
                    changed = {**modules, filename: modules[filename].replace(before, after)}
                    write_archive(archive, changed)
                    original = archive.read_bytes()
                    with self.assertRaises(ValueError):
                        PATCH.patch_archive(archive)
                    self.assertEqual(archive.read_bytes(), original)

    def test_missing_and_ambiguous_live_modules_are_rejected_atomically(self):
        modules, server, runtime = integration_modules()
        cases = []
        cases.append({key: value for key, value in modules.items() if key != PATCH.ENTRYPOINT})
        cases.append({**modules, PATCH.ENTRYPOINT: 'await import("./missing.mjs");'})
        cases.append({**modules, PATCH.ENTRYPOINT: modules[PATCH.ENTRYPOINT] + '\nimport "./unused-server.mjs";'})
        cases.append({**modules, server: modules[server] + '\nimport "./unused-runtime.mjs";'})
        cases.append({**modules, server: modules[server] + '\n' + PATCH.REPLACEMENTS[0][0]})
        cases.append({**modules, runtime: modules[runtime] + '\n' + PATCH.PR_WATCH_GOAL_GATE_BEFORE})
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "app.asar"
            for index, changed in enumerate(cases):
                with self.subTest(case=index):
                    write_archive(archive, changed)
                    original = archive.read_bytes()
                    with self.assertRaises(ValueError):
                        PATCH.patch_archive(archive)
                    self.assertEqual(archive.read_bytes(), original)

    def test_import_graph_ignores_non_code_and_nonliteral_imports(self):
        source = r'''#!/usr/bin/env node
import { fromSomething as renamed } from "./static.mjs";
import { renamed as from } from "./named-from.mjs";
export * as from from "./namespace.mjs";
import "./side-effect.mjs";
export { run } from "./reexport.mjs";
const actual = await import("./dynamic.mjs");
// import("./comment.mjs")
/* import "./block-comment.mjs"; */
const quote = 'import("./quoted.mjs")';
const regex = /import\("\.\/regex.mjs"\)/;
const template = `import("./template.mjs") ${`nested ${"import('./nested.mjs')"}`}`;
const computed = import("./computed-" + suffix);
const computedTemplate = import(`./computed-${suffix}.mjs`);
const stringDivision = "return" / 2;
const propertyDivision = object.return / 2;
export function documentation() { return "from ./description.mjs"; }
'''
        self.assertEqual(PATCH.module_imports(source), {
            "./static.mjs", "./named-from.mjs", "./namespace.mjs", "./side-effect.mjs",
            "./reexport.mjs", "./dynamic.mjs",
        })

    def test_an_additional_live_browser_boundary_is_rejected(self):
        modules, server, _ = integration_modules()
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "app.asar"
            for addition in ('const secondLoader = require("playwright");',
                             'const secondLaunch = ["--headless"];'):
                with self.subTest(addition=addition):
                    changed = {
                        **modules,
                        server: modules[server] + '\nimport "./new-browser.mjs";',
                        PATCH.MODULE_ROOT + "new-browser.mjs": addition,
                    }
                    write_archive(archive, changed)
                    original = archive.read_bytes()
                    with self.assertRaisesRegex(ValueError, "boundary in the live server"):
                        PATCH.patch_archive(archive)
                    self.assertEqual(archive.read_bytes(), original)

    def test_graph_rejects_missing_or_escaping_relative_imports(self):
        for source in ('import "./missing.mjs";', 'import "../../../outside.mjs";'):
            with self.subTest(source=source):
                with self.assertRaises(ValueError):
                    PATCH.active_module_paths({PATCH.ENTRYPOINT: source})

    def test_both_launch_paths_and_file_transfers_are_required(self):
        spawn = 'spawner.spawn(make$7(input.executable, [\n\t\t"--headless=new",'
        source = "#!/usr/bin/env node\n" + spawn + "\n" + "\n".join(
            before for before, _ in PATCH.REPLACEMENTS
        )
        result = PATCH.patch_server(source)
        self.assertTrue(result.startswith("#!/usr/bin/env node\nimport "))
        for _, replacement in PATCH.REPLACEMENTS:
            self.assertIn(replacement, result)
        self.assertIn(f'spawner.spawn(make$7("{PATCH.HELPER}",', result)
        for before in [spawn, *(before for before, _ in PATCH.REPLACEMENTS)]:
            with self.subTest(site=before):
                with self.assertRaises(ValueError):
                    PATCH.patch_server(source.replace(before, "changed upstream"))
                with self.assertRaises(ValueError):
                    PATCH.patch_server(source + before)

    def test_installed_resolver_rejects_partial_already_patched_server(self):
        modules, server, _ = integration_modules()
        modules[server] = PATCH.patch_server(modules[server])
        patched_server = modules[server]
        # Model an archive whose spawn rewrite survived but one required
        # isolation/transfer rewrite is missing.
        modules[server] = modules[server].replace(PATCH.REPLACEMENTS[0][1], PATCH.REPLACEMENTS[0][0])
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "app.asar"
            write_archive(archive, modules)
            with self.assertRaisesRegex(ValueError, "Installed preview patch is incomplete"):
                PATCH.resolve_archive(archive)

            # Comments cannot stand in for a missing shipped rewrite or adapter import.
            modules[server] = patched_server.replace(
                PATCH.REPLACEMENTS[2][1], "/* " + PATCH.REPLACEMENTS[2][1] + " */"
            ).replace(
                'import { isolatedPlaywright, stageUploads, saveDownload } '
                'from "/app/lib/t3-preview/adapter.mjs";\n',
                "// import { isolatedPlaywright, stageUploads, saveDownload } "
                'from "/app/lib/t3-preview/adapter.mjs";\n'
            )
            write_archive(archive, modules)
            with self.assertRaisesRegex(ValueError, "Installed preview patch is incomplete"):
                PATCH.resolve_archive(archive)

    def test_unpatched_server_still_resolves_for_build_patch(self):
        modules, server, runtime = integration_modules()
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "app.asar"
            write_archive(archive, modules)
            self.assertEqual(PATCH.resolve_archive(archive)["server"], server)
            self.assertTrue(PATCH.patch_server(modules[server]).startswith("import "))

    def test_missing_sdk_reason_is_replaced_once_with_packaged_commands(self):
        source = "\n".join(
            [PATCH.ANDROID_HUB_SPAWN_BEFORE, PATCH.ANDROID_SHUTDOWN_BEFORE,
             json.dumps(PATCH.ANDROID_MISSING_SDK_BEFORE), "const SCREENSHOT_TIMEOUT = seconds(20);"]
        )
        result = PATCH.patch_android_device_operations(source)
        self.assertNotIn(PATCH.ANDROID_MISSING_SDK_BEFORE, result)
        self.assertIn(PATCH.ANDROID_MISSING_SDK_AFTER, result)
        self.assertIn("t3code-android-diagnostics", result)
        self.assertIn("t3code-android-setup", result)
        with self.assertRaisesRegex(ValueError, "missing-SDK reason"):
            PATCH.patch_android_device_operations(source.replace(PATCH.ANDROID_MISSING_SDK_BEFORE, "changed upstream"))
        with self.assertRaisesRegex(ValueError, "missing-SDK reason"):
            PATCH.patch_android_device_operations(source + json.dumps(PATCH.ANDROID_MISSING_SDK_BEFORE))

    def test_archive_rewrite_preserves_other_files_and_updates_integrity(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "app.asar"
            header = {"files": {
                "first": {"size": 3, "offset": "0", "integrity": {"blockSize": 2}},
                "second": {"size": 4, "offset": "3"},
                "unpacked": {"size": 99, "unpacked": True},
            }}
            encoded = json.dumps(header).encode()
            padding = b"\0" * (-(4 + len(encoded)) % 4)
            size = 4 + len(encoded) + len(padding)
            archive.write_bytes(struct.pack("<4I", 4, size + 4, size, len(encoded)) + encoded + padding + b"oldkeep")
            PATCH.rewrite_archive(archive, {"first": b"replacement"})
            with archive.open("rb") as stream:
                updated, payload = PATCH.read_header(stream)
                files = updated["files"]
                self.assertEqual(files["first"]["size"], 11)
                self.assertEqual(files["second"]["offset"], "11")
                self.assertEqual(files["first"]["integrity"]["hash"], hashlib.sha256(b"replacement").hexdigest())
                self.assertEqual(len(files["first"]["integrity"]["blocks"]), 6)
                self.assertEqual(files["unpacked"], header["files"]["unpacked"])
                stream.seek(payload)
                self.assertEqual(stream.read(), b"replacementkeep")
            unchanged = archive.read_bytes()
            with self.assertRaises(ValueError):
                PATCH.patch_archive(archive)
            self.assertEqual(archive.read_bytes(), unchanged)

    def test_patch_archive_aggregates_and_prefixes_all_subsystem_failures(self):
        modules, server, runtime = integration_modules()
        modules[server] = modules[server].replace(PATCH.REPLACEMENTS[2][0], "changed preview")
        modules[runtime] = (
            modules[runtime]
            .replace(PATCH.PR_WATCH_COMPLETION_REPLACEMENTS[0][0], "changed pr watch")
            .replace(PATCH.ANDROID_HUB_SPAWN_BEFORE, "changed android")
        )
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "app.asar"
            write_archive(archive, modules)
            original = archive.read_bytes()
            with self.assertRaises(ValueError) as caught:
                PATCH.patch_archive(archive)
            message = str(caught.exception)
            self.assertIn("Preview:", message)
            self.assertIn("PR watch:", message)
            self.assertIn("Android:", message)
            self.assertEqual(archive.read_bytes(), original)

            cli = subprocess.run(
                [sys.executable, str(ROOT / "scripts/patch-preview-browser.py"), "--check", str(archive)],
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(cli.returncode, 0)
            self.assertNotIn("Preview isolation patch failed:", cli.stderr)
            self.assertIn("Preview:", cli.stderr)
            self.assertIn("PR watch:", cli.stderr)
            self.assertIn("Android:", cli.stderr)
            self.assertEqual(archive.read_bytes(), original)

    def test_check_flag_validates_without_modifying_archive(self):
        modules, server, runtime = integration_modules()
        modules[runtime] = modules[runtime].replace(PATCH.PR_WATCH_OWED_BEFORE_013, PATCH.PR_WATCH_OWED_BEFORE_014)
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "app.asar"
            write_archive(archive, modules)
            original = archive.read_bytes()
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts/patch-preview-browser.py"), "--check", str(archive)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(archive.read_bytes(), original)

    def test_rewrite_desktop_name_updates_integrity_and_rejects_bad_counts(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "app.asar"
            main_js = b'app.setDesktopName("com.t3tools.T3Code.desktop");\n'
            other_js = b"console.log('keep');\n"
            header = {"files": {
                "apps": {"files": {"desktop": {"files": {
                    "main.cjs": {"size": len(main_js), "offset": "0", "integrity": {"blockSize": 16}},
                    "other.cjs": {"size": len(other_js), "offset": str(len(main_js))},
                }}}}
            }}
            encoded = json.dumps(header).encode()
            padding = b"\0" * (-(4 + len(encoded)) % 4)
            size = 4 + len(encoded) + len(padding)
            archive.write_bytes(
                struct.pack("<4I", 4, size + 4, size, len(encoded)) + encoded + padding + main_js + other_js
            )
            before = archive.read_bytes()
            dry_run = subprocess.run(
                [sys.executable, str(ROOT / "scripts/patch-preview-browser.py"),
                 "--check", "--rewrite-desktop-name", str(archive)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(dry_run.returncode, 0, dry_run.stdout + dry_run.stderr)
            self.assertEqual(archive.read_bytes(), before)

            rewrite = subprocess.run(
                [sys.executable, str(ROOT / "scripts/patch-preview-browser.py"),
                 "--rewrite-desktop-name", str(archive)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(rewrite.returncode, 0, rewrite.stdout + rewrite.stderr)
            expected_main = b'app.setDesktopName("com.t3tools.t3code.desktop");\n'
            with archive.open("rb") as stream:
                updated_header, payload = PATCH.read_header(stream)
                entry = updated_header["files"]["apps"]["files"]["desktop"]["files"]["main.cjs"]
                self.assertEqual(entry["integrity"]["hash"], hashlib.sha256(expected_main).hexdigest())
                self.assertEqual(
                    entry["integrity"]["blocks"],
                    [hashlib.sha256(expected_main[i:i + 16]).hexdigest() for i in range(0, len(expected_main), 16)],
                )
                stream.seek(payload + int(entry["offset"]))
                self.assertEqual(stream.read(entry["size"]), expected_main)

            # A second run (0 occurrences of old, 1 of new) must fail cleanly without modifying the archive.
            rewritten_bytes = archive.read_bytes()
            again = subprocess.run(
                [sys.executable, str(ROOT / "scripts/patch-preview-browser.py"),
                 "--rewrite-desktop-name", str(archive)],
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(again.returncode, 0)
            self.assertEqual(archive.read_bytes(), rewritten_bytes)

            # Missing or duplicate desktop names are also rejected atomically.
            for bad in (b"no desktop name", main_js + main_js):
                with self.subTest(bad=bad):
                    write_archive(archive, {"apps/desktop/main.cjs": bad})
                    bad_bytes = archive.read_bytes()
                    with self.assertRaises(ValueError):
                        PATCH.rewrite_desktop_name(archive)
                    self.assertEqual(archive.read_bytes(), bad_bytes)


if __name__ == "__main__":
    unittest.main()
