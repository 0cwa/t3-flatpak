#!/usr/bin/env bash
# Run on a Flatpak-capable host, under a disposable OS account or CI container.
set -euo pipefail

if [[ $# != 1 || ${T3_DISPOSABLE_ACCOUNT:-} != 1 ]]; then
    echo "Usage: T3_DISPOSABLE_ACCOUNT=1 bash $0 /path/to/t3code.flatpak" >&2
    echo 'Use a disposable OS account: a separate installation still shares app data.' >&2
    exit 2
fi
bundle=$(realpath -- "$1")
[[ -f "$bundle" ]]
tests_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
for tool in flatpak flatpak-builder python3; do
    command -v "$tool" >/dev/null
done

test_root=$(mktemp -d)
export FLATPAK_USER_DIR="$test_root/installation"
app=com.t3tools.t3code
android_fixture_id="t3-android-ci-${BASHPID}-${RANDOM}-${RANDOM}"
android_xdg_home="$HOME/.var/app/$app/data/$android_fixture_id"
android_fixture_owned=0
broken_link_path=""
shadow_codex_path=""
cleanup() {
    local result=$?
    trap - EXIT
    if [[ -n "$broken_link_path" ]]; then rm -f -- "$broken_link_path"; fi
    if [[ -n "$shadow_codex_path" ]]; then rm -f -- "$shadow_codex_path"; fi
    if [[ "$android_fixture_owned" == 1 ]]; then
        case "$android_xdg_home" in
            "$HOME/.var/app/$app/data"/t3-android-ci-*) rm -rf -- "$android_xdg_home" ;;
            *) echo "Refusing to remove unexpected Android fixture path: $android_xdg_home" >&2; result=1 ;;
        esac
    fi
    rm -rf -- "$test_root"
    exit "$result"
}
trap cleanup EXIT
if [[ -e "$android_xdg_home" || -L "$android_xdg_home" ]]; then
    echo "Android launcher fixture path already exists: $android_xdg_home" >&2
    exit 1
fi
extension=com.t3tools.t3code.Tools.Test
extension_branch=26.08
flatpak remote-add --user --if-not-exists flathub \
    https://dl.flathub.org/repo/flathub.flatpakrepo
flatpak install --user --noninteractive "$bundle"

bash "$tests_dir/run-pr-watch-check.sh"
bash "$tests_dir/run-antigravity-runtime-check.sh"
bash "$tests_dir/run-preview-browser-check.sh"

# Run the installed application's binaries, not the build SDK's copies.
flatpak run --user --command=sh "$app" -ec '
    for tool in make node npm corepack git gh glab tea; do
        "/app/bin/$tool" --version
    done
    /app/bin/ssh -V
'

# Verify the packaged helper's runtime dependencies and actual command wrappers.
flatpak run --user --command=sh "$app" -ec '
    test -x /app/bin/t3code-android-setup
    test -x /app/bin/t3code-android-diagnostics
    test -r /app/lib/t3-android/android_setup.py
    test -x /usr/bin/python3
    /usr/bin/python3 -c "import argparse, contextlib, fcntl, hashlib, os, pathlib, re, shutil, stat, subprocess, sys, tarfile, tempfile, urllib.error, urllib.request, uuid, xml.etree.ElementTree, zipfile"
'
flatpak run --user --command=t3code-android-setup "$app" --help >/dev/null
flatpak run --user --command=t3code-android-setup "$app" install-java --help >/dev/null

# A clean scratch XDG root makes diagnostics prove the installed missing-SDK
# guidance without touching app data, downloading packages, or accepting terms.
android_diag_data="$test_root/android-diagnostic-data"
mkdir -p -- "$android_diag_data"
diagnostic_status=0
if flatpak run --user --filesystem="$test_root:rw" --command=sh "$app" -ec '
    scratch=$1
    case "$scratch/" in "$2/"*) ;; *) exit 2 ;; esac
    export HOME="$scratch/home"
    export XDG_DATA_HOME="$scratch/data"
    export XDG_CONFIG_HOME="$scratch/config"
    export XDG_CACHE_HOME="$scratch/cache"
    export XDG_STATE_HOME="$scratch/state"
    unset ANDROID_HOME ANDROID_SDK_ROOT JAVA_HOME ANDROID_USER_HOME ANDROID_AVD_HOME
    /app/bin/t3code-android-diagnostics
