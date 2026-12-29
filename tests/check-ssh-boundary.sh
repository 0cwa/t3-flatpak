#!/usr/bin/env bash
# Run on a Flatpak-capable host, under a disposable OS account.
set -euo pipefail

if [[ $# != 1 || ${T3_DISPOSABLE_ACCOUNT:-} != 1 ]]; then
    echo "Usage: T3_DISPOSABLE_ACCOUNT=1 bash $0 /path/to/t3code.flatpak" >&2
    echo 'Use a disposable OS account: a separate installation still shares app data.' >&2
    exit 2
fi
bundle=$(realpath -- "$1")
[[ -f "$bundle" ]]
tests_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
if [[ ${T3_SSH_BOUNDARY_PORTAL_READY:-} != 1 ]]; then
    exec bash "$tests_dir/with-flatpak-portal.sh" env T3_SSH_BOUNDARY_PORTAL_READY=1 bash "$0" "$bundle"
fi
for tool in flatpak gdbus ssh-agent ssh-keygen ssh-add python3; do
    command -v "$tool" >/dev/null
done

test_root=$(mktemp -d)
canaries=()
created_dirs=()
agent_pid=""
session_helper_pid=""
installed_shim=""
cleanup() {
    if [[ -n "$agent_pid" ]]; then kill "$agent_pid" 2>/dev/null || true; fi
    if [[ -n "$session_helper_pid" ]]; then
        kill "$session_helper_pid" 2>/dev/null || true
        wait "$session_helper_pid" 2>/dev/null || true
    fi
    if [[ -n "$installed_shim" ]]; then rm -f -- "$installed_shim"; fi
    for path in "${canaries[@]}"; do rm -f -- "$path"; done
    for path in "${created_dirs[@]}"; do rmdir -- "$path" 2>/dev/null || true; done
    rm -rf -- "$test_root"
}
trap cleanup EXIT

# Dummy key/tool files, never real credentials. Check all removed host mounts.
for dir in "$HOME/.ssh" "$HOME/.gnupg" "$HOME/.local/bin"; do
    if [[ ! -d "$dir" ]]; then
        mkdir -p -- "$dir"
        created_dirs+=("$dir")
    fi
    canary=$(mktemp "$dir/t3-flatpak-canary.XXXXXXXX")
    printf '%s\n' 'Disposable sandbox boundary test; not a private key.' > "$canary"
    canaries+=("$canary")
done

export FLATPAK_USER_DIR="$test_root/installation"
flatpak remote-add --user --if-not-exists flathub \
    https://dl.flathub.org/repo/flathub.flatpakrepo
flatpak install --user --noninteractive "$bundle"
app=com.t3tools.t3code
host_exec="$HOME/.var/app/$app/data/npm-global/bin/host-exec"

# Inspect the actual installed application's permissions, not just its source.
flatpak info --user --show-permissions "$app" > "$test_root/permissions"
python3 "$(dirname -- "${BASH_SOURCE[0]}")/../scripts/check-flatpak-security.py" --installed "$test_root/permissions"

# The bundled installer is opt-in and must not grant host portal access.
if [[ -e "$host_exec" || -L "$host_exec" ]]; then
    echo 'The disposable account already has a host-exec shim.' >&2
    exit 1
fi
installed_shim="$host_exec"
flatpak run --user --command=t3code-install-host-exec "$app"
test "$(readlink -- "$host_exec")" = /app/lib/t3-host-exec/host-exec

# Refuses to overwrite an existing shim without --replace, and updates with --replace.
rm -- "$host_exec"
printf '#!/usr/bin/env bash\necho custom-shim\n' > "$host_exec"
refusal_output=""
if refusal_output=$(flatpak run --user --command=t3code-install-host-exec "$app" 2>&1); then
    echo 't3code-install-host-exec unexpectedly overwrote an existing shim without --replace' >&2
    exit 1
fi
grep -Fq -- '--replace' <<< "$refusal_output"
grep -Fq 'custom-shim' "$host_exec"
flatpak run --user --command=t3code-install-host-exec "$app" --replace
test "$(readlink -- "$host_exec")" = /app/lib/t3-host-exec/host-exec
flatpak run --user --command=sh "$app" -ec '
    test -x "$XDG_DATA_HOME/npm-global/bin/host-exec"
    cmp "$XDG_DATA_HOME/npm-global/bin/host-exec" /app/lib/t3-host-exec/host-exec
'

# Ensure org.freedesktop.Flatpak is reachable on the live session bus so both
# default denial and opt-in host-path translation exercise the real portal.
if ! gdbus call --session --dest org.freedesktop.Flatpak \
    --object-path /org/freedesktop/Flatpak/Development \
    --method org.freedesktop.DBus.Peer.Ping >/dev/null 2>&1; then
    for helper in /app/libexec/flatpak-session-helper /usr/libexec/flatpak-session-helper /usr/lib/flatpak/flatpak-session-helper; do
        if [[ -x "$helper" ]]; then
            "$helper" &
            session_helper_pid=$!
            break
        fi
    done
    if [[ -z "$session_helper_pid" ]]; then
        echo 'The test host has no Flatpak session helper executable.' >&2
        exit 1
    fi
    gdbus wait --session --timeout 10 org.freedesktop.Flatpak
fi

# Without --talk-name=org.freedesktop.Flatpak, host-exec must fail with portal/permission denial.
denial_output=""
if denial_output=$(flatpak run --user --command=sh "$app" -ec '
    "$XDG_DATA_HOME/npm-global/bin/host-exec" true
' 2>&1); then
    echo 'Host execution unexpectedly available by default' >&2
    exit 1
fi
if ! printf '%s\n' "$denial_output" | grep -Eiq 'portal call failed|org\.freedesktop\.Flatpak|ServiceUnknown|AccessDenied|not allowed'; then
    echo "host-exec failed without indicating portal/permission denial: $denial_output" >&2
    exit 1
fi

# Opt-in --talk-name=org.freedesktop.Flatpak translates persisted $HOME/.t3 to the host path.
host_pwd=$(flatpak run --user --talk-name=org.freedesktop.Flatpak --command=sh "$app" -ec '
    cd "$HOME/.t3"
    "$XDG_DATA_HOME/npm-global/bin/host-exec" pwd
')
expected_t3_dir=$(realpath -- "$HOME/.var/app/$app/.t3")
if [[ -z "$host_pwd" || ! -d "$host_pwd" || "$(realpath -- "$host_pwd")" != "$expected_t3_dir" ]]; then
    echo "host-exec pwd returned '$host_pwd'; expected '$expected_t3_dir'" >&2
    exit 1
fi

# Start a dedicated agent with only a temporary key. Never reuse the real agent.
mkdir "$test_root/public"
ssh-keygen -q -t ed25519 -N '' -f "$test_root/test-key"
cp "$test_root/test-key.pub" "$test_root/public/test-key.pub"
eval "$(ssh-agent -s -a "$test_root/agent.sock")" >/dev/null
agent_pid=$SSH_AGENT_PID
ssh-add "$test_root/test-key"

# These variables must expand inside the sandbox, not in the host shell.
# shellcheck disable=SC2016
check_boundary='for path do
    if test -r "$path"; then
        echo "Host canary unexpectedly readable: $path" >&2
        exit 1
    fi
done'
flatpak run --user --command=sh "$app" -ec "$check_boundary
    if test -n \"\${SSH_AUTH_SOCK:-}\" && test -S \"\$SSH_AUTH_SOCK\"; then
        echo 'Agent socket unexpectedly available by default' >&2
        exit 1
    fi" sh "${canaries[@]}"

# Only public test material is mounted. ssh-add -T exercises signing through
# the opt-in agent without making an SSH connection or uploading a public key.
flatpak run --user --socket=ssh-auth \
    --env="T3_TEST_PUBLIC_KEY=$test_root/public/test-key.pub" \
    --filesystem="$test_root/public:ro" --command=sh "$app" -ec "$check_boundary
    /app/bin/ssh-add -T \"\$T3_TEST_PUBLIC_KEY\"" sh "${canaries[@]}" "$test_root/test-key"

# A subsequent default run must still have no agent capability.
# shellcheck disable=SC2016
flatpak run --user --command=sh "$app" -ec '
    if test -n "${SSH_AUTH_SOCK:-}" && test -S "$SSH_AUTH_SOCK"; then
        echo "Agent access leaked into a default run" >&2
        exit 1
    fi'
bash "$(dirname -- "${BASH_SOURCE[0]}")/check-home-persistence.sh" "$app"
bash "$(dirname -- "${BASH_SOURCE[0]}")/check-antigravity-persistence.sh" "$app"
printf '%s\n' 'Default confinement, home and Antigravity persistence, and opt-in SSH-agent signing checks passed.'
