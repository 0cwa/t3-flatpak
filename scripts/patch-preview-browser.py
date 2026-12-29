#!/usr/bin/env python3
"""Patch compatible AppImage integration sites before any archive mutation.

The manifest verifies the complete upstream AppImage. Here compatibility is a
contract over the live server modules and their integration sites, rather than
over incidental bundler filenames, symbol numbers, or unrelated module bytes.
"""

import argparse
import hashlib
import json
from pathlib import Path
import posixpath
import re
import shutil
import struct
import sys


MODULE_ROOT = "apps/server/dist/"
ENTRYPOINT = MODULE_ROOT + "bin.mjs"
DESKTOP_MAIN = "apps/desktop/dist-electron/main.cjs"
SAFE_STORAGE_HELPER = "/app/lib/t3-secret/safe-storage.cjs"
IDENTIFIER = r"[A-Za-z_$][A-Za-z0-9_$]*"
HELPER = "/app/lib/t3-preview/launch.mjs"
DESKTOP_SAFE_STORAGE_PATTERN = re.compile(
    rf'return\s+ElectronSafeStorage\.of\(\{{\s*'
    rf'isEncryptionAvailable:\s*{IDENTIFIER}\(\{{\s*'
    rf'try:\s*\(\)\s*=>\s*(?P<electron>{IDENTIFIER})\.safeStorage\.isEncryptionAvailable\(\),\s*'
    rf'catch:\s*\({IDENTIFIER}\)\s*=>\s*new\s+ElectronSafeStorageAvailabilityError\(\{{\s*{IDENTIFIER}\s*\}}\)\s*'
    rf'\}}\),\s*'
    rf'encryptString:\s*{IDENTIFIER}\((?P<q1>["\'`])ElectronSafeStorage\.encryptString(?P=q1)\)\(function\s*\((?P<enc_val>{IDENTIFIER})\)\s*\{{\s*'
    rf'return\s+{IDENTIFIER}\(\{{\s*'
    rf'try:\s*\(\)\s*=>\s*(?P=electron)\.safeStorage\.encryptString\((?P=enc_val)\),\s*'
    rf'catch:\s*\({IDENTIFIER}\)\s*=>\s*new\s+ElectronSafeStorageEncryptError\(\{{\s*{IDENTIFIER}\s*\}}\)\s*'
    rf'\}}\);\s*\}}\),\s*'
    rf'decryptString:\s*{IDENTIFIER}\((?P<q2>["\'`])ElectronSafeStorage\.decryptString(?P=q2)\)\(function\s*\((?P<dec_val>{IDENTIFIER})\)\s*\{{\s*'
    rf'return\s+{IDENTIFIER}\(\{{\s*'
    rf'try:\s*\(\)\s*=>\s*(?P=electron)\.safeStorage\.decryptString\(Buffer\.from\((?P=dec_val)\)\),\s*'
    rf'catch:\s*\({IDENTIFIER}\)\s*=>\s*new\s+ElectronSafeStorageDecryptError\(\{{\s*{IDENTIFIER}\s*\}}\)\s*'
    rf'\}}\);\s*\}}\),\s*'
    rf'selectedStorageBackend:\s*{IDENTIFIER}\(\(\)\s*=>\s*\{{\s*'
    rf'if\s*\({IDENTIFIER}\s*!==\s*(?P<q3>["\'`])linux(?P=q3)\)\s*return\s+{IDENTIFIER}\(\);\s*'
    rf'try\s*\{{\s*'
    rf'return\s+{IDENTIFIER}\((?P=electron)\.safeStorage\.getSelectedStorageBackend\(\)\);\s*'
    rf'\}}\s*catch\s*\{{\s*'
    rf'return\s+{IDENTIFIER}\(\);\s*'
    rf'\}}\s*\}}\)\s*'
    rf'\}}\);'
)
REPLACEMENTS = (
    ('const loadPlaywright = () => requirePlaywright("playwright-core");',
     'const loadPlaywright = () => isolatedPlaywright(requirePlaywright("playwright-core"));'),
    ('\t\t\texecutable,\n\t\t\tenv,\n\t\t\targs: [\n\t\t\t\t"--disable-gpu",',
     f'\t\t\texecutable: "{HELPER}",\n\t\t\tenv,\n\t\t\targs: [\n\t\t\t\t`--t3-browser-executable=${{executable}}`,\n\t\t\t\t"--disable-gpu",'),
    ('locator.setInputFiles([...input.paths],', 'locator.setInputFiles(await stageUploads(page, input.paths),'),
    ('open.chooser.setFiles([...input.paths],', 'open.chooser.setFiles(await stageUploads(tab.page, input.paths),'),
    ('open.chooser.setFiles(open.chooser.isMultiple() ? [...input.files] : input.files.slice(0, 1))',
     'open.chooser.setFiles(await stageUploads(tab.page, open.chooser.isMultiple() ? [...input.files] : input.files.slice(0, 1)))'),
    ('await download.saveAs(path);', 'await saveDownload(download, path);'),
)
PREVIEW_SPAWN_PATTERN = re.compile(
    r'spawner\.spawn\((?P<command>make(?:\$\d+)?)\(input\.executable, \[\n\t\t"--headless=new",'
)
PATCHED_PREVIEW_SPAWN_PATTERN = re.compile(
    r'spawner\.spawn\(make(?:\$\d+)?\("/app/lib/t3-preview/launch\.mjs", \[\n'
    r'\t\t`--t3-browser-executable=\$\{input\.executable\}`,'
    r'\n\t\t"--headless=new",'
)
MINIFIED_PREVIEW_SPAWN_PATTERN = re.compile(
    rf'(?P<spawner>{IDENTIFIER})\.spawn\((?P<command>{IDENTIFIER})\((?P<exec>{IDENTIFIER})\.executable,\s*'
    r'\[(?P<quote>["\'`])--headless=new(?P=quote),'
)
PATCHED_MINIFIED_PREVIEW_SPAWN_PATTERN = re.compile(
    rf'(?P<spawner>{IDENTIFIER})\.spawn\((?P<command>{IDENTIFIER})\('
    r'(?P<q1>["\'`])/app/lib/t3-preview/launch\.mjs(?P=q1),\s*'
    rf'\[`--t3-browser-executable=\$\{{(?P<exec>{IDENTIFIER})\.executable\}}`,\s*'
    r'(?P<q2>["\'`])--headless=new(?P=q2),'
)
ACTIVE_PREVIEW_SPAWN_PATTERN = re.compile(
    rf'(?:{IDENTIFIER}\.spawn\({IDENTIFIER}\({IDENTIFIER}\.executable,\s*\[\s*(["\'`])--headless=new\1,)'
    rf'|(?:{IDENTIFIER}\.spawn\({IDENTIFIER}\((["\'`])/app/lib/t3-preview/launch\.mjs\2,\s*\[\s*'
    rf'`--t3-browser-executable=\$\{{{IDENTIFIER}\.executable\}}`,\s*(["\'`])--headless=new\3,)'
)
# Reviewed for v0.1.18: @microsoft/copilot-sdk starts the GitHub Copilot CLI
# in its headless server mode. That is no browser launch, so only one use of
# this exact argument list, in the module that defines the SDK's CLI launcher,
# is exempt from the native headless boundary check.
COPILOT_CLI_LAUNCHER_PATTERN = re.compile(r'async startCLIServer\(\)\s*\{')
COPILOT_CLI_HEADLESS_PATTERN = re.compile(
    r'\[\.\.\.this\.connectionExtraArgs,\s*'
    r'(?P<flag>(?P<q>["\'`])--headless(?P=q)),\s*(?P=q)--no-auto-update(?P=q)\]'
)
MINIFIED_ADAPTER_IMPORT = (
    'import{isolatedPlaywright as __t3PreviewIsolatedPlaywright,'
    'stageUploads as __t3PreviewStageUploads,'
    'saveDownload as __t3PreviewSaveDownload}from"/app/lib/t3-preview/adapter.mjs";'
)
MINIFIED_SERVER_CONTRACTS = (
    (
        MINIFIED_PREVIEW_SPAWN_PATTERN,
        lambda match: (
            f'{match["spawner"]}.spawn({match["command"]}("{HELPER}",'
            f'[`--t3-browser-executable=${{{match["exec"]}.executable}}`,'
            f'{match["quote"]}--headless=new{match["quote"]},'
        ),
    ),
    (
        re.compile(
            rf'\bloadPlaywright=\(\)=>(?P<req>{IDENTIFIER})\((?P<quote>["\'`])playwright-core(?P=quote)\)'
        ),
        lambda match: (
            f'loadPlaywright=()=>__t3PreviewIsolatedPlaywright('
            f'{match["req"]}({match["quote"]}playwright-core{match["quote"]}))'
        ),
    ),
    (
        re.compile(
            rf'\{{executable:(?P<exec>{IDENTIFIER}),env:(?P<env>{IDENTIFIER}),'
            r'args:\[(?P<quote>["\'`])--disable-gpu(?P=quote),'
        ),
        lambda match: (
            f'{{executable:"{HELPER}",env:{match["env"]},args:['
            f'`--t3-browser-executable=${{{match["exec"]}}}`,'
            f'{match["quote"]}--disable-gpu{match["quote"]},'
        ),
    ),
    (
        re.compile(
            rf'\bsetInputFiles=async\((?P<page>{IDENTIFIER}),(?P<input>{IDENTIFIER})\)=>\{{'
            rf'let (?P<loc>{IDENTIFIER})=targetLocator\((?P=page),(?P=input)\);'
            r'return (?P=loc)!==null&&\(await (?P=loc)\.setInputFiles\(\[\.\.\.(?P=input)\.paths\],'
        ),
        lambda match: (
            f'setInputFiles=async({match["page"]},{match["input"]})=>{{'
            f'let {match["loc"]}=targetLocator({match["page"]},{match["input"]});'
            f'return {match["loc"]}!==null&&(await {match["loc"]}.setInputFiles('
            f'await __t3PreviewStageUploads({match["page"]},{match["input"]}.paths),'
        ),
    ),
    (
        re.compile(
            rf'(?P<prefix>\b{IDENTIFIER}=async (?P<input>{IDENTIFIER})=>\{{'
            rf'let (?P<tab>{IDENTIFIER})={IDENTIFIER}\.get\(tabKey\((?P=input)\.threadId,(?P=input)\.tabId\)\),'
            rf'(?P<fc>{IDENTIFIER})=(?P=tab)\?\.fileChooser;'
            r'return!(?P=tab)\|\|!(?P=fc)\|\|(?P=fc)\.id!==(?P=input)\.chooserId\|\|'
            r'(?P=fc)\.offeredTo===null\|\|(?P=fc)\.offeredTo!==(?P=tab)\.control\.controller\?!1:'
            r'\((?P=input)\.files\.length>0&&await (?P=fc)\.chooser\.setFiles\()'
            r'(?P<arg>(?P=fc)\.chooser\.isMultiple\(\)\?\[\.\.\.(?P=input)\.files\]:(?P=input)\.files\.slice\(0,1\))\)'
        ),
        lambda match: (
            f'{match["prefix"]}await __t3PreviewStageUploads({match["tab"]}.page,{match["arg"]}))'
        ),
    ),
    (
        re.compile(
            rf'(?P<prefix>\b{IDENTIFIER}=async\((?P<tab>{IDENTIFIER}),(?P<input>{IDENTIFIER})\)=>\{{'
            rf'let (?P<bad>{IDENTIFIER})=(?P=input)\.paths\.find\([^;]+\);'
            r'if\((?P=bad)!==void 0\)throw new ServerBrowserOperationError\([^;]+\);'
            r'if\(await setInputFiles\((?P=tab)\.page,(?P=input)\)\)return;'
            rf'let (?P<fc>{IDENTIFIER})=(?P=tab)\.fileChooser;'
            r'if\(!(?P=fc)\)throw new ServerBrowserOperationError\([^;]+\);'
            r'if\((?P=input)\.paths\.length>1&&!(?P=fc)\.chooser\.isMultiple\(\)\)'
            r'throw new ServerBrowserOperationError\([^;]+\);'
            r'(?P=input)\.paths\.length>0&&await (?P=fc)\.chooser\.setFiles\()'
            r'\[\.\.\.(?P=input)\.paths\],'
        ),
        lambda match: (
            f'{match["prefix"]}await __t3PreviewStageUploads({match["tab"]}.page,{match["input"]}.paths),'
        ),
    ),
    (
        re.compile(
            rf'(?P<prefix>\bsaveDownload=async\((?P<tab>{IDENTIFIER}),(?P<dl>{IDENTIFIER})\)=>\{{'
            # The adapter trusts this destination, so the file name must be the
            # random id. v0.1.18 may append the suggested extension, accepted
            # only behind the reviewed check that keeps out path separators.
            rf'\s*let (?P<id>{IDENTIFIER})={IDENTIFIER}\.randomUUID\(\),'
            rf'(?:(?P<ext>{IDENTIFIER})={IDENTIFIER}\.extname\((?P=dl)\.suggestedFilename\(\)\)\.toLowerCase\(\),)?'
            rf'(?P<dest>{IDENTIFIER})={IDENTIFIER}\.join\(downloadDir\((?P=tab)\),'
            r'(?(ext)/\^\\\.\[a-z0-9\]\{1,10\}\$/\.test\((?P=ext)\)\?`\$\{(?P=id)\}\$\{(?P=ext)\}`:)(?P=id)\)'
            r'[\s\S]{0,400}?await )(?P=dl)\.saveAs\((?P=dest)\)'
        ),
        lambda match: (
            f'{match["prefix"]}__t3PreviewSaveDownload({match["dl"]},{match["dest"]})'
        ),
    ),
    (
        re.compile(
            rf'(?P<prefix>globalThis\.__t3Recorder\.download\(\)\)\]\);if\(await )'
            rf'(?P<dl>{IDENTIFIER})\.saveAs\((?P<dest>{IDENTIFIER})\),'
        ),
        lambda match: (
            f'{match["prefix"]}__t3PreviewSaveDownload({match["dl"]},{match["dest"]}),'
        ),
    ),
)
ANDROID_DURATION_PATTERN = re.compile(
    r'const SCREENSHOT_TIMEOUT = (?P<seconds>seconds(?:\$\d+)?)\(20\);'
)
MINIFIED_ANDROID_DURATION_PATTERN = re.compile(
    rf'\b(?P<screenshot>{IDENTIFIER})=(?P<seconds>{IDENTIFIER})\(20\),'
    rf'(?P<shutdown>{IDENTIFIER})=(?P=seconds)\(45\),'
)
ANDROID_MISSING_SDK_BEFORE = (
    "Android SDK was not found. Install it with Android Studio or set ANDROID_HOME to your SDK directory."
)
ANDROID_MISSING_SDK_BEFORE_013 = (
    "Android SDK was not found. Install it with Android Studio or set ANDROID_HOME on the SSH host."
)
ANDROID_MISSING_SDK_AFTER = (
    "Android SDK is missing in this Flatpak. Check it with: "
    "flatpak run --command=t3code-android-diagnostics com.t3tools.t3code. "
    "Install with: flatpak run --command=t3code-android-setup com.t3tools.t3code "
    "--system-image 'system-images;android-36;google_apis;x86_64' "
    "(review and accept the SDK licenses when prompted)."
)
ANDROID_HUB_SPAWN_BEFORE = '\t\t\t\thubTool.entryPath,\n\t\t\t\t"--port",'
ANDROID_HUB_SPAWN_AFTER = (
    '\t\t\t\t...(hostPlatform === "linux" ? ["--import", "/app/lib/t3-android/device-hub.mjs"] : []),\n'
    + ANDROID_HUB_SPAWN_BEFORE
)
ANDROID_NODE_ARGS_BEFORE = '''const deviceHubNodeArgs = (entryPath, platform) => platform === "win32" ? [
	"--import",
	`data:text/javascript,${encodeURIComponent(WINDOWS_EMULATOR_PRELOAD)}`,
	entryPath
] : [entryPath];'''
ANDROID_NODE_ARGS_AFTER = '''const deviceHubNodeArgs = (entryPath, platform) => platform === "win32" ? [
	"--import",
	`data:text/javascript,${encodeURIComponent(WINDOWS_EMULATOR_PRELOAD)}`,
	entryPath
] : platform === "linux" ? ["--import", "/app/lib/t3-android/device-hub.mjs", entryPath] : [entryPath];'''
MINIFIED_ANDROID_NODE_ARGS_PATTERN = re.compile(
    rf'\bdeviceHubNodeArgs=\((?P<entry>{IDENTIFIER}),(?P<platform>{IDENTIFIER})\)=>'
    r'(?P=platform)===(?P<q1>["\'`])win32(?P=q1)\?\['
    r'(?P<q2>["\'`])--import(?P=q2),(?P<preload>`[^`]*`|"[^"]*"|\'[^\']*\'),(?P=entry)\]:'
    r'\[(?P=entry)\]'
)
ANDROID_SHUTDOWN_BEFORE = 'hubJson(request, HubActionResult, "shutdown")'
# Expo's Android shutdown waits up to 30 seconds after the console command.
ANDROID_SHUTDOWN_AFTER = 'hubJson(request, HubActionResult, "shutdown", device.platform === "android" ? seconds(45) : void 0)'
REVIEWED_EXPO_DEVICE_HUB_VERSION = "0.26.1"
EXPO_DEVICE_HUB_VERSION_PATTERN = re.compile(
    r'''(?P<key_quote>["'`])expo-device-hub(?P=key_quote)\s*:\s*'''
    r'''(?P<val_quote>["'`])(?P<version>\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?)(?P=val_quote)'''
)