' sh "$android_diag_data" "$test_root" \
    >"$test_root/android-diagnostics" 2>&1; then
    diagnostic_status=0
else
    diagnostic_status=$?
fi
[[ "$diagnostic_status" == 1 ]]
grep -Fq 't3code-android-diagnostics' "$test_root/android-diagnostics"
grep -Fq 't3code-android-setup' "$test_root/android-diagnostics"
[[ ! -e "$android_diag_data/data/t3code/android/sdk/current" ]]

# Check the actual installed extension contract before building the fixture.
flatpak info --user --show-metadata "$app" > "$test_root/metadata"
python3 - "$test_root/metadata" "$extension_branch" <<'PY'
import configparser
import sys

metadata = configparser.ConfigParser(interpolation=None, delimiters=("=",))
metadata.read(sys.argv[1])
extension = metadata['Extension com.t3tools.t3code.Tools']
assert extension['version'] == sys.argv[2], 'Extension and fixture branches differ'
assert extension['directory'] == 'tools'
assert extension.getboolean('subdirectories')
assert extension.getboolean('no-autodownload')
assert extension['add-ld-path'] == 'lib'
PY

check_launcher() {
    flatpak run --user --filesystem="$tests_dir:ro" --command=bash \
        "$app" "$tests_dir/check-tool-extension.sh" "$1"
}

run_android_launcher_check() {
    flatpak run --user --filesystem="$tests_dir:ro" --command=bash \
        "$app" "$tests_dir/check-android-launcher.sh" "$1" "$android_fixture_id"
}

android_fixture_owned=1
run_android_launcher_check prepare
run_android_launcher_check verify

repo_root=$(cd -- "$tests_dir/.." && pwd)
app_location=$(flatpak info --user --show-location "$app")

# Verify installed desktop entry, absence of Electron updater metadata, and
# Android device-hub preload reference inside the packaged app.asar.
flatpak run --user --command=sh "$app" -ec '
    desktop=/app/share/applications/com.t3tools.t3code.desktop
    test -r "$desktop"
    grep -Fxq "Exec=startt3code %U" "$desktop"
    grep -Fxq "Icon=com.t3tools.t3code" "$desktop"
    grep -Eq "^MimeType=.*x-scheme-handler/t3code(;|$)" "$desktop"
    if find /app/bin/t3code -type f \( -name app-update.yml -o -name dev-app-update.yml \) -print -quit | grep -q .; then
        echo "Unexpected Electron updater metadata found under /app/bin/t3code" >&2
        exit 1
    fi
'
python3 - "$app_location/files/bin/t3code/resources/app.asar" "$repo_root" <<'PY'
import importlib.util
from pathlib import Path
import sys

spec = importlib.util.spec_from_file_location(
    "preview_patch", Path(sys.argv[2]) / "scripts/patch-preview-browser.py"
)
patch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patch)
resolved = patch.resolve_archive(Path(sys.argv[1]))
runtime = resolved["sources"][resolved["runtime"]]
assert "/app/lib/t3-android/device-hub.mjs" in runtime, (
    "Installed runtime module does not reference /app/lib/t3-android/device-hub.mjs"
)
PY

# Verify host controller status/doctor JSON output and broken-symlink detection.
python3 "$repo_root/scripts/t3-flatpak-ctl" status --json > "$test_root/ctl-status.json"
python3 - "$test_root/ctl-status.json" "$extension_branch" <<'PY'
import json
from pathlib import Path
import sys

data = json.loads(Path(sys.argv[1]).read_text())
assert data["installation"] == "user"
assert data["ref"].startswith("app/com.t3tools.t3code/")
assert data["installed_commit"]
assert sys.argv[2] in data["tool_branches"]
assert data["next_launch_defaults"]["host_portal_rules"] == {}
PY

python3 "$repo_root/scripts/t3-flatpak-ctl" doctor --json > "$test_root/ctl-doctor-ok.json"
python3 - "$test_root/ctl-doctor-ok.json" <<'PY'
import json
from pathlib import Path
import sys

