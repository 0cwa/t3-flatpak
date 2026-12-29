"""Check live-module discovery, integration contracts, and atomic asar rewrites."""

import hashlib
import importlib.util
import json
from pathlib import Path
import re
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


DESKTOP_MAIN_FIXTURE = '''var ElectronSafeStorage = class extends Service$1()("@t3tools/desktop/electron/ElectronSafeStorage") {};
const make$47 = gen(function* () {
\tconst platform = yield* Platform;
\treturn ElectronSafeStorage.of({
\t\tisEncryptionAvailable: try_({
\t\t\ttry: () => electron.safeStorage.isEncryptionAvailable(),
\t\t\tcatch: (cause) => new ElectronSafeStorageAvailabilityError({ cause })
\t\t}),
\t\tencryptString: fn("ElectronSafeStorage.encryptString")(function(value) {
\t\t\treturn try_({
\t\t\t\ttry: () => electron.safeStorage.encryptString(value),
\t\t\t\tcatch: (cause) => new ElectronSafeStorageEncryptError({ cause })
\t\t\t});
\t\t}),
\t\tdecryptString: fn("ElectronSafeStorage.decryptString")(function(value) {
\t\t\treturn try_({
\t\t\t\ttry: () => electron.safeStorage.decryptString(Buffer.from(value)),
\t\t\t\tcatch: (cause) => new ElectronSafeStorageDecryptError({ cause })
\t\t\t});
\t\t}),
\t\tselectedStorageBackend: sync(() => {
\t\t\tif (platform !== "linux") return none$2();
\t\t\ttry {
\t\t\t\treturn fromNullishOr(electron.safeStorage.getSelectedStorageBackend());
\t\t\t} catch {
\t\t\t\treturn none$2();
\t\t\t}
\t\t})
\t});
});
'''


PAINT_FIXTURE = """function nudgePaint(webContents, nativeCaptures, PAINT_NUDGE_IN_FLIGHT) {
        const inFlight = nativeCaptures.get(webContents) ?? 0;
        if (inFlight < PAINT_NUDGE_IN_FLIGHT) {
            nativeCaptures.set(webContents, inFlight + 1);
            const settled = () => {
                nativeCaptures.set(webContents, (nativeCaptures.get(webContents) ?? 1) - 1);
            };
            webContents.capturePage().then(settled, settled);
        }
}""".replace("    ", "\t")
DESKTOP_MAIN_FIXTURE += PAINT_FIXTURE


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
        f'var deviceToolVersions = {{"agent-device": "0.22.0", "expo-device-hub": "{PATCH.REVIEWED_EXPO_DEVICE_HUB_VERSION}"}};',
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
        PATCH.DESKTOP_MAIN: DESKTOP_MAIN_FIXTURE,
    }
    return modules, server, runtime