def extract_expo_device_hub_version(source):
    """Return the unique expo-device-hub version pinned in the active runtime module."""
    matches = syntax_matches(source, EXPO_DEVICE_HUB_VERSION_PATTERN)
    if len(matches) != 1:
        raise ValueError(
            f"Android device patch expected exactly one expo-device-hub version pin; found {len(matches)}"
        )
    return matches[0]["version"]


def resolve_expo_device_hub_version(filename):
    """Resolve the active runtime module from an archive and return its expo-device-hub version."""
    resolved = resolve_archive(Path(filename))
    return extract_expo_device_hub_version(resolved["sources"][resolved["runtime"]])


def patch_android_device_operations(source):
    hub_version = extract_expo_device_hub_version(source)
    if hub_version != REVIEWED_EXPO_DEVICE_HUB_VERSION:
        raise ValueError(
            f"Android device patch expects reviewed expo-device-hub {REVIEWED_EXPO_DEVICE_HUB_VERSION}; "
            f"found {hub_version} (review android/device-hub.mjs and update its hashes)"
        )
    durations = syntax_matches(source, ANDROID_DURATION_PATTERN)
    minified_durations = [] if durations else syntax_matches(source, MINIFIED_ANDROID_DURATION_PATTERN)
    if len(durations) == 1 and not minified_durations:
        seconds_helper = durations[0]["seconds"]
        minified_shutdown_var = None
    elif not durations and len(minified_durations) == 1:
        seconds_helper = minified_durations[0]["seconds"]
        minified_screenshot_var = minified_durations[0]["screenshot"]
        minified_shutdown_var = minified_durations[0]["shutdown"]
        screenshot_timeout = re.compile(
            rf',{IDENTIFIER}\({re.escape(minified_screenshot_var)}\),'
            rf'{IDENTIFIER}\({IDENTIFIER}=>new {IDENTIFIER}\(\{{operation:'
            r'''(?P<quote>["'`])screenshot(?P=quote),'''
        )
        if len(syntax_matches(source, screenshot_timeout)) != 1:
            raise ValueError("Android device patch expected exactly one screenshot timeout use")
    else:
        raise ValueError("Android device patch expected exactly one duration helper")
    shutdown = ANDROID_SHUTDOWN_AFTER.replace("seconds(45)", seconds_helper + "(45)")
    messages = (ANDROID_MISSING_SDK_BEFORE, ANDROID_MISSING_SDK_BEFORE_013)
    message_pattern = re.compile(r'''(?P<quote>["'`])(?P<message>''' + "|".join(
        re.escape(message) for message in messages
    ) + r''')(?P=quote)''')
    # Keep the failure reason useful in both the original and 0.1.13+ source.
    message_matches = syntax_matches(source, message_pattern)
    if len(message_matches) != 1:
        raise ValueError("Android device patch expected exactly one missing-SDK reason")
    match = message_matches[0]
    quote = match["quote"]
    escaped = ANDROID_MISSING_SDK_AFTER.replace("\\", "\\\\").replace(quote, "\\" + quote)
    source = source[:match.start()] + quote + escaped + quote + source[match.end():]

    old_hub_sites = syntax_matches(source, re.compile(re.escape(ANDROID_HUB_SPAWN_BEFORE)))
    new_hub_sites = syntax_matches(source, re.compile(re.escape(ANDROID_NODE_ARGS_BEFORE)))
    minified_hub_sites = (
        [] if (old_hub_sites or new_hub_sites) else syntax_matches(source, MINIFIED_ANDROID_NODE_ARGS_PATTERN)
    )
    if len(old_hub_sites) == 1 and not new_hub_sites:
        source = apply_contracts(source, ((ANDROID_HUB_SPAWN_BEFORE, ANDROID_HUB_SPAWN_AFTER),),
                                 "Android device patch expected exactly one reviewed hub spawn site")
    elif not old_hub_sites and len(new_hub_sites) == 1:
        source = apply_contracts(source, ((ANDROID_NODE_ARGS_BEFORE, ANDROID_NODE_ARGS_AFTER),),
                                 "Android device patch expected exactly one reviewed Node argument helper")
    elif len(minified_hub_sites) == 1:
        source = apply_pattern_contracts(
            source,
            ((
                MINIFIED_ANDROID_NODE_ARGS_PATTERN,
                lambda match: (
                    f'deviceHubNodeArgs=({match["entry"]},{match["platform"]})=>'
                    f'{match["platform"]}==={match["q1"]}win32{match["q1"]}?'
                    f'[{match["q2"]}--import{match["q2"]},{match["preload"]},{match["entry"]}]:'
                    f'{match["platform"]}==="linux"?'
                    f'["--import","/app/lib/t3-android/device-hub.mjs",{match["entry"]}]:'
                    f'[{match["entry"]}]'
                ),
            ),),
            "Android device patch expected exactly one reviewed Node argument helper",
        )
    else:
        raise ValueError("Android device patch expected exactly one reviewed hub site")

    old_shutdown_sites = syntax_matches(source, re.compile(re.escape(ANDROID_SHUTDOWN_BEFORE)))
    if len(old_shutdown_sites) == 1 and minified_shutdown_var is None:
        source = apply_contracts(source, ((ANDROID_SHUTDOWN_BEFORE, shutdown),),
                                 "Android device patch expected exactly one reviewed shutdown site")
    elif not old_shutdown_sites and minified_shutdown_var is None:
        # v0.1.13 moved the timeout into DeviceHubOperations and already uses
        # 45 seconds for Android shutdowns, so that behavior needs no rewrite.
        timeout = syntax_matches(
            source,
            re.compile(r"const ANDROID_SHUTDOWN_TIMEOUT = " + re.escape(seconds_helper) + r"\(45\);"),
        )
        use = syntax_matches(source, re.compile(r"ANDROID_SHUTDOWN_TIMEOUT\)\.pipe\(catch_\(\(cause\) => emulatorExited\("))
        if len(timeout) != 1 or len(use) != 1:
            raise ValueError("Android device patch expected exactly one reviewed shutdown site")
    elif not old_shutdown_sites and minified_shutdown_var is not None:
        use = syntax_matches(
            source,
            re.compile(
                rf'postShutdown\([^)]*,{re.escape(minified_shutdown_var)}\)'
                rf'\.pipe\({IDENTIFIER}\({IDENTIFIER}=>emulatorExited\('
            ),
        )
        if len(use) != 1:
            raise ValueError("Android device patch expected exactly one reviewed shutdown site")
    else:
        raise ValueError("Android device patch expected exactly one reviewed shutdown site")
    return source

