#!/usr/bin/env bash
# Exercise home-directory persistence and tmpfs wipe under the installed Flatpak.
# Use only a disposable OS account: FLATPAK_USER_DIR does not isolate app data.
set -euo pipefail

if [[ $# != 1 || ${T3_DISPOSABLE_ACCOUNT:-} != 1 ]]; then
    echo "Usage: T3_DISPOSABLE_ACCOUNT=1 bash $0 com.t3tools.t3code" >&2
    echo 'Use a disposable OS account; separate Flatpak installs share ~/.var/app.' >&2
    exit 2
fi
app=$1
if [[ "$app" != com.t3tools.t3code ]]; then
    echo "Unexpected Flatpak app ID: $app" >&2
    exit 2
fi
command -v flatpak >/dev/null
flatpak info --user "$app" >/dev/null

# Hardcoded contract matching com.t3tools.t3code.yml --persist entries.
persist_dirs=(.t3 .agents .pi .gemini .codex .claude .ssh .local/bin)

# A fake host Pi file must remain invisible even though sandbox-local ~/.pi
# is persistent. Never use an actual credential as the canary.
host_pi_created=0
if [[ ! -d "$HOME/.pi" ]]; then
    mkdir -p -- "$HOME/.pi"
    host_pi_created=1
fi
host_pi_canary=$(mktemp "$HOME/.pi/t3-flatpak-host-canary.XXXXXXXX")
printf '%s\n' 'dummy host Pi data; not a credential' > "$host_pi_canary"
fixture_root=$(mktemp -d)
fixture_name=$(basename -- "$fixture_root")
fixture_id=".t3-flatpak-test-$fixture_name"
git_section="t3flatpaktest${fixture_name//[^A-Za-z0-9]/}"
git_key="${git_section}.value"
app_root="$HOME/.var/app/$app"
pi_backing="$app_root/.pi/agent/$fixture_id"

cleanup() {
    rm -f -- "$host_pi_canary"
    if [[ "$host_pi_created" == 1 ]]; then rmdir -- "$HOME/.pi" 2>/dev/null || true; fi
    for dir in "${persist_dirs[@]}"; do
        rm -rf -- "$app_root/$dir/$fixture_id"
    done
    rm -rf -- "$pi_backing" "$app_root/.claude/$fixture_id-claude-config" \
        "$app_root/data/npm-global/$fixture_id" "$app_root/cache/npm/$fixture_id"
    if [[ -f "$app_root/.local/state/bash/history" ]]; then
        grep -Fvx "histfile-marker-$fixture_name" "$app_root/.local/state/bash/history" \
            > "$fixture_root/history.clean" || true
        mv -f -- "$fixture_root/history.clean" "$app_root/.local/state/bash/history"
    fi
    if [[ -f "$app_root/config/git/config" ]] && command -v git >/dev/null 2>&1; then
        git config --file "$app_root/config/git/config" --remove-section "$git_section" 2>/dev/null || true
    fi
    rm -f -- "$app_root/data/t3code/pixi/bin/$fixture_id"
    rm -rf -- "$fixture_root"
}
trap cleanup EXIT

# First sandbox run: write unique files under every persisted home directory,
# source startt3code with zypak-wrapper stubbed, set a global git config key,
# write under $CLAUDE_CONFIG_DIR and $NPM_CONFIG_PREFIX, and write a control
# file directly in $HOME to prove $HOME is wiped between runs.
flatpak run --user --command=bash "$app" -ec '
    set -eo pipefail
    fixture_name=$1
    fixture_id=$2
    host_pi_canary=$3
    git_key=$4
    shift 4
    persist_dirs=("$@")
    set --

    if test -r "$host_pi_canary"; then
        echo "Host Pi canary is readable inside the sandbox" >&2
        exit 1
    fi

    unset CLAUDE_CONFIG_DIR GIT_CONFIG_GLOBAL ANDROID_HOME ANDROID_SDK_ROOT ANDROID_USER_HOME ANDROID_AVD_HOME HISTFILE NPM_CONFIG_CACHE TMPDIR
    zypak-wrapper() { :; }
    source /app/bin/startt3code

    test -n "${CLAUDE_CONFIG_DIR:-}"
    test -n "${NPM_CONFIG_PREFIX:-}"
    test -n "${NPM_CONFIG_CACHE:-}"
    test -n "${HISTFILE:-}"
    test -n "${TMPDIR:-}"
    test -d "$TMPDIR"
    test -w "$TMPDIR"
    test ! -L "$TMPDIR"
    test "$TMPDIR" = "$(realpath -- "$TMPDIR")"
    test "$(dirname -- "$TMPDIR")" = /var/tmp/t3code
    test /var/tmp/t3code -ef "$XDG_CACHE_HOME/tmp/t3code"
    test "$(stat -c "%a" "$TMPDIR")" = 700
    test "$(stat -c "%u" "$TMPDIR")" = "$(id -u)"
    printf "Default temporary storage: %s (%s)\n" "$TMPDIR" "$(stat -f -c %T "$TMPDIR")"
    test "$HOME/.local/bin" -ef "$HOME/.var/app/com.t3tools.t3code/.local/bin"
    case ":$PATH:" in
        *":$HOME/.local/bin:$NPM_CONFIG_PREFIX/bin:"*|*":$HOME/.local/bin:"*":$NPM_CONFIG_PREFIX/bin:"*) ;;
        *)
            echo "Expected ~/.local/bin to precede npm-global/bin on PATH: $PATH" >&2
            exit 1
            ;;
    esac

    umask 077
    for dir in "${persist_dirs[@]}"; do
        target="$HOME/$dir/$fixture_id"
        test ! -e "$target"
        mkdir -p "$target"
        printf "%s\n" "persisted-$dir-$fixture_name" > "$target/marker.txt"
    done

    pi_dir="$HOME/.pi/agent/$fixture_id"
    test ! -e "$pi_dir"
    mkdir -p "$pi_dir/sessions/fixture-project"
    printf "%s\n" "{\"theme\":\"fixture\"}" > "$pi_dir/settings.json"
    printf "%s\n" "{\"token\":\"synthetic-not-a-real-credential\"}" > "$pi_dir/auth.json"
    printf "%s\n" "{\"session\":\"fixture\"}" > "$pi_dir/sessions/fixture-project/session.jsonl"

    /app/bin/git config --global "$git_key" "git-value-$fixture_name"
    test ! -e "$HOME/.gitconfig"

    mkdir -p "$CLAUDE_CONFIG_DIR/$fixture_id-claude-config"
    printf "%s\n" "claude-config-$fixture_name" > "$CLAUDE_CONFIG_DIR/$fixture_id-claude-config/claude.json"

    test -x /app/bin/t3code-tools-setup
    test "$PIXI_HOME" = "$XDG_DATA_HOME/t3code/pixi"
    test "$PIXI_CACHE_DIR" = "$XDG_CACHE_HOME/pixi"
    mkdir -p "$PIXI_HOME/bin"
    touch "$PIXI_HOME/bin/$fixture_id"
    chmod +x "$PIXI_HOME/bin/$fixture_id"

    mkdir -p "$NPM_CONFIG_PREFIX/$fixture_id"
    printf "%s\n" "npm-prefix-$fixture_name" > "$NPM_CONFIG_PREFIX/$fixture_id/marker.txt"

    mkdir -p "$NPM_CONFIG_CACHE/$fixture_id"
    printf "%s\n" "npm-cache-$fixture_name" > "$NPM_CONFIG_CACHE/$fixture_id/marker.txt"
    # Record the app-cache backing name so the host can verify EXIT cleanup.
    basename -- "$TMPDIR" > "$NPM_CONFIG_CACHE/$fixture_id/temp-session"
    printf "%s\n" "temporary-$fixture_name" > "$TMPDIR/scratch-marker"
    # A detached agent must still be able to read scratch after Bash exits.
    launcher=$BASHPID
    (
        while kill -0 "$launcher" 2>/dev/null; do sleep 0.05; done
        cat "$TMPDIR/scratch-marker" > "$NPM_CONFIG_CACHE/$fixture_id/after-exit"
    ) </dev/null >/dev/null &
    disown

    printf "%s\n" "histfile-marker-$fixture_name" >> "$HISTFILE"

    printf "%s\n" "ephemeral-$fixture_name" > "$HOME/$fixture_id-control"
    test -f "$HOME/$fixture_id-control"