expected_ids = {
    "app_and_probe",
    "persistent_dirs",
    "provider_broken_links",
    "provider_shadowed",
    "host_exec_shim",
    "ssh_agent",
    "github_remote_protocol",
    "running_build_stale",
    "state_db_size",
}
report = json.loads(Path(sys.argv[1]).read_text())
assert report["ok"] is True, report
assert report["installation"] == "user"
actual_ids = [item["id"] for item in report["checks"]]
assert len(actual_ids) == len(expected_ids) and set(actual_ids) == expected_ids, actual_ids
PY

local_bin_dir="$HOME/.var/app/$app/.local/bin"
mkdir -p -- "$local_bin_dir"
broken_link_name="t3-ci-broken-link-${BASHPID}-${RANDOM}"
broken_link_candidate="$local_bin_dir/$broken_link_name"
if [[ -e "$broken_link_candidate" || -L "$broken_link_candidate" ]]; then
    echo "Temporary broken-link fixture already exists: $broken_link_candidate" >&2
    exit 1
fi
broken_link_path="$broken_link_candidate"
ln -s /nonexistent/t3-ci-broken-target "$broken_link_path"
doctor_broken_status=0
if python3 "$repo_root/scripts/t3-flatpak-ctl" doctor --json > "$test_root/ctl-doctor-broken.json"; then
    doctor_broken_status=0
else
    doctor_broken_status=$?
fi
rm -f -- "$broken_link_path"
broken_link_path=""
[[ "$doctor_broken_status" == 1 ]]
python3 - "$test_root/ctl-doctor-broken.json" "$broken_link_name" <<'PY'
import json
from pathlib import Path
import sys

report = json.loads(Path(sys.argv[1]).read_text())
assert report["ok"] is False, report
checks = {item["id"]: item for item in report["checks"]}
assert checks["provider_broken_links"]["level"] == "error", checks["provider_broken_links"]
assert sys.argv[2] in checks["provider_broken_links"]["message"], checks["provider_broken_links"]
PY

# Verify t3code-install-provider argument validation and shadowing guard.
provider_invalid_status=0
if flatpak run --user --command=/app/bin/t3code-install-provider "$app" invalid-provider \
    >"$test_root/provider-invalid" 2>&1; then
    provider_invalid_status=0
else
    provider_invalid_status=$?
fi
[[ "$provider_invalid_status" == 2 ]]
grep -Fq 'usage: t3code-install-provider' "$test_root/provider-invalid"

shadow_codex_candidate="$local_bin_dir/codex"
if [[ -e "$shadow_codex_candidate" || -L "$shadow_codex_candidate" ]]; then
    echo "Synthetic provider shadow path already exists: $shadow_codex_candidate" >&2
    exit 1
fi
shadow_codex_path="$shadow_codex_candidate"
printf '#!/usr/bin/env bash\nexit 0\n' > "$shadow_codex_path"
chmod +x -- "$shadow_codex_path"
provider_shadow_status=0
if flatpak run --user --command=/app/bin/t3code-install-provider "$app" codex \
    >"$test_root/provider-shadow" 2>&1; then
    provider_shadow_status=0
else
    provider_shadow_status=$?
fi
rm -f -- "$shadow_codex_path"
shadow_codex_path=""
[[ "$provider_shadow_status" == 1 ]]
grep -Fq 'T3 Code selects' "$test_root/provider-shadow"
grep -Fq '.local/bin/codex' "$test_root/provider-shadow"

hub_version=$(python3 "$repo_root/scripts/patch-preview-browser.py" \
    --print-expo-device-hub-version \
    "$app_location/files/bin/t3code/resources/app.asar")