# T3 0.1.11 already keeps check delivery independent of comment API failures.
# The installed runtime test retains those regression cases without a patch.

PR_WATCH_SETTLED = (
    '\t\tconst settled = failed.length === 0 && awaitingApproval.length === 0 && checks.every((check) => check.status !== "pending");\n'
    '\t\towedChecks = owed;'
)
PR_WATCH_OWED_BEFORE_013 = (
    '\t\tconst owed = passedNow && passed ? checks.filter((check) => check.required !== true && owedChecks.includes(check.name)).map((check) => check.name) : [];\n'
)
PR_WATCH_OWED_BEFORE_014 = (
    '\t\tconst owed = !gateFailed && told.length > 0 ? checks.filter((check) => check.required !== true && owedChecks.includes(check.name)).map((check) => check.name) : [];\n'
)

# Upstream waits for optional checks that were pending when the required ones
# passed, but stays silent if any optional check failed, and never adds jobs that
# appear later (behind `needs:`). Change only those two conditions: upstream's own
# `settled`, pruning and clearing also drive its baseline and failure wakes.
PR_WATCH_COMPLETION_REPLACEMENTS = (
    (
        PR_WATCH_SETTLED,
        PR_WATCH_SETTLED,
    ),
    (
        '\t\t} else if (settled && owed.length > 0) {\n'
        '\t\t\tchanges.push({\n'
        '\t\t\t\tkind: "checks-passed",\n'
        '\t\t\t\tcount: checks.length,\n'
        '\t\t\t\trequired: false\n'
        '\t\t\t});',
        '\t\t} else if (passedNow && owed.length > 0 && !checks.some((check) => owed.includes(check.name) && (check.status === "pending" || check.status === "action-required"))) {\n'
        '\t\t\tchanges.push({\n'
        '\t\t\t\tkind: "remaining-checks-finished",\n'
        '\t\t\t\tchecks: checks.filter((check) => owed.includes(check.name) || isFailedCheck(check))\n'
        '\t\t\t});',
    ),
    (
        (PR_WATCH_OWED_BEFORE_013, PR_WATCH_OWED_BEFORE_014),
        lambda match: match[0].replace(
            'owedChecks.includes(check.name))',
            '(owedChecks.includes(check.name) || passedNow && check.status === "pending"))',
        ),
    ),
    (
        '\tcase "checks-passed": return [',
        '\tcase "remaining-checks-finished": return [\x60- Remaining checks finished${context.commit}. Required checks passed.\x60, '
        '...change.checks.map((check) => \x60  - ${check.name}: ${check.status}\x60)];\n'
        '\tcase "checks-passed": return [',
    ),
    (
        '\t"checks-passed": "checks passed",',
        '\t"remaining-checks-finished": "remaining checks finished",\n'
        '\t"checks-passed": "checks passed",',
    ),
)