' bash "$fixture_name" "$fixture_id" "$host_pi_canary" "$git_key" "${persist_dirs[@]}"

# All persisted files must be backed by the app-private directory, never host $HOME.
for dir in "${persist_dirs[@]}"; do
    test -f "$app_root/$dir/$fixture_id/marker.txt"
    if [[ -e "$HOME/$dir/$fixture_id" ]]; then
        echo "Fixture for $dir leaked into the real host home directory" >&2
        exit 1
    fi
done
for item in settings.json auth.json sessions/fixture-project/session.jsonl; do
    test -f "$pi_backing/$item"
done
if [[ -e "$HOME/.pi/agent/$fixture_id" ]]; then
    echo 'Pi fixture leaked into the real host home directory' >&2
    exit 1
fi
test "$(stat -c '%a' "$pi_backing/auth.json")" = 600
test -f "$app_root/.claude/$fixture_id-claude-config/claude.json"
test -f "$app_root/data/npm-global/$fixture_id/marker.txt"
test -f "$app_root/cache/npm/$fixture_id/marker.txt"
temp_session=$(cat "$app_root/cache/npm/$fixture_id/temp-session")
[[ "$temp_session" =~ ^session\.[A-Za-z0-9]{10}$ ]]
for _ in {1..100}; do
    [[ -e "$app_root/cache/tmp/t3code/$temp_session" ]] || break
    sleep 0.05
done
test "$(cat "$app_root/cache/npm/$fixture_id/after-exit")" = "temporary-$fixture_name"
test ! -e "$app_root/cache/tmp/t3code/$temp_session"
test ! -e "$HOME/.cache/npm/$fixture_id"
grep -Fqx "histfile-marker-$fixture_name" "$app_root/.local/state/bash/history"
test -f "$app_root/config/git/config"
if command -v git >/dev/null 2>&1; then
    test "$(git config --file "$app_root/config/git/config" --get "$git_key")" = "git-value-$fixture_name"