[[ "$hub_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+([-.+][0-9A-Za-z.+-]+)?$ ]]

# The device hub is downloaded on demand by T3, not included in the bundle.
# Exercise the exact release pinned by the installed app inside the sandbox.
npm install --prefix "$test_root/hub" --ignore-scripts --no-save --no-audit --no-fund "expo-device-hub@${hub_version}"
hub_encoder="$test_root/hub/node_modules/expo-device-hub/vendor/serve-emu/dist/h264-encoder.js"
test -f "$hub_encoder"
flatpak run --user --unset-env=SERVE_EMU_FFMPEG --filesystem="$tests_dir:ro" --filesystem="$test_root:ro" \
    --env="T3_ENCODER_TEST_MODULE=$tests_dir/check-android-encoder.mjs" \
    --env="T3_ENCODER_HUB_MODULE=$hub_encoder" --command=bash "$app" \
    "$tests_dir/check-android-launcher.sh" verify "$android_fixture_id"

hub_entry="$test_root/hub/node_modules/expo-device-hub/dist/server/cli.mjs"
test -f "$hub_entry"
mkdir -p -- "$test_root/hub-scratch"
flatpak run --user --filesystem="$repo_root:ro" --command=sh "$app" -ec \
    'test -r /app/lib/t3-android/device-hub.mjs && test "$(sha256sum < /app/lib/t3-android/device-hub.mjs)" = "$(sha256sum < "$1")"' \
    sh "$repo_root/android/device-hub.mjs"
flatpak run --user --filesystem="$repo_root:ro" --filesystem="$test_root:rw" \
    --env="T3_TEST_APPLY_ANDROID_HUB_PATCH=1" \
    --env="T3_TEST_SCRATCH=$test_root/hub-scratch" \
    --command=/app/bin/node "$app" \
    "$tests_dir/check-android-device-hub.mjs" "$hub_entry"

# Exercise the real --import auto-patch guard against an entrypoint ending in
# /expo-device-hub/dist/server/cli.mjs without manually calling patchDeviceHub.
import_hub_root="$test_root/hub-import-check/expo-device-hub"
import_hub_entry="$import_hub_root/dist/server/cli.mjs"
mkdir -p -- "$import_hub_root/dist/server"
ln -s "$test_root/hub/node_modules/expo-device-hub/vendor" "$import_hub_root/vendor"
ln -s "$test_root/hub/node_modules/expo-device-hub/dist/server/index.mjs" "$import_hub_root/dist/server/index.mjs"
cat > "$import_hub_entry" <<'JS'
import { pathToFileURL } from "node:url";
await import(pathToFileURL(process.env.T3_HUB_CHECK_MODULE).href);
JS
if ! flatpak run --user --filesystem="$repo_root:ro" --filesystem="$test_root:rw" \
    --unset-env=T3_TEST_APPLY_ANDROID_HUB_PATCH \
    --env="T3_TEST_SCRATCH=$test_root/hub-scratch" \
    --env="T3_HUB_CHECK_MODULE=$tests_dir/check-android-device-hub.mjs" \
    --command=/app/bin/node "$app" \
    --import /app/lib/t3-android/device-hub.mjs \
    "$import_hub_entry" "$hub_entry" \
    2>"$test_root/hub-import-stderr"; then
    cat "$test_root/hub-import-stderr" >&2
    exit 1
fi
if grep -Fq 'T3 Flatpak:' "$test_root/hub-import-stderr"; then
    cat "$test_root/hub-import-stderr" >&2
    echo 'Unexpected device-hub preload skip warning during --import check.' >&2
    exit 1
fi

# Installing the app alone must neither install nor mount the fixture.
if flatpak info --user "$extension//$extension_branch" >/dev/null 2>&1; then
    echo 'The test extension was unexpectedly installed with the application.' >&2
    exit 1
fi
check_launcher absent

flatpak-builder --user --force-clean --install-deps-from=flathub \
    --disable-rofiles-fuse --state-dir="$test_root/state" \
    --repo="$test_root/repo" "$test_root/extension" \
    "$tests_dir/extension-fixture/com.t3tools.t3code.Tools.Test.yml"
flatpak remote-add --user --no-gpg-verify fixture "$test_root/repo"
flatpak install --user --noninteractive fixture "$extension//$extension_branch"

# The fixture has no rpath: successful execution requires Flatpak's loader setup.
flatpak run --user --command=sh "$app" -ec \
    '/app/tools/Test/bin/t3-tool-test; ldconfig -p | grep libt3tooltest'
check_launcher installed

flatpak uninstall --user --noninteractive "$extension//$extension_branch"
check_launcher absent
printf '%s\n' 'Installed, shared-library, and removed tool extension checks passed.'