MINIFIED_PR_WATCH_COMPLETION_CONTRACTS = (
    (
        re.compile(
            rf'(?P<gateFailed>{IDENTIFIER})=(?P<gate>{IDENTIFIER})\.some\((?P<isFailed>{IDENTIFIER})\),'
            rf'(?P<newGate>{IDENTIFIER})={IDENTIFIER}\.some\((?P<c0>{IDENTIFIER})=>!(?P<known>{IDENTIFIER})\.includes\((?P=c0)\)\),'
            rf'(?P<owed>{IDENTIFIER})=!(?P=gateFailed)&&(?P=known)\.length>0\?'
            rf'(?P<checks>{IDENTIFIER})\.filter\((?P<c1>{IDENTIFIER})=>(?P=c1)\.required!==!0&&'
            rf'(?P<owedChecks>{IDENTIFIER})\.includes\((?P=c1)\.name\)\)\.map\((?P<c2>{IDENTIFIER})=>(?P=c2)\.name\):\[\],'
            rf'(?P<settled>{IDENTIFIER})=(?P<failed>{IDENTIFIER})\.length===0&&(?P<awaiting>{IDENTIFIER})\.length===0&&'
            rf'(?P=checks)\.every\((?P<c3>{IDENTIFIER})=>(?P=c3)\.status!==(?P<q1>["\'`])pending(?P=q1)\);'
            # v0.1.18 keeps the owed list while an approval hold is known, and
            # its passed branch is a block, not a single expression statement.
            rf'if\((?P=owedChecks)=(?P<keepOwed>!(?P=gateFailed)&&(?P=known)\.length>0&&'
            r'(?P=awaiting)\.length>0\?(?P=owedChecks):)?(?P=owed),'
            rf'(?P<passedNow>{IDENTIFIER})&&\((?P=known)\.length===0\|\|(?P=newGate)\)\)'
            r'(?:\{(?:[^{}]|\{[^{}]*\})*\}|[^;]+;)'
            rf'(?P<finished>else if\((?P=settled)&&(?P=owed)\.length>0\)(?P<changes>{IDENTIFIER})\.push\(\{{'
            r'kind:(?P<q2>["\'`])checks-passed(?P=q2),count:(?P=checks)\.length,required:!1\}\),)(?P=owedChecks)=\[\];'
        ),
        lambda match: match[0].replace(
            f'{match["owedChecks"]}.includes({match["c1"]}.name))',
            f'({match["owedChecks"]}.includes({match["c1"]}.name)||'
            # A workflow hold can mask a passed gate. The outer guard excludes failures.
            + (f'({match["passedNow"]}||{match["awaiting"]}.length>0&&'
               f'{match["gate"]}.every(__gate=>__gate.status!=="pending"))'
               if match["keepOwed"] else match["passedNow"])
            + f'&&{match["c1"]}.status==="pending"))',
        ).replace(
            # Keep previously owed names and late arrivals throughout an approval hold.
            f'?{match["owedChecks"]}:{match["owed"]},',
            f'?[...new Set([...{match["owedChecks"]},...{match["owed"]}])]:{match["owed"]},',
            1 if match["keepOwed"] else 0,
        ).replace(
            match["finished"],
            f'else if({match["passedNow"]}&&{match["owed"]}.length>0&&'
            # Like upstream's own settled wake, wait while a known hold is open.
            + (f'{match["awaiting"]}.length===0&&' if match["keepOwed"] else '')
            + f'!{match["checks"]}.some(__check=>'
            f'{match["owed"]}.includes(__check.name)&&(__check.status==="pending"||__check.status==="action-required")))'
            f'{match["changes"]}.push({{kind:"remaining-checks-finished",'
            f'checks:{match["checks"]}.filter(__check=>'
            f'{match["owed"]}.includes(__check.name)||{match["isFailed"]}(__check))}}),'
        ),
    ),
    (
        re.compile(
            r'(?P<case>case(?P<q1>["\'`])checks-passed(?P=q1):return\[)'
            rf'(?P<q2>["\'`])- All \$\{{(?P<chg>{IDENTIFIER})\.count\}} '
            r'\$\{(?P=chg)\.required\?(?P<q3>["\'`])required (?P=q3):(?P<q4>["\'`])(?P=q4)\}'
            r'\$\{(?P=chg)\.count===1\?(?P<q5>["\'`])check(?P=q5):(?P<q6>["\'`])checks(?P=q6)\} '
            rf'passed\$\{{(?P<ctx>{IDENTIFIER})\.commit\}}\.(?P=q2)\]'
        ),
        lambda match: (
            f'case"remaining-checks-finished":return['
            f'`- Remaining checks finished${{{match["ctx"]}.commit}}. Required checks passed.`,'
            f'...{match["chg"]}.checks.map(__check=>`  - ${{__check.name}}: ${{__check.status}}`)];'
            f'{match["case"]}{match["q2"]}- All ${{{match["chg"]}.count}} '
            f'${{{match["chg"]}.required?{match["q3"]}required {match["q3"]}:{match["q4"]}{match["q4"]}}}'
            f'${{{match["chg"]}.count===1?{match["q5"]}check{match["q5"]}:{match["q6"]}checks{match["q6"]}}} '
            f'passed${{{match["ctx"]}.commit}}.{match["q2"]}]'
        ),
    ),
    (
        re.compile(r'(?P<entry>(?P<q1>["\'`])checks-passed(?P=q1):(?P<q2>["\'`])checks passed(?P=q2),)'),
        lambda match: f'"remaining-checks-finished":"remaining checks finished",{match["entry"]}',
    ),
)


def patch_pr_watch_completion(source):
    if syntax_matches(source, re.compile(re.escape(PR_WATCH_COMPLETION_REPLACEMENTS[0][0]))):
        return apply_contracts(source, PR_WATCH_COMPLETION_REPLACEMENTS,
                               "PR watch patch expected exactly one reviewed completion site")
    return apply_pattern_contracts(
        source,
        MINIFIED_PR_WATCH_COMPLETION_CONTRACTS,
        "PR watch patch expected exactly one reviewed completion site",
    )