fi
test ! -e "$HOME/$fixture_id-control"
test ! -e "$app_root/$fixture_id-control"

# Second sandbox run (fresh sandbox): verify all persisted files and git config
# survive, and verify the $HOME control file is gone.
flatpak run --user --command=bash "$app" -ec '
    set -eo pipefail
    fixture_name=$1
    fixture_id=$2
    host_pi_canary=$3
    git_key=$4
    shift 4
    persist_dirs=("$@")
    set --

    if test -r "$host_pi_canary"; then
        echo "Host Pi canary is readable after restarting the sandbox" >&2
        exit 1
    fi
    if test -e "$HOME/$fixture_id-control"; then
        echo "Control file in \$HOME unexpectedly survived sandbox restart" >&2
        exit 1
    fi

    unset CLAUDE_CONFIG_DIR GIT_CONFIG_GLOBAL ANDROID_HOME ANDROID_SDK_ROOT ANDROID_USER_HOME ANDROID_AVD_HOME HISTFILE NPM_CONFIG_CACHE TMPDIR
    zypak-wrapper() { :; }
    source /app/bin/startt3code

    test -d "$TMPDIR"
    test -w "$TMPDIR"
    test ! -L "$TMPDIR"
    test "$TMPDIR" = "$(realpath -- "$TMPDIR")"
    case ":$PATH:" in
        *":$HOME/.local/bin:$NPM_CONFIG_PREFIX/bin:"*|*":$HOME/.local/bin:"*":$NPM_CONFIG_PREFIX/bin:"*) ;;
        *)
            echo "Expected ~/.local/bin to precede npm-global/bin on PATH after restart: $PATH" >&2
            exit 1
            ;;
    esac

    for dir in "${persist_dirs[@]}"; do
        test "$(cat "$HOME/$dir/$fixture_id/marker.txt")" = "persisted-$dir-$fixture_name"
    done

    pi_dir="$HOME/.pi/agent/$fixture_id"
    test "$(cat "$pi_dir/settings.json")" = "{\"theme\":\"fixture\"}"
    test "$(cat "$pi_dir/auth.json")" = "{\"token\":\"synthetic-not-a-real-credential\"}"
    test "$(cat "$pi_dir/sessions/fixture-project/session.jsonl")" = "{\"session\":\"fixture\"}"
    test "$(stat -c "%a" "$pi_dir/auth.json")" = 600

    test "$(/app/bin/git config --global --get "$git_key")" = "git-value-$fixture_name"
    test "$(cat "$CLAUDE_CONFIG_DIR/$fixture_id-claude-config/claude.json")" = "claude-config-$fixture_name"
    test "$(command -v "$fixture_id")" = "$PIXI_HOME/bin/$fixture_id"
    test "$(cat "$NPM_CONFIG_PREFIX/$fixture_id/marker.txt")" = "npm-prefix-$fixture_name"
    test "$(cat "$NPM_CONFIG_CACHE/$fixture_id/marker.txt")" = "npm-cache-$fixture_name"
    grep -Fqx "histfile-marker-$fixture_name" "$HISTFILE"
' bash "$fixture_name" "$fixture_id" "$host_pi_canary" "$git_key" "${persist_dirs[@]}"

# A run-level environment override must survive the launcher. /var/tmp is
# Flatpak's persistent app-cache tmp mount; no extra filesystem permission is
# needed. Add a symlinked parent to exercise the Codex regression from #48.
flatpak run --user --env="TMPDIR=/var/tmp/$fixture_id/link/scratch" --command=bash "$app" -euc '
    override_root="/var/tmp/$1"
    test ! -e "$override_root"
    mkdir -m 700 -- "$override_root"
    trap '\''rm -rf -- "$override_root"'\'' EXIT
    cleanup_trap=$(trap -p EXIT)
    mkdir -m 750 -- "$override_root/physical"
    mkdir -m 750 -- "$override_root/physical/scratch"
    ln -s physical "$override_root/link"
    expected=$(realpath -- "$TMPDIR")
    # Confirm /var/tmp really is app-private cache storage in this sandbox.
    test /var/tmp -ef "$XDG_CACHE_HOME/tmp"
    zypak-wrapper() {
        test "$TMPDIR" = "$expected"
        test "$(stat -c "%a" "$TMPDIR")" = 750
        printf "%s\n" override-scratch > "$TMPDIR/marker"
    }
    set --
    source /app/bin/startt3code
    test "$(trap -p EXIT)" = "$cleanup_trap"
    test "$(cat "$expected/marker")" = override-scratch
    test "$(stat -c "%a" "$expected")" = 750
    printf "Temporary-storage override: %s (%s)\n" "$expected" "$(stat -f -c %T "$expected")"
' bash "$fixture_id"

printf '%s\n' 'App-private persistence, temporary storage and cleanup, overrides, and ephemeral $HOME wipe checks passed.'