def minified_integration_modules(suffix="abc123", symbol="E7"):
    """Compact v0.1.15-shaped minified fixtures with backtick strings and no section comments."""
    server = PATCH.MODULE_ROOT + f"server-{suffix}.mjs"
    runtime = PATCH.MODULE_ROOT + f"runtime-{suffix}.mjs"
    package = PATCH.MODULE_ROOT + f"package-{suffix}.mjs"
    bin_main = PATCH.MODULE_ROOT + f"binMain-{suffix}.mjs"
    server_source = (
        f'#!/usr/bin/env node\n'
        f'import{{t as _9}}from"./package-{suffix}.mjs";'
        f'import{{evaluatePullRequestWatch}}from"./runtime-{suffix}.mjs";'
        f'var ServerBrowserContexts=class{{}};'
        f'const F4e=r.createRequire(import.meta.url),loadPlaywright=()=>F4e(`playwright-core`);'
        f'const setInputFiles=async(e,t)=>{{let n=targetLocator(e,t);return n!==null&&(await n.setInputFiles([...t.paths],{{timeout:t.timeoutMs??Oq}}),!0)}};'
        f'const launchOptions=()=>({{executable:e,env:t,args:[`--disable-gpu`,`--force-device-scale-factor=2`]}});'
        f'const saveDownload=async(e,t)=>{{let n=IS.randomUUID(),r=dS.join(downloadDir(e),n);'
        f'try{{if(await t.failure())return;await nS.mkdir(downloadDir(e),{{recursive:!0,mode:448}}),await t.saveAs(r)}}finally{{}}}};'
        f'const setChooserFiles=async e=>{{let t=h.get(tabKey(e.threadId,e.tabId)),n=t?.fileChooser;'
        f'return!t||!n||n.id!==e.chooserId||n.offeredTo===null||n.offeredTo!==t.control.controller?!1:'
        f'(e.files.length>0&&await n.chooser.setFiles(n.chooser.isMultiple()?[...e.files]:e.files.slice(0,1)),!0)}};'
        f'const uploadFiles=async(e,t)=>{{let n=t.paths.find(e=>!dS.isAbsolute(e));'
        f'if(n!==void 0)throw new ServerBrowserOperationError({{tag:`err`}});'
        f'if(await setInputFiles(e.page,t))return;let r=e.fileChooser;'
        f'if(!r)throw new ServerBrowserOperationError({{tag:`err`}});'
        f'if(t.paths.length>1&&!r.chooser.isMultiple())throw new ServerBrowserOperationError({{tag:`err`}});'
        f't.paths.length>0&&await r.chooser.setFiles([...t.paths],{{timeout:t.timeoutMs??Wq}}),closeFileChooser(e)}};'
        f'const stopRecording=async n=>{{let[t]=await Promise.all([n.encoder.waitForEvent(`download`,{{timeout:5e3}}),'
        f'n.encoder.evaluate(()=>globalThis.__t3Recorder.download())]);'
        f'if(await t.saveAs(e),(await nS.stat(e)).size!==a)throw Error(`incomplete`);}};'
        f'const render=e=>t.spawn({symbol}(e.executable,[`--headless=new`,`--disable-gpu`]));'
        f'export{{sTe as runServer}};'
    )
    runtime_source = (
        'function evaluatePullRequestWatch(){'
        'let t=E.map(e=>e.name),n=u&&d.length===0?t:d,r=E.some(isFailedCheck),'
        'a=t.some(e=>!n.includes(e)),'
        'o=!r&&n.length>0?y.filter(e=>e.required!==!0&&f.includes(e.name)).map(e=>e.name):[],'
        'h=b.length===0&&m.length===0&&y.every(e=>e.status!==`pending`);'
        'if(f=o,ee&&(n.length===0||a))(!s||e.checksPending===!0&&h)&&i.push({kind:`checks-passed`,count:E.length,required:T.length>0}),f=[];'
        'else if(h&&o.length>0)i.push({kind:`checks-passed`,count:y.length,required:!1}),f=[];'
        'else if(r){}return i}'
        'function format(e,t){switch(e.kind){'
        'case`checks-passed`:return[`- All ${e.count} ${e.required?`required `:``}${e.count===1?`check`:`checks`} passed${t.commit}.`];'
        '}}'
        'const Px={"checks-passed":`checks passed`,};'
        'function dispatch(r){'
        'let de=r.notification?.source.kind,'
        'fe=r.creationSource===`server`&&(de===`command`||r.notification?.source.kind===`monitor`&&r.notification.source.pullRequest!==void 0);'
        'if(!ee&&r.steerFollowUpOfRunId===void 0&&!_s(r)&&(ue===void 0?de===`delegated_task`||fe:ue.taskIds.every(e=>d.subagents.find(t=>t.id===e)?.completionWake===`always`))){'
        'if(e!==void 0&&n!==void 0&&t?.providerSessionId!=null&&(!fe||t.goal?.status===`active`)&&(i===void 0||!S_(i))){'
        'let n=yield*_.get(t.providerSessionId).pipe(H(()=>rl()));'
        'ec(n)&&!(yield*stopReachedRun(r,r.threadId,e.id))&&(E={type:`steer_active`,targetRunId:e.id})}}}'
        f'var aX={{"agent-device":`0.22.0`,"expo-device-hub":`{PATCH.REVIEWED_EXPO_DEVICE_HUB_VERSION}`}};'
        'const WX=Dp(20),KAe=Dp(45),makeDeviceHubOperations=e=>({'
        'shot:()=>x.pipe(J(Xe),J(e=>e.arrayBuffer),L(e=>new Uint8Array(e)),pl,q2(WX),'
        'j(e=>new dn({operation:`screenshot`,reason:`hub_error`,cause:e}))),'
        'shutdown:e=>postShutdown(`/api/devices/shutdown`,{platform:e.platform,id:e.id},KAe).pipe(fu(t=>emulatorExited(e.id)))'
        '});'
        'const deviceHubNodeArgs=(e,t)=>t===`win32`?[`--import`,`data:text/javascript,preload`,e]:[e];'
        'const reason=n.root?null:`Android SDK was not found. Install it with Android Studio or set ANDROID_HOME to your SDK directory.`;'
    )
    modules = {
        PATCH.ENTRYPOINT: f'async function loadCliMain(){{return import(`./binMain-{suffix}.mjs`)}}',
        bin_main: f'import"./server-{suffix}.mjs";import"./local-cli-{suffix}.mjs";',
        package: 'var e={name:`t3`,version:`0.1.15`,dependencies:{"playwright-core":`1.64.1`}};export{e as t};',
        server: server_source,
        runtime: runtime_source,
        PATCH.MODULE_ROOT + f"local-cli-{suffix}.mjs": runtime_source,
        PATCH.MODULE_ROOT + f"unused-server-{suffix}.mjs": server_source,
        PATCH.MODULE_ROOT + f"unused-runtime-{suffix}.mjs": runtime_source,
        PATCH.DESKTOP_MAIN: DESKTOP_MAIN_FIXTURE,
    }
    return modules, server, runtime