PR_WATCH_GOAL_BEFORE = (
    '\t\tconst commandNotice = noticeKind === "command" && command.creationSource === "server";\n'
    '\t\tif (!freshContext && command.steerFollowUpOfRunId === void 0 && !isSlashCommand(command) && '
    '(delegatedCompletion !== void 0 ? '
    'delegatedCompletion.taskIds.every((id) => projection.subagents.find((task) => '
    'task.id === id)?.completionWake === "always") : noticeKind === "delegated_task" || commandNotice)) {'
)
PR_WATCH_GOAL_AFTER = (
    '\t\tconst commandNotice = noticeKind === "command" && command.creationSource === "server";\n'
    '\t\tconst prWatchNotice = noticeKind === "monitor" && command.creationSource === "server" '
    '&& command.messageId.startsWith("message:pr-watch:");\n'
    '\t\tconst goalNotice = commandNotice || prWatchNotice;\n'
    '\t\tif (!freshContext && command.steerFollowUpOfRunId === void 0 && !isSlashCommand(command) && '
    '(delegatedCompletion !== void 0 ? '
    'delegatedCompletion.taskIds.every((id) => projection.subagents.find((task) => '
    'task.id === id)?.completionWake === "always") : noticeKind === "delegated_task" || goalNotice)) {'
)
PR_WATCH_GOAL_GATE_BEFORE = '(!commandNotice || providerThread.goal?.status === "active")'
PR_WATCH_GOAL_GATE_AFTER = '(!goalNotice || providerThread.goal?.status === "active")'
PR_WATCH_GOAL_UPSTREAM_PATTERN = re.compile(
    rf'(?:const|let)\s+(?P<kind>{IDENTIFIER})=(?P<cmd>{IDENTIFIER})\.notification\?\.source\.kind,'
    rf'(?P<goalNotice>{IDENTIFIER})=(?P=cmd)\.creationSource===(?P<q1>["\'`])server(?P=q1)&&'
    r'\((?P=kind)===(?P<q2>["\'`])command(?P=q2)\|\|(?P=cmd)\.notification\?\.source\.kind==='
    r'(?P<q3>["\'`])monitor(?P=q3)&&(?P=cmd)\.notification\.source\.pullRequest!==void 0\);'
)
PR_WATCH_GOAL_GATE_UPSTREAM_PATTERN = re.compile(
    rf'\(!(?P<goalNotice>{IDENTIFIER})\|\|{IDENTIFIER}\.goal\?\.status===(?P<q>["\'`])active(?P=q)\)'
)


def patch_pr_watch_delivery(source):
    if syntax_matches(source, re.compile(re.escape(PR_WATCH_GOAL_BEFORE))):
        return apply_contracts(source, (
            (PR_WATCH_GOAL_BEFORE, PR_WATCH_GOAL_AFTER),
            (PR_WATCH_GOAL_GATE_BEFORE, PR_WATCH_GOAL_GATE_AFTER),
        ), "PR watch delivery patch expected exactly one reviewed routing site")
    # Upstream v0.1.15 (#50303) routes monitor notifications with .pullRequest
    # into active goals without a messageId rewrite. Verify the contract is intact.
    goal_matches = syntax_matches(source, PR_WATCH_GOAL_UPSTREAM_PATTERN)
    gate_matches = syntax_matches(source, PR_WATCH_GOAL_GATE_UPSTREAM_PATTERN)
    if (
        len(goal_matches) != 1
        or len(gate_matches) != 1
        or goal_matches[0]["goalNotice"] != gate_matches[0]["goalNotice"]
    ):
        raise ValueError("PR watch delivery patch expected exactly one reviewed routing site")
    return source


def _verify_minified_patched_server(source):
    checks = (
        re.compile(re.escape(MINIFIED_ADAPTER_IMPORT)),
        PATCHED_MINIFIED_PREVIEW_SPAWN_PATTERN,
        re.compile(rf'\bloadPlaywright=\(\)=>__t3PreviewIsolatedPlaywright\({IDENTIFIER}\((?P<q>["\'`])playwright-core(?P=q)\)\)'),
        re.compile(rf'\{{executable:(?P<q1>["\'`]){re.escape(HELPER)}(?P=q1),env:{IDENTIFIER},args:\[`--t3-browser-executable=\$\{{{IDENTIFIER}\}}`,(?P<q2>["\'`])--disable-gpu(?P=q2),'),
    )
    for pattern in checks:
        if len(syntax_matches(source, pattern)) != 1:
            raise ValueError("Installed preview patch is incomplete")
    if len(syntax_matches(source, re.compile(r'\bawait __t3PreviewStageUploads\('))) != 3:
        raise ValueError("Installed preview patch is incomplete")
    if len(syntax_matches(source, re.compile(r'\bawait __t3PreviewSaveDownload\('))) != 2:
        raise ValueError("Installed preview patch is incomplete")
    for forbidden in (
        re.compile(r'\.setInputFiles\(\[\.\.\.'),
        re.compile(r'\.chooser\.setFiles\((?!await __t3PreviewStageUploads\()'),
        re.compile(r'\.saveAs\('),
    ):
        if syntax_matches(source, forbidden):
            raise ValueError("Installed preview patch is incomplete")


def patch_server(source):
    unminified = syntax_matches(source, PREVIEW_SPAWN_PATTERN)
    if len(unminified) == 1:
        match = unminified[0]
        replacement = (
            f'spawner.spawn({match["command"]}("{HELPER}", [\n'
            '\t\t`--t3-browser-executable=${input.executable}`,\n\t\t"--headless=new",'
        )
        source = source[:match.start()] + replacement + source[match.end():]
        source = apply_contracts(source, REPLACEMENTS,
                                 "Preview patch expected exactly one launch/transfer site")
        imports = 'import { isolatedPlaywright, stageUploads, saveDownload } from "/app/lib/t3-preview/adapter.mjs";\n'
    else:
        minified = syntax_matches(source, MINIFIED_PREVIEW_SPAWN_PATTERN)
        if len(minified) != 1:
            raise ValueError("Preview patch expected exactly one headless browser launch site")
        source = apply_pattern_contracts(
            source, MINIFIED_SERVER_CONTRACTS,
            "Preview patch expected exactly one launch/transfer site",
        )
        imports = MINIFIED_ADAPTER_IMPORT + "\n"
        if source.startswith("#!"):
            first, rest = source.split("\n", 1)
            result = first + "\n" + imports + rest
        else:
            result = imports + source
        _verify_minified_patched_server(result)
        return result
    if source.startswith("#!"):
        first, rest = source.split("\n", 1)
        return first + "\n" + imports + rest
    return imports + source


def read_header(stream):
    sizes = struct.unpack("<4I", stream.read(16))
    if sizes[0] != 4 or sizes[3] > 16 * 1024 * 1024:
        raise ValueError("Invalid asar header")
    return json.loads(stream.read(sizes[3])), 8 + sizes[1]


def entries(header, prefix=""):
    for name, entry in header.get("files", {}).items():
        filename = f"{prefix}/{name}" if prefix else name
        if "files" in entry:
            yield from entries(entry, filename)
        elif "offset" in entry:
            yield filename, entry


def read_archive_modules(filename):
    """Read compiled server modules without executing their code."""
    modules = {}
    with Path(filename).open("rb") as stream:
        header, payload = read_header(stream)
        for name, entry in entries(header):
            if not name.startswith(MODULE_ROOT) or not name.endswith(".mjs"):
                continue
            stream.seek(payload + int(entry["offset"]))
            data = stream.read(entry["size"])
            if len(data) != entry["size"]:
                raise ValueError(f"Truncated server module: {name}")
            modules[name] = data.decode("utf-8")
    return modules


_WORD = re.compile(IDENTIFIER)
_REGEX_PREFIX = frozenset((
    None, "=", "(", "[", "{", "${", ",", ";", ":", "!", "?", "&", "|", "+", "-",
    "*", "%", "~", "<", ">", "return", "throw", "case", "yield", "await", "default",
    "typeof", "void", "delete", "in", "of", "instanceof", "else", "do", "...",
    "}block", ")control",
))
# A ``{`` after these tokens opens an object literal or import/export list;
# after anything else (``)``, ``=>``, ``;``, ``else``, a class name, ...) it
# opens a block, and a ``/`` after the closing ``}`` starts a regex.
_EXPRESSION_BRACE_PREFIX = (
    _REGEX_PREFIX - {None, "{", ";", ">", "else", "do", "}block", ")control"}
) | {"import", "export"}
# A ``/`` straight after the ``)`` closing these statement headers starts a
# regex as the statement body, e.g. ``for(let e of t)/^x/.test(e)&&...``.
_CONTROL_KEYWORDS = frozenset(("if", "for", "while", "with"))
# After these tokens ``function`` or ``class`` starts an expression, so a ``/``
# after its body divides, e.g. ``const n=function(){}/2``. Elsewhere it starts
# a declaration, whose body ends like any other block.
_FUNCTION_EXPRESSION_PREFIX = (
    _REGEX_PREFIX - {None, "{", ";", "else", "do", "default", "}block", ")control"}
) | {"new", "extends"}
_JS_GAP = r"(?:\s|/\*(?:[^*]|\*(?!/))*\*/|//[^\n]*\n)"
# The lookaheads leave out property names and import/export specifiers.
_FUNCTION_OR_CLASS = re.compile(
    rf"(?:async{_JS_GAP}+function|function|class)(?![\w$])(?!{_JS_GAP}*(?:[:,}}=]|as(?![\w$])))"
)


