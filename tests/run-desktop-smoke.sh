#!/usr/bin/env bash
set -euo pipefail
# A Flatpak user installation alone does not isolate ~/.var/app.
[[ ${T3_DISPOSABLE_ACCOUNT:-} == 1 ]] || { echo 'Use a disposable OS account and set T3_DISPOSABLE_ACCOUNT=1' >&2; exit 1; }
[[ $# == 2 ]] || { echo "Usage: $0 PRIOR.flatpak CANDIDATE.flatpak" >&2; exit 2; }
prior=$(realpath "$1")
candidate=$(realpath "$2")
app_data="$HOME/.var/app/com.t3tools.t3code"
[[ ! -e "$app_data" ]] || { echo "Refusing to overwrite existing app data: $app_data" >&2; exit 1; }
evidence=${T3_DESKTOP_EVIDENCE:-"$PWD/desktop-smoke-evidence"}
mkdir -p "$evidence"
evidence=$(realpath "$evidence")
export T3_DESKTOP_EVIDENCE="$evidence"
cleanup() {
  status=$?
  if (( status != 0 )); then
    flatpak kill com.t3tools.t3code 2>/dev/null || true
  fi
  if (( status == 0 )); then
    tail -c 4096 "$evidence/session.tail"
    rm -f "$evidence/session.tail"
  fi
  exit "$status"
}
trap cleanup EXIT
timeout --kill-after=10s 180s flatpak install --user -y --no-deps --bundle "$prior"
# Keep only the last MiB of output, while continuing to drain the session.
xvfb-run -a -s '-screen 0 1280x800x24' dbus-run-session -- bash -c '
  status=0
  timeout --kill-after=10s 300s node "$1" "$2" || status=$?
  if (( status != 0 )); then import -window root "$T3_DESKTOP_EVIDENCE/screen.png" 2>/dev/null || true; fi
  exit "$status"
' _ "$(dirname "$0")/desktop-smoke.mjs" "$candidate" 2>&1 | tail -c 1048576 >"$evidence/session.tail"