V015_PR_WATCH = (
    'function evaluatePullRequestWatch(){'
    'let t=E.map(e=>e.name),n=u&&d.length===0?t:d,r=E.some(isFailedCheck),'
    'a=t.some(e=>!n.includes(e)),'
    'o=!r&&n.length>0?y.filter(e=>e.required!==!0&&f.includes(e.name)).map(e=>e.name):[],'
    'h=b.length===0&&m.length===0&&y.every(e=>e.status!==`pending`);'
    'if(f=o,ee&&(n.length===0||a))(!s||e.checksPending===!0&&h)&&i.push({kind:`checks-passed`,count:E.length,required:T.length>0}),f=[];'
    'else if(h&&o.length>0)i.push({kind:`checks-passed`,count:y.length,required:!1}),f=[];'
    'else if(r){}return i}'
    'function format(e,t){switch(e.kind){'
    'case`checks-passed`:return[`- All ${e.count} ${e.required?`required `:``}${e.count===1?`check`:`checks`} passed${t.commit}.`];'
    '}}'
    'const Px={"checks-passed":`checks passed`,};'
)
# v0.1.18 keeps owed checks while a hold is known and makes the passed branch a block.
V018_PR_WATCH = V015_PR_WATCH.replace(
    'if(f=o,ee&&(n.length===0||a))(!s||e.checksPending===!0&&h)&&i.push('
    '{kind:`checks-passed`,count:E.length,required:T.length>0}),f=[];',
    'if(f=!r&&n.length>0&&m.length>0?f:o,ee&&(n.length===0||a)){let t=e.checksPending===!0;'
    '(s?e.checksPending===!0&&h:T.length>0||t)&&i.push('
    '{kind:`checks-passed`,count:E.length,required:T.length>0}),f=[]}',
)


def minified_v018_integration_modules(suffix="def456"):
    """v0.1.18 shapes: split PR watch chunk, layerApplication, Copilot CLI and regex quirks."""
    modules, server, runtime = minified_integration_modules(suffix)
    pr_watch = PATCH.MODULE_ROOT + f"pullRequestWatch-{suffix}.mjs"
    copilot = PATCH.MODULE_ROOT + f"dist-{suffix}.mjs"
    search = PATCH.MODULE_ROOT + f"messageSearchIndex-{suffix}.mjs"
    assert V015_PR_WATCH in modules[runtime] and V018_PR_WATCH != V015_PR_WATCH
    server_source = modules[server].replace(
        f'import{{evaluatePullRequestWatch}}from"./runtime-{suffix}.mjs";',
        f'import"./runtime-{suffix}.mjs";import{{evaluatePullRequestWatch}}from"./pullRequestWatch-{suffix}.mjs";'
        f'import"./dist-{suffix}.mjs";import"./messageSearchIndex-{suffix}.mjs";',
    ).replace(
        'let n=IS.randomUUID(),r=dS.join(downloadDir(e),n);',
        'let n=IS.randomUUID(),r=dS.extname(t.suggestedFilename()).toLowerCase(),'
        'a=dS.join(downloadDir(e),/^\\.[a-z0-9]{1,10}$/.test(r)?`${n}${r}`:n);',
    ).replace('await t.saveAs(r)}', 'await t.saveAs(a)}').replace(
        'export{sTe as runServer};', 'export{l2e as layerApplication};'
    )
    runtime_source = modules[runtime].replace(V015_PR_WATCH, '') + (
        'function reportsBackgroundWork(t){let u=t.notification?.source.kind;return u===`monitor`}'
    )
    modules.update({
        server: server_source,
        runtime: runtime_source,
        pr_watch: V018_PR_WATCH,
        copilot: (
            'class CopilotClient{async startCLIServer(){'
            'let n=[...this.connectionExtraArgs,`--headless`,`--no-auto-update`];return n}}'
        ),
        # A regex right after a block or a statement header, holding backticks
        # and parentheses, must not open a template literal.
        search: (
            'function scan(t,i,a,e){for(let e of t){i.set(e,{end:1})}/ {4}|\\t|```|~~~/.test(t)&&a(t);'
            'for(let e of Object.keys(t))/^(?:`|\\()/.test(e)&&a(e);'
            'if(e)/[)`]/.test(e)&&a(e);'
            'let o={a:1}/2;return`${o}`}'
            'import(`./after-regex-{suffix}.mjs`);'
        ).replace("{suffix}", suffix),
        PATCH.MODULE_ROOT + f"after-regex-{suffix}.mjs": "export{};",
    })
    return modules, server, runtime, pr_watch