def _quoted_end(source, start, quote):
    index = start + 1
    while index < len(source):
        if source[index] == "\\":
            index += 2
        elif source[index] == quote:
            return index + 1
        else:
            index += 1
    raise ValueError("Unterminated JavaScript literal while resolving module imports")


def _scan_template_segment(source, start, nesting, *, from_backtick):
    """Scan a template literal segment from opening `` ` `` or closing `` } ``."""
    index = start + 1
    while index < len(source):
        if source[index] == "\\":
            index += 2
        elif source[index] == "`":
            kind = "static_template" if from_backtick else "template_tail"
            return kind, source[start + 1:index], start, index + 1
        elif source.startswith("${", index):
            nesting.append("${")
            kind = "template_head" if from_backtick else "template_middle"
            return kind, source[start + 1:index], start, index + 2
        else:
            index += 1
    raise ValueError("Unterminated JavaScript literal while resolving module imports")


def _next_js_token(source, index, previous, nesting):
    """Read enough JavaScript lexical structure to ignore non-code imports.

    This reads the bundler's literal ESM imports; it does not evaluate dynamic
    expressions. Template text segments, comments, quoted strings, and regular
    expressions cannot manufacture an import edge, while expressions inside
    ``${...}`` are tokenized normally. ``nesting`` records every open
    ``${``, ``{`` and ``(`` and what kind it is, so a closing ``}`` either
    resumes a template or ends a block or object literal, and ``)`` ends a
    statement header or an expression. A ``/`` after a block or statement
    header starts a regex; after an object literal or expression it divides.
    A function or class expression adds ``value_body`` until its body opens.
    """
    while index < len(source):
        char = source[index]
        if char.isspace():
            index += 1
        elif source.startswith("//", index) or (index == 0 and source.startswith("#!")):
            newline = source.find("\n", index + 2)
            index = len(source) if newline == -1 else newline + 1
        elif source.startswith("/*", index):
            end = source.find("*/", index + 2)
            if end == -1:
                raise ValueError("Unterminated JavaScript comment")
            index = end + 2
        else:
            break
    if index == len(source):
        if "${" in nesting:
            raise ValueError("Unterminated template expression while resolving module imports")
        return "end", "", index, index
    char = source[index]
    if char in "\"'":
        end = _quoted_end(source, index, char)
        return "string", source[index + 1:end - 1], index, end
    if char == "`":
        return _scan_template_segment(source, index, nesting, from_backtick=True)
    if char == "}" and nesting and nesting[-1] in ("${", "block", "expression"):
        opened = nesting.pop()
        if opened == "${":
            return _scan_template_segment(source, index, nesting, from_backtick=False)
        return ("block_end" if opened == "block" else "code"), "}", index, index + 1
    if char == "{":
        if nesting and nesting[-1] == "value_body":
            nesting[-1] = "expression"
        else:
            nesting.append("expression" if previous in _EXPRESSION_BRACE_PREFIX else "block")
        return "code", "{", index, index + 1
    if char == ")" and nesting and nesting[-1] in ("(", "(control"):
        opened = nesting.pop()
        return ("control_end" if opened == "(control" else "code"), ")", index, index + 1
    if char == "(":
        nesting.append("(control" if previous in _CONTROL_KEYWORDS else "(")
        return "code", "(", index, index + 1
    if char == "/" and previous in _REGEX_PREFIX:
        start = index
        index += 1
        character_class = False
        while index < len(source):
            char = source[index]
            if char == "\\":
                index += 2
                continue
            if char == "[":
                character_class = True
            elif char == "]":
                character_class = False
            elif char == "/" and not character_class:
                index += 1
                while index < len(source) and source[index].isalpha():
                    index += 1
                return "regex", source[start:index], start, index
            elif char in "\r\n":
                raise ValueError("Unsupported JavaScript regular expression while resolving imports")
            index += 1
        raise ValueError("Unterminated JavaScript regular expression")
    word = _WORD.match(source, index)
    if word:
        if previous in _FUNCTION_EXPRESSION_PREFIX and _FUNCTION_OR_CLASS.match(source, index):
            nesting.append("value_body")
        return "code", word.group(), index, word.end()
    for operator in ("...", "++", "--", "?."):
        if source.startswith(operator, index):
            return "code", operator, index, index + len(operator)
    return "code", char, index, index + 1


def _token_context(kind, value, previous):
    if kind in ("template_head", "template_middle"):
        return "${"
    if kind == "block_end":
        return "}block"
    if kind == "control_end":
        return ")control"
    if kind != "code" or (previous in (".", "?.") and _WORD.fullmatch(value)):
        return "<value>"
    return value


def _syntax_offsets(source, wanted):
    """Locate token starts, excluding lookalikes in comments and literals."""
    if not wanted:
        return set()
    last = max(wanted)
    found = set()
    index = 0
    previous = None
    nesting = []
    while index <= last and index < len(source):
        kind, value, start, index = _next_js_token(source, index, previous, nesting)
        if kind in (
            "code", "block_end", "control_end", "string", "static_template", "template_head",
        ) and start in wanted:
            found.add(start)
        previous = _token_context(kind, value, previous)
    return found


def _match_start(match):
    return match.start() + len(match[0]) - len(match[0].lstrip())


def syntax_matches(source, pattern):
    matches = list(pattern.finditer(source))
    starts = _syntax_offsets(source, {_match_start(match) for match in matches})
    return [match for match in matches if _match_start(match) in starts]


def _contract_pattern(before):
    if isinstance(before, tuple):
        return re.compile("|".join(re.escape(variant) for variant in before))
    return re.compile(re.escape(before))


def apply_pattern_contracts(source, contracts, error):
    """Apply unique regex code contracts together; ignore quoted lookalikes."""
    groups = [(list(pattern.finditer(source)), replacer) for pattern, replacer in contracts]
    starts = _syntax_offsets(source, {
        _match_start(match) for matches, _ in groups for match in matches
    })
    edits = []
    for matches, replacer in groups:
        matches = [match for match in matches if _match_start(match) in starts]
        if len(matches) != 1:
            raise ValueError(error)
        after = replacer(matches[0]) if callable(replacer) else replacer
        edits.append((matches[0].start(), matches[0].end(), after))
    edits.sort(reverse=True)
    boundary = len(source)
    for start, end, after in edits:
        if end > boundary:
            raise ValueError("Overlapping integration patch contracts")
        source = source[:start] + after + source[end:]
        boundary = start
    return source


def apply_contracts(source, replacements, error):
    """Apply exact, unique code contracts together; ignore quoted lookalikes."""
    return apply_pattern_contracts(
        source,
        [(_contract_pattern(before), after) for before, after in replacements],
        error,
    )


def module_imports(source):
    """Return literal static, re-export, and dynamic ESM dependencies."""
    dependencies = set()
    index = 0
    previous = None
    declaration = None
    candidate = None
    braces = 0
    nesting = []
    while index < len(source):
        kind, value, _, index = _next_js_token(source, index, previous, nesting)
        if declaration == "import":
            if kind == "string":
                dependencies.add(value)
                declaration = None
            elif kind == "code" and value == "(":
                declaration = "dynamic"
            elif kind == "code" and (value in ("{", "*") or _WORD.fullmatch(value)):
                declaration = "static"
                braces = int(value == "{")
            else:
                declaration = None
        elif declaration == "dynamic":
            candidate = value if kind in ("string", "static_template") else None
            declaration = "dynamic-end" if candidate is not None else None
        elif declaration == "dynamic-end":
            if kind == "code" and value in (")", ","):
                dependencies.add(candidate)
            declaration = None
        elif declaration == "export":
            declaration = "static" if kind == "code" and value in ("{", "*") else None
            braces = int(value == "{")
        elif declaration == "static":
            if kind == "code" and value == "{":
                braces += 1
            elif kind in ("code", "block_end") and value == "}":
                braces -= 1
            elif kind == "code" and value == "from" and braces == 0 and previous != "as":
                declaration = "from"
            elif kind == "code" and value == ";":
                declaration = None
            elif kind == "code" and value in ("import", "export") and braces == 0 and previous not in (".", "?."):
                declaration = value
        elif declaration == "from":
            if kind != "string":
                raise ValueError("Expected a literal module specifier after from")
            dependencies.add(value)
            declaration = None
        elif kind == "code" and value in ("import", "export") and previous not in (".", "?."):
            declaration = value
        previous = _token_context(kind, value, previous)
    return dependencies