class PreviewPatchTests(unittest.TestCase):
    def test_minified_v018_archive_patches_split_pr_watch_and_new_shapes(self):
        modules, server, runtime, pr_watch = minified_v018_integration_modules()
        resolved = PATCH.resolve_modules(dict(modules))
        self.assertEqual(
            (resolved["server"], resolved["runtime"], resolved["pr_watch"]), (server, runtime, pr_watch)
        )
        self.assertIn(PATCH.MODULE_ROOT + "after-regex-def456.mjs", resolved["active_paths"])
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "app.asar"
            write_archive(archive, modules)
            PATCH.patch_archive(archive)
            updated = PATCH.read_archive_modules(archive)
            self.assertEqual(updated[server].count("__t3PreviewSaveDownload("), 2)
            self.assertIn("__t3PreviewSaveDownload(t,a)", updated[server])
            self.assertNotIn(".saveAs(", updated[server])
            self.assertIn("remaining-checks-finished", updated[pr_watch])
            self.assertIn(
                '(f.includes(e.name)||(ee||m.length>0&&E.every(__gate=>__gate.status!=="pending"))&&e.status==="pending")',
                updated[pr_watch],
            )
            # Keep late jobs during a hold, but defer the wake until approval.
            self.assertIn("if(f=!r&&n.length>0&&m.length>0?[...new Set([...f,...o])]:o,", updated[pr_watch])
            self.assertIn("else if(ee&&o.length>0&&m.length===0&&!y.some(", updated[pr_watch])
            self.assertIn("pullRequest!==void 0", updated[runtime])
            self.assertIn(PATCH.ANDROID_MISSING_SDK_AFTER, updated[runtime])
            self.assertNotIn("remaining-checks-finished", updated[runtime])
            installed = PATCH.resolve_archive(archive)
            self.assertEqual((installed["runtime"], installed["pr_watch"]), (runtime, pr_watch))

    def test_v018_download_destination_must_keep_the_reviewed_extension_check(self):
        modules, server, _, _ = minified_v018_integration_modules()
        source = modules[server]
        self.assertIn("__t3PreviewSaveDownload(t,a)", PATCH.patch_server(source))
        check = "/^\\.[a-z0-9]{1,10}$/.test(r)?`${n}${r}`:n"
        for before, after in (
            (check, "`${n}${r}`"),
            (check, "r?`${n}${r}`:n"),
            (check, check.replace("[a-z0-9]{1,10}", ".*")),
            (check, check.replace("$/", "/")),
            (check, check.replace(".test(r)", ".test(n)")),
            (check, check.replace("`${n}${r}`", "t.suggestedFilename()")),
            (check, check.replace("`${n}${r}`", "`${n}/../${r}`")),
            ("let n=IS.randomUUID()", "let n=t.suggestedFilename()"),
        ):
            with self.subTest(after=after):
                self.assertEqual(source.count(before), 1)
                with self.assertRaisesRegex(ValueError, "exactly one launch/transfer site"):
                    PATCH.patch_server(source.replace(before, after))

    def test_v015_pr_watch_wake_is_unchanged_by_v018_hold_guard(self):
        patched = PATCH.patch_pr_watch_completion(V015_PR_WATCH)
        self.assertIn('(f.includes(e.name)||ee&&e.status==="pending")', patched)
        self.assertIn("else if(ee&&o.length>0&&!y.some(", patched)

    def test_v018_copilot_cli_is_the_only_exempt_headless_flag(self):
        modules, server, _, _ = minified_v018_integration_modules()
        copilot = PATCH.MODULE_ROOT + "dist-def456.mjs"
        for changed in (
            modules[copilot].replace("`--no-auto-update`", "`--remote-debugging-pipe`"),
            modules[copilot] + 'const chrome=[`--headless`];',
            # The same arguments outside the SDK's launcher module, or twice.
            modules[copilot].replace("startCLIServer", "launchChrome"),
            modules[copilot] + 'class Other{run(){return[...this.connectionExtraArgs,`--headless`,`--no-auto-update`]}}',
            # Division after a function expression must not hide a flag.
            modules[copilot] + 'const n=function(){} / launch([`--headless`]) / 2;',
        ):
            with self.subTest(changed=changed[-60:]):
                with self.assertRaisesRegex(ValueError, "native headless launch boundary"):
                    PATCH.resolve_modules({**modules, copilot: changed})

    def test_regex_after_block_or_statement_header_is_not_division(self):
        for source, expected in (
            ('if(x){}/`/.test(y);import("./a.mjs");', {"./a.mjs"}),
            ('for(const k of o)/`/.test(k);import("./b.mjs");', {"./b.mjs"}),
            ('while(f(x))/[(`]/.test(x);import("./c.mjs");', {"./c.mjs"}),
            ('const o={a:1}/2,t=`${o}`;import("./d.mjs");', {"./d.mjs"}),
            ('const v=f(x)/2/`${import("./e.mjs")}`;', {"./e.mjs"}),
            ('const c=`${(()=>{return 1})()}`;import("./f.mjs");', {"./f.mjs"}),
            ('function f(){}/`/.test(x);import("./g.mjs");', {"./g.mjs"}),
            ('class A extends B{}/`/.test(x);import("./h.mjs");', {"./h.mjs"}),
            ('export default function(){}/`/.test(x);import("./i.mjs");', {"./i.mjs"}),
        ):
            with self.subTest(source=source):
                self.assertEqual(PATCH.module_imports(source), expected)

    def test_slash_after_function_or_class_expression_is_division(self):
        for expression in (
            "function(){}",
            "function named(a={},{b}={}){if(a){}}",
            "async function(){}",
            "async/* gap */function*(){}",
            "class{}",
            "class A extends f({}){m(){}}",
            "class extends class{}{}",
            "new class{}",
            "{a:1,class:2,function:3}",
        ):
            for source in (
                f'const n={expression}/2;import("./after.mjs");',
                f'const n={expression} / import("./after.mjs") / 2;',
            ):
                with self.subTest(source=source):
                    self.assertEqual(PATCH.module_imports(source), {"./after.mjs"})
        # Keywords used as names must not mark a later block as an expression.
        for source in (
            'const o={a:1,class:2};if(x){}/`/.test(y);import("./after.mjs");',
            'import{a,class as b}from"./after.mjs";if(x){}/`/.test(y);',
        ):
            with self.subTest(source=source):
                self.assertEqual(PATCH.module_imports(source), {"./after.mjs"})

    def test_android_hub_patch_rejects_moved_or_duplicated_sites(self):
        hub_pin = f'var deviceToolVersions = {{"expo-device-hub": "{PATCH.REVIEWED_EXPO_DEVICE_HUB_VERSION}"}};'
        sites = (
            (PATCH.ANDROID_HUB_SPAWN_BEFORE, "exactly one reviewed hub site"),
            (PATCH.ANDROID_SHUTDOWN_BEFORE, "exactly one reviewed shutdown site"),
        )
        source = "\n".join((
            hub_pin,
            *(site for site, _ in sites),
            json.dumps(PATCH.ANDROID_MISSING_SDK_BEFORE),
            "const SCREENSHOT_TIMEOUT = seconds(20);",
        ))
        result = PATCH.patch_android_device_operations(source)
        self.assertIn(PATCH.ANDROID_HUB_SPAWN_AFTER, result)
        self.assertIn(PATCH.ANDROID_SHUTDOWN_AFTER, result)
        for site, expected_error in sites:
            with self.subTest(site=site):
                with self.assertRaisesRegex(ValueError, expected_error):
                    PATCH.patch_android_device_operations(source.replace(site, "changed upstream"))
                with self.assertRaisesRegex(ValueError, expected_error):
                    PATCH.patch_android_device_operations(source + site)

    def test_android_node_arguments_preserve_platform_preloads_and_shutdown_timeout(self):
        hub_pin = f'var deviceToolVersions = {{"expo-device-hub": "{PATCH.REVIEWED_EXPO_DEVICE_HUB_VERSION}"}};'
        for suffix in ("", "$8"):
            with self.subTest(suffix=suffix):
                source = "\n".join((
                    hub_pin,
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
            hub_pin,
            PATCH.ANDROID_NODE_ARGS_BEFORE,
            "const ANDROID_SHUTDOWN_TIMEOUT = seconds$8(45);",
            'hubJson(request, HubActionResult, "shutdown", ANDROID_SHUTDOWN_TIMEOUT).pipe(catch_((cause) => emulatorExited(cause)))',
            json.dumps(PATCH.ANDROID_MISSING_SDK_BEFORE_013),
            "const SCREENSHOT_TIMEOUT = seconds$8(20);",
        ))
        for invalid, expected_error in (
            (base_source.replace(PATCH.ANDROID_NODE_ARGS_BEFORE, "changed helper"), "exactly one reviewed hub site"),
            (base_source + PATCH.ANDROID_NODE_ARGS_BEFORE, "exactly one reviewed hub site"),
            (base_source.replace("const ANDROID_SHUTDOWN_TIMEOUT = seconds$8(45);", ""), "exactly one reviewed shutdown site"),
            (base_source.replace("const ANDROID_SHUTDOWN_TIMEOUT = seconds$8(45);", "const ANDROID_SHUTDOWN_TIMEOUT = seconds$9(45);"), "exactly one reviewed shutdown site"),
            (base_source.replace("ANDROID_SHUTDOWN_TIMEOUT).pipe(catch_((cause) => emulatorExited(cause)))", ""), "exactly one reviewed shutdown site"),
        ):
            with self.subTest(invalid=invalid[-80:]):
                with self.assertRaisesRegex(ValueError, expected_error):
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
                self.assertIn(PATCH.SAFE_STORAGE_HELPER, PATCH.read_archive_entry(archive, PATCH.DESKTOP_MAIN))
                self.assertIn("stayHidden: true", PATCH.read_archive_entry(archive, PATCH.DESKTOP_MAIN))
                for filename in modules.keys() - {server, runtime, PATCH.DESKTOP_MAIN}:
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
        hub_pin = f'var deviceToolVersions = {{"expo-device-hub": "{PATCH.REVIEWED_EXPO_DEVICE_HUB_VERSION}"}};'
        source = "\n".join(
            [hub_pin, PATCH.ANDROID_HUB_SPAWN_BEFORE, PATCH.ANDROID_SHUTDOWN_BEFORE,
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

    def test_minified_v015_archive_patches_resolves_and_verifies_fail_closed(self):
        modules, server, runtime = minified_integration_modules()
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "app.asar"
            write_archive(archive, modules)
            original = archive.read_bytes()
            check = subprocess.run(
                [sys.executable, str(ROOT / "scripts/patch-preview-browser.py"), "--check", str(archive)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
            self.assertEqual(archive.read_bytes(), original)

            PATCH.patch_archive(archive)
            updated = PATCH.read_archive_modules(archive)
            installed = PATCH.resolve_archive(archive)
            self.assertEqual((installed["server"], installed["runtime"]), (server, runtime))
            self.assertIn(PATCH.MINIFIED_ADAPTER_IMPORT, updated[server])
            self.assertIn(f't.spawn(E7("{PATCH.HELPER}",[`--t3-browser-executable=${{e.executable}}`,`--headless=new`,', updated[server])
            self.assertEqual(updated[server].count("__t3PreviewStageUploads("), 3)
            self.assertEqual(updated[server].count("__t3PreviewSaveDownload("), 2)
            self.assertNotIn(".saveAs(", updated[server])
            self.assertIn("remaining-checks-finished", updated[runtime])
            self.assertIn("pullRequest!==void 0", updated[runtime])
            self.assertIn('t==="linux"?["--import","/app/lib/t3-android/device-hub.mjs",e]:[e]', updated[runtime])
            self.assertIn(PATCH.ANDROID_MISSING_SDK_AFTER, updated[runtime])
            self.assertIn(PATCH.SAFE_STORAGE_HELPER, PATCH.read_archive_entry(archive, PATCH.DESKTOP_MAIN))
            for filename in modules.keys() - {server, runtime, PATCH.DESKTOP_MAIN}:
                self.assertEqual(updated[filename], modules[filename])

    def test_minified_v015_rejects_broken_contracts_and_partial_patches(self):
        modules, server, runtime = minified_integration_modules()
        bad_cases = (
            (server, "loadPlaywright=()=>F4e(`playwright-core`)", "loadPlaywright=()=>F4e(`other`)"),
            (server, "await t.saveAs(e)", "await t.otherSave(e)"),
            (runtime, "pullRequest!==void 0", "messageId!==void 0"),
            (runtime, "WX=Dp(20),KAe=Dp(45),", "WX=Dp(20),KAe=other(45),"),
            (runtime, "pl,q2(WX),", "pl,q2(other),"),
            (runtime, "operation:`screenshot`", "operation:`other`"),
            (runtime, "deviceHubNodeArgs=(e,t)=>t===`win32`?", "deviceHubNodeArgs=(e,t)=>t===`darwin`?"),
            (runtime, 'case`checks-passed`:return[', 'case`other`:return['),
        )
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "app.asar"
            for filename, before, after in bad_cases:
                with self.subTest(before=before):
                    changed = {**modules, filename: modules[filename].replace(before, after, 1)}
                    write_archive(archive, changed)
                    original = archive.read_bytes()
                    with self.assertRaises(ValueError):
                        PATCH.patch_archive(archive)
                    self.assertEqual(archive.read_bytes(), original)

            write_archive(archive, modules)
            PATCH.patch_archive(archive)
            patched_server = PATCH.read_archive_modules(archive)[server]
            for revert in (
                (PATCH.MINIFIED_ADAPTER_IMPORT, "/* " + PATCH.MINIFIED_ADAPTER_IMPORT + " */"),
                ("await __t3PreviewSaveDownload(t,e)", "await t.saveAs(e)"),
            ):
                with self.subTest(revert=revert[0]):
                    broken = {**modules, server: patched_server.replace(revert[0], revert[1], 1)}
                    write_archive(archive, broken)
                    with self.assertRaisesRegex(ValueError, "Installed preview patch is incomplete"):
                        PATCH.resolve_archive(archive)

            extra_loader = {
                **modules,
                server: modules[server] + '\nimport"./extra.mjs";',
                PATCH.MODULE_ROOT + "extra.mjs": 'const extra = require("playwright");',
            }
            write_archive(archive, extra_loader)
            with self.assertRaisesRegex(ValueError, "boundary in the live server"):
                PATCH.patch_archive(archive)

    def test_import_graph_follows_static_backtick_dynamic_imports_only(self):
        source = (
            'import(`./binMain-DCWZigVN.mjs`);\n'
            'import(`./computed-${suffix}.mjs`);\n'
            'const s = `import("./ignored.mjs")`;\n'
            'export { localSymbol }\n'
            'import "./after-asi-export.mjs"\n'
            'await /import\\("\\.\\/after-await\\.mjs"\\)/.test(x);\n'
            'export default /import\\("\\.\\/after-default\\.mjs"\\)/;\n'
            'const r = `${/import\\("\\.\\/in-template-regex\\.mjs"\\)/.test(x)}`;\n'
        )
        self.assertEqual(PATCH.module_imports(source), {
            "./binMain-DCWZigVN.mjs",
            "./after-asi-export.mjs",
        })

    def test_template_interpolations_are_tokenized_for_syntax_and_imports(self):
        self.assertEqual(
            PATCH.module_imports('const x = `${await import("./other.mjs")}`;'),
            {"./other.mjs"},
        )
        modules, server, _ = integration_modules()
        modules[PATCH.ENTRYPOINT] = 'const x = `${await import("./cli.mjs")}`;'
        self.assertIn(PATCH.MODULE_ROOT + "cli.mjs", PATCH.active_module_paths(modules))

        for expr in (
            '`${require("playwright-core")}`',
            '`${"--headless=new"}`',
            '`outer ${`inner ${require("playwright-core")}`}`',
            '`prefix ${ { ok: 1 } } ${require("playwright-core")} tail`',
        ):
            with self.subTest(expr=expr):
                self.assertEqual(
                    len(PATCH.syntax_matches(expr, re.compile(r'["\'](?:playwright-core|--headless=new)["\']'))),
                    1,
                )
                changed = {
                    **modules,
                    server: modules[server] + '\nimport "./extra.mjs";',
                    PATCH.MODULE_ROOT + "extra.mjs": f"const bad = {expr};",
                }
                with self.assertRaisesRegex(ValueError, "boundary in the live server"):
                    PATCH.resolve_modules(changed)

        ignored = '`const x = "--headless"` + `prefix ${ok} const x = "--headless"`'
        self.assertEqual(
            PATCH.syntax_matches(ignored, re.compile(r'["\']--headless["\']')),
            [],
        )
        safe = {
            **modules,
            server: modules[server] + '\nimport "./safe.mjs";',
            PATCH.MODULE_ROOT + "safe.mjs": f"const safe = {ignored};",
        }
        self.assertEqual(PATCH.resolve_modules(safe)["server"], server)

    def test_resolve_modules_accepts_sibling_exports_around_run_server(self):
        modules, server, _ = minified_integration_modules()
        modules[server] = modules[server].replace(
            "export{sTe as runServer};",
            "export{helperA,sTe as runServer,helperB as exportedB};",
        )
        self.assertEqual(PATCH.resolve_modules(modules)["server"], server)

    def test_android_expo_device_hub_version_contract_and_cli_lookup(self):
        script = str(ROOT / "scripts/patch-preview-browser.py")
        for label, builder in (("unminified", integration_modules), ("minified", minified_integration_modules)):
            with self.subTest(fixture=label):
                modules, _, runtime = builder()
                with tempfile.TemporaryDirectory() as directory:
                    archive = Path(directory) / "app.asar"
                    write_archive(archive, modules)
                    lookup = subprocess.run(
                        [sys.executable, script, "--print-expo-device-hub-version", str(archive)],
                        capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(lookup.returncode, 0, lookup.stdout + lookup.stderr)
                    self.assertEqual(lookup.stdout.strip(), PATCH.REVIEWED_EXPO_DEVICE_HUB_VERSION)

                    # Installed CI runs lookup against an already-patched app.asar.
                    PATCH.patch_archive(archive)
                    patched_lookup = subprocess.run(
                        [sys.executable, script, "--print-expo-device-hub-version", str(archive)],
                        capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(patched_lookup.returncode, 0, patched_lookup.stdout + patched_lookup.stderr)
                    self.assertEqual(patched_lookup.stdout.strip(), PATCH.REVIEWED_EXPO_DEVICE_HUB_VERSION)

                    # A bumped upstream version fails --check before Flatpak build, while CLI lookup reports it.
                    bumped = {
                        **modules,
                        runtime: modules[runtime].replace(PATCH.REVIEWED_EXPO_DEVICE_HUB_VERSION, "0.27.0", 1),
                    }
                    write_archive(archive, bumped)
                    original = archive.read_bytes()
                    check = subprocess.run(
                        [sys.executable, script, "--check", str(archive)],
                        capture_output=True, text=True, check=False,
                    )
                    self.assertNotEqual(check.returncode, 0)
                    self.assertIn("Android:", check.stderr)
                    self.assertIn(PATCH.REVIEWED_EXPO_DEVICE_HUB_VERSION, check.stderr)
                    self.assertIn("0.27.0", check.stderr)
                    self.assertEqual(archive.read_bytes(), original)
                    bumped_lookup = subprocess.run(
                        [sys.executable, script, "--print-expo-device-hub-version", str(archive)],
                        capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(bumped_lookup.returncode, 0, bumped_lookup.stdout + bumped_lookup.stderr)
                    self.assertEqual(bumped_lookup.stdout.strip(), "0.27.0")

                    # Missing or duplicated version pins fail closed for both --check and CLI lookup.
                    for bad_runtime in (
                        modules[runtime].replace("expo-device-hub", "other-hub"),
                        modules[runtime] + '\nconst dup = {"expo-device-hub": "0.26.1"};',
                    ):
                        write_archive(archive, {**modules, runtime: bad_runtime})
                        with self.assertRaisesRegex(ValueError, "exactly one expo-device-hub version pin"):
                            PATCH.patch_archive(archive, check=True)
                        bad_lookup = subprocess.run(
                            [sys.executable, script, "--print-expo-device-hub-version", str(archive)],
                            capture_output=True, text=True, check=False,
                        )
                        self.assertNotEqual(bad_lookup.returncode, 0)
                        self.assertIn("exactly one expo-device-hub version pin", bad_lookup.stderr)

    def test_minified_android_shutdown_failure_uses_distinct_error(self):
        modules, _, runtime = minified_integration_modules()
        broken = modules[runtime].replace(
            "postShutdown(`/api/devices/shutdown`,{platform:e.platform,id:e.id},KAe).pipe(fu(t=>emulatorExited(e.id)))",
            "postShutdown(`/api/devices/shutdown`,{platform:e.platform,id:e.id},otherTimeout)",
        )
        with self.assertRaisesRegex(ValueError, "exactly one reviewed shutdown site"):
            PATCH.patch_android_device_operations(broken)

    def test_minified_pr_watch_preserves_renamed_is_failed_check_identifier(self):
        modules, _, runtime = minified_integration_modules()
        renamed = modules[runtime].replace("E.some(isFailedCheck)", "E.some(isFailedCheck$1)", 1)
        patched = PATCH.patch_pr_watch_completion(renamed)
        self.assertIn("isFailedCheck$1(__check)", patched)
        self.assertNotIn("isFailedCheck(__check)", patched)

    def test_stalled_guest_also_requests_a_bounded_hidden_host_frame(self):
        patched = PATCH.patch_desktop_paint(PAINT_FIXTURE)
        subprocess.run(["node", "-e", patched + """
            const assert = require("node:assert/strict");
            const calls = [];
            const host = {
                isDestroyed: () => false,
                capturePage(rect, options) {
                    calls.push([rect, options]);
                    return Promise.reject(new Error("window closed"));
                }
            };
            let guests = 0;
            const guest = {hostWebContents: host, capturePage() {
                guests++;
                return new Promise(() => {});
            }};
            const pending = new WeakMap();
            for (let i = 0; i < 4; i++) nudgePaint(guest, pending, 2);
            assert.equal(guests, 2);
            assert.deepEqual(calls, [[{x:0, y:0, width:1, height:1}, {stayHidden:true}]]);
            setImmediate(() => {
                nudgePaint(guest, pending, 2);
                assert.equal(calls.length, 2);
                host.isDestroyed = () => true;
                nudgePaint({...guest}, pending, 2);
                nudgePaint({...guest, hostWebContents:null}, pending, 2);
                assert.equal(guests, 4);
                assert.equal(calls.length, 2);
            });
        """], check=True)

    def test_desktop_paint_requires_one_live_site(self):
        for bad in (json.dumps(PAINT_FIXTURE), PAINT_FIXTURE * 2,
                    PAINT_FIXTURE.replace("PAINT_NUDGE_IN_FLIGHT", "changed")):
            with self.assertRaisesRegex(ValueError, "paint"):
                PATCH.patch_desktop_paint(bad)

    def test_desktop_safe_storage_patch_wraps_unique_service_and_fails_closed(self):
        patched = PATCH.patch_desktop_safe_storage(DESKTOP_MAIN_FIXTURE)
        self.assertIn(
            f'const __t3SafeStorage = require("{PATCH.SAFE_STORAGE_HELPER}").wrapSafeStorage(electron.safeStorage);',
            patched,
        )
        self.assertEqual(patched.count("__t3SafeStorage."), 4)
        self.assertEqual(patched.count("electron.safeStorage."), 0)

        # Already-patched, missing, or duplicated sites must fail closed.
        for bad in (
            patched,
            "const other = 1;\n",
            DESKTOP_MAIN_FIXTURE + "\n" + DESKTOP_MAIN_FIXTURE,
        ):
            with self.assertRaisesRegex(ValueError, "exactly one ElectronSafeStorage service"):
                PATCH.patch_desktop_safe_storage(bad)

        # Missing desktop main module in archive fails atomically.
        modules, _, _ = integration_modules()
        del modules[PATCH.DESKTOP_MAIN]
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "app.asar"
            write_archive(archive, modules)
            before = archive.read_bytes()
            with self.assertRaisesRegex(ValueError, "Secret storage: Missing desktop main module"):
                PATCH.patch_archive(archive)
            self.assertEqual(archive.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