def active_module_paths(modules, entry=ENTRYPOINT, _dependencies=None):
    """Follow literal imports from the packaged CLI, ignoring unused chunks."""
    if entry not in modules:
        raise ValueError(f"T3 server entrypoint is missing: {entry}")
    pending = [entry]
    active = set()
    dependencies = {} if _dependencies is None else _dependencies
    while pending:
        name = pending.pop()
        if name in active:
            continue
        active.add(name)
        if name not in dependencies:
            try:
                dependencies[name] = module_imports(modules[name])
            except ValueError as error:
                raise ValueError(f"Cannot resolve imports in {name}: {error}") from error
        for specifier in dependencies[name]:
            if not specifier.startswith("."):
                continue
            if "\\" in specifier or "?" in specifier or "#" in specifier:
                raise ValueError(f"Unsupported local module import in {name}: {specifier}")
            target = posixpath.normpath(posixpath.join(posixpath.dirname(name), specifier))
            if not target.startswith(MODULE_ROOT):
                raise ValueError(f"Server module import escapes its bundle: {target}")
            if target not in modules:
                raise ValueError(f"Server module dependency is missing: {target}")
            pending.append(target)
    return frozenset(active)


def _unique_module(modules, paths, anchors, label):
    patterns = [re.compile(re.escape(anchor)) if isinstance(anchor, str) else anchor for anchor in anchors]
    candidates = []
    for name in paths:
        source = modules[name]
        matches = [list(pattern.finditer(source)) for pattern in patterns]
        if not all(matches):
            continue
        starts = _syntax_offsets(source, {_match_start(match) for group in matches for match in group})
        if all(sum(_match_start(match) in starts for match in group) == 1 for group in matches):
            candidates.append(name)
    if len(candidates) != 1:
        raise ValueError(f"Expected exactly one active {label} module; found {len(candidates)}")
    return candidates[0]


def _is_object_property_key(source, match):
    before = match.start() - 1
    while before >= 0 and source[before].isspace():
        before -= 1
    after = match.end()
    while after < len(source) and source[after].isspace():
        after += 1
    return before >= 0 and source[before] in ("{", ",") and after < len(source) and source[after] == ":"


def _check_browser_boundaries(modules, paths, server):
    # Matching the old sites must not silently accept a newly added, separate
    # Playwright loader or native headless launch in the same server graph.
    playwright_pattern = re.compile(
        r'''(?P<quote>["'`])(?:playwright|playwright-core|playwright-chromium)(?P=quote)'''
    )
    playwright_owners = [
        name
        for name in paths
        for match in syntax_matches(modules[name], playwright_pattern)
        if not _is_object_property_key(modules[name], match)
    ]
    if playwright_owners != [server]:
        raise ValueError("Expected exactly one reviewed Playwright dependency boundary in the live server")

    headless_pattern = re.compile(r'''(?P<quote>["'`])--headless(?:=[^"'`]*)?(?P=quote)''')
    reviewed_cli_launches = [
        (name, match.start("flag"))
        for name in paths
        for match in syntax_matches(modules[name], COPILOT_CLI_HEADLESS_PATTERN)
        if len(syntax_matches(modules[name], COPILOT_CLI_LAUNCHER_PATTERN)) == 1
    ]
    if len(reviewed_cli_launches) > 1:
        raise ValueError("Expected at most one reviewed Copilot CLI native headless launch boundary")
    headless_owners = [
        name
        for name in paths
        for match in syntax_matches(modules[name], headless_pattern)
        if (name, match.start()) not in reviewed_cli_launches
    ]
    if headless_owners != [server]:
        raise ValueError("Expected exactly one reviewed native headless launch boundary in the live server")


def resolve_modules(modules):
    """Share the live module/source map with disposable runtime instrumentation."""
    dependencies = {}
    active = active_module_paths(modules, _dependencies=dependencies)
    # Up to v0.1.17 the server module exports ``runServer``; from v0.1.18 it
    # exports ``layerApplication``, which ``serverCommand`` imports lazily.
    server = _unique_module(modules, active, (
        re.compile(
            rf"\bexport\s*\{{(?:[^}}]*[,\s])?(?:{IDENTIFIER}\s+as\s+)?(?:runServer|layerApplication)"
            rf"(?:[,\s][^}}]*)?\}}"
        ),
        re.compile(r"\bloadPlaywright\s*=\s*\(\)\s*=>"),
        ACTIVE_PREVIEW_SPAWN_PATTERN,
    ), "preview server")
    server_source = modules[server]
    if syntax_matches(server_source, PATCHED_PREVIEW_SPAWN_PATTERN):
        # Installed archives may already be patched. Treat that as one
        # complete contract: a rewritten spawn with missing isolation or
        # transfer rewrites must not pass the installed resolver.
        adapter_import = (
            'import { isolatedPlaywright, stageUploads, saveDownload } '
            'from "/app/lib/t3-preview/adapter.mjs";'
        )
        if len(syntax_matches(server_source, re.compile(re.escape(adapter_import)))) != 1:
            raise ValueError("Installed preview patch is incomplete")
        for _, replacement in REPLACEMENTS:
            if len(syntax_matches(server_source, re.compile(re.escape(replacement)))) != 1:
                raise ValueError("Installed preview patch is incomplete")
    elif syntax_matches(server_source, PATCHED_MINIFIED_PREVIEW_SPAWN_PATTERN):
        _verify_minified_patched_server(server_source)
    # A second runtime is also reachable through local CLI commands. Only the
    # runtime actually imported by the selected server can carry these patches.
    server_paths = active_module_paths(modules, server, _dependencies=dependencies)
    _check_browser_boundaries(modules, server_paths, server)
    # v0.1.18 adds a second ``x=y.notification?.source.kind`` read in
    # reportsBackgroundWork (``let u=t.notification?.source.kind;return ...``);
    # only the routing site counts.
    runtime = _unique_module(modules, server_paths, (
        re.compile(
            rf"\b{IDENTIFIER}\s*=\s*{IDENTIFIER}\.notification\?\.source\.kind\b(?!\s*;\s*return\b)"
        ),
        re.compile(r"\bmakeDeviceHubOperations\s*="),
    ), "PR watch / Android runtime")
    # Up to v0.1.17 the PR watch evaluation lives in the runtime module; from
    # v0.1.18 it is a separate pullRequestWatch chunk.
    pr_watch = _unique_module(modules, server_paths, (
        "function evaluatePullRequestWatch(",
    ), "PR watch evaluation")
    return {
        "server": server, "runtime": runtime, "pr_watch": pr_watch,
        "active_paths": active, "sources": modules,
    }


def resolve_archive(filename):
    return resolve_modules(read_archive_modules(filename))


def rewrite_archive(filename, replacements):
    temporary = filename.with_name(filename.name + ".preview-patch")
    try:
        with filename.open("rb") as source:
            header, payload = read_header(source)
            files = sorted(entries(header), key=lambda item: int(item[1]["offset"]))
            offset = 0
            originals = []
            for name, entry in files:
                originals.append((name, int(entry["offset"]), entry["size"]))
                if name in replacements:
                    data = replacements[name]
                    entry["size"] = len(data)
                    if "integrity" in entry:
                        block = entry["integrity"]["blockSize"]
                        entry["integrity"] = {
                            "algorithm": "SHA256", "hash": hashlib.sha256(data).hexdigest(),
                            "blockSize": block,
                            "blocks": [hashlib.sha256(data[i:i + block]).hexdigest() for i in range(0, len(data), block)],
                        }
                entry["offset"] = str(offset)
                offset += entry["size"]
            encoded = json.dumps(header, separators=(",", ":"), ensure_ascii=False).encode()
            padding = b"\0" * (-(4 + len(encoded)) % 4)
            header_size = 4 + len(encoded) + len(padding)
            with temporary.open("wb") as target:
                target.write(struct.pack("<4I", 4, header_size + 4, header_size, len(encoded)))
                target.write(encoded + padding)
                for name, old_offset, size in originals:
                    if name in replacements:
                        target.write(replacements[name])
                    else:
                        source.seek(payload + old_offset)
                        remaining = size
                        while remaining:
                            data = source.read(min(remaining, 1024 * 1024))
                            if not data:
                                raise ValueError("Truncated asar payload")
                            target.write(data)
                            remaining -= len(data)
        shutil.copymode(filename, temporary)
        temporary.replace(filename)
    finally:
        temporary.unlink(missing_ok=True)


DESKTOP_NAME_BEFORE = b"com.t3tools.T3Code.desktop"
DESKTOP_NAME_AFTER = b"com.t3tools.t3code.desktop"


def rewrite_desktop_name(filename, *, check=False):
    """Rewrite Electron's desktop name in app.asar while updating file integrity."""
    archive = Path(filename)
    before_count = 0
    after_count = 0
    matched = []
    with archive.open("rb") as stream:
        header, payload = read_header(stream)
        for name, entry in entries(header):
            stream.seek(payload + int(entry["offset"]))
            data = stream.read(entry["size"])
            if len(data) != entry["size"]:
                raise ValueError(f"Truncated archive entry: {name}")
            count = data.count(DESKTOP_NAME_BEFORE)
            after_count += data.count(DESKTOP_NAME_AFTER)
            if count:
                before_count += count
                matched.append((name, data))
    if before_count != 1:
        raise ValueError(
            f"Desktop name rewrite expected exactly one {DESKTOP_NAME_BEFORE.decode()!r} in archive; "
            f"found {before_count}"
        )
    if after_count != 0:
        raise ValueError(
            f"Desktop name rewrite found unexpected {DESKTOP_NAME_AFTER.decode()!r} in archive; "
            f"found {after_count}"
        )
    if not check:
        target_name, data = matched[0]
        rewrite_archive(archive, {target_name: data.replace(DESKTOP_NAME_BEFORE, DESKTOP_NAME_AFTER)})
    return matched[0][0]


def read_archive_entry(filename, entry_name):
    """Read a single UTF-8 file from an app.asar archive without executing it."""
    with Path(filename).open("rb") as stream:
        header, payload = read_header(stream)
        for name, entry in entries(header):
            if name != entry_name:
                continue
            stream.seek(payload + int(entry["offset"]))
            data = stream.read(entry["size"])
            if len(data) != entry["size"]:
                raise ValueError(f"Truncated archive entry: {name}")
            return data.decode("utf-8")
    return None


def patch_desktop_paint(source):
    """Wake a stalled Wayland compositor without showing the host window."""
    before = (
        "const inFlight = nativeCaptures.get(webContents) ?? 0;\n"
        "\t\tif (inFlight < PAINT_NUDGE_IN_FLIGHT) {"
    )
    # A minimized host can stop compositing even after T3 disables throttling.
    # Keep the host request independent of the two potentially stuck guest
    # captures. All tabs in a window share one pending request, with no pixels
    # forwarded to the viewer. T3's existing nudge loop owns retry and teardown.
    wake_host = """const host = webContents.hostWebContents;
\t\tif (host && !host.isDestroyed() && !nativeCaptures.has(host)) {
\t\t\tnativeCaptures.set(host, 1);
\t\t\tconst release = () => nativeCaptures.delete(host);
\t\t\thost.capturePage({ x: 0, y: 0, width: 1, height: 1 }, { stayHidden: true }).then(release, release);
\t\t}
\t\t"""
    return apply_contracts(source, [(before, wake_host + before)],
                           "Desktop preview paint patch expected exactly one nudge site")


def patch_desktop_safe_storage(source):
    """Wrap ElectronSafeStorage with the Flatpak Secret Portal fallback."""
    matches = syntax_matches(source, DESKTOP_SAFE_STORAGE_PATTERN)
    if len(matches) != 1:
        raise ValueError(
            f"Secret storage patch expected exactly one ElectronSafeStorage service; found {len(matches)}"
        )
    match = matches[0]
    electron_id = match["electron"]
    block = match.group(0)
    target = f"{electron_id}.safeStorage."
    if block.count(target) != 4:
        raise ValueError(
            f"Secret storage patch expected 4 safeStorage method calls; found {block.count(target)}"
        )
    rewritten_block = (
        f'const __t3SafeStorage = require("{SAFE_STORAGE_HELPER}").wrapSafeStorage({electron_id}.safeStorage);\n'
        + block.replace(target, "__t3SafeStorage.")
    )
    return source[:match.start()] + rewritten_block + source[match.end():]


def _run_patch_subsystems(sources, server, runtime, desktop_main=None, pr_watch=None):
    """Run Preview, PR watch, Android, and Secret storage patchers, collecting all failures.

    ``pr_watch`` names the module with the PR watch evaluation when it is not
    the runtime module itself (v0.1.18 and later).
    """
    if pr_watch is None:
        pr_watch = runtime
    errors = []
    server_patched = None
    try:
        server_patched = patch_server(sources[server])
    except (ValueError, KeyError, IndexError) as error:
        errors.append(f"Preview: {error}")

    patched_sources = {}
    try:
        patched_sources[pr_watch] = patch_pr_watch_completion(sources[pr_watch])
    except (ValueError, KeyError, IndexError) as error:
        errors.append(f"PR watch: {error}")
    try:
        patched_sources[runtime] = patch_pr_watch_delivery(
            patched_sources.get(runtime, sources[runtime])
        )
    except (ValueError, KeyError, IndexError) as error:
        errors.append(f"PR watch: {error}")

    try:
        patch_android_device_operations(sources[runtime])
    except (ValueError, KeyError, IndexError) as error:
        errors.append(f"Android: {error}")

    desktop_main_patched = None
    if desktop_main is None:
        errors.append(f"Secret storage: Missing desktop main module: {DESKTOP_MAIN}")
    else:
        try:
            desktop_main_patched = patch_desktop_safe_storage(desktop_main)
        except (ValueError, KeyError, IndexError) as error:
            errors.append(f"Secret storage: {error}")
        if desktop_main_patched is not None:
            try:
                desktop_main_patched = patch_desktop_paint(desktop_main_patched)
            except ValueError as error:
                errors.append(f"Preview: {error}")

    if errors:
        raise ValueError("\n".join(errors))

    patched_sources[runtime] = patch_android_device_operations(patched_sources[runtime])
    return {
        server: server_patched.encode(),
        **{name: source.encode() for name, source in patched_sources.items()},
        DESKTOP_MAIN: desktop_main_patched.encode(),
    }


def patch_archive(filename, *, check=False):
    archive = Path(filename)
    resolved = resolve_archive(archive)
    desktop_main = read_archive_entry(archive, DESKTOP_MAIN)
    # Resolve and validate every patch in memory first. A changed contract must
    # leave the complete original archive untouched, including its integrity.
    replacements = _run_patch_subsystems(
        resolved["sources"], resolved["server"], resolved["runtime"], desktop_main,
        resolved["pr_watch"],
    )
    if not check:
        rewrite_archive(archive, replacements)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Validate or apply Flatpak integration patches to T3 Code's app.asar."
    )
    parser.add_argument("archive", type=Path, help="Path to resources/app.asar")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate integration patches in memory without modifying the archive",
    )
    parser.add_argument(
        "--rewrite-desktop-name",
        action="store_true",
        help="Rewrite com.t3tools.T3Code.desktop to com.t3tools.t3code.desktop in app.asar",
    )
    parser.add_argument(
        "--print-expo-device-hub-version",
        action="store_true",
        help="Print the unique expo-device-hub version pinned in the active runtime module",
    )
    args = parser.parse_args(argv)
    if args.print_expo_device_hub_version and (args.check or args.rewrite_desktop_name):
        parser.error("--print-expo-device-hub-version cannot be combined with --check or --rewrite-desktop-name")
    try:
        if args.print_expo_device_hub_version:
            print(resolve_expo_device_hub_version(args.archive))
        elif args.rewrite_desktop_name:
            rewrite_desktop_name(args.archive, check=args.check)
        else:
            patch_archive(args.archive, check=args.check)
    except (OSError, ValueError, KeyError, IndexError, struct.error) as error:
        if args.print_expo_device_hub_version:
            sys.exit(f"expo-device-hub version lookup failed:\n{error}")
        action = "Desktop name rewrite" if args.rewrite_desktop_name else "Archive patch"
        mode = " check" if args.check else ""
        sys.exit(f"{action}{mode} failed:\n{error}")


if __name__ == "__main__":
    main()
