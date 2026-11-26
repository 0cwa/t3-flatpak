#!/usr/bin/env bash
set -euo pipefail

repo_root=$(cd "$(dirname "$0")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

mkdir -p "$tmp/data/npm-global/bin"
cat > "$tmp/data/npm-global/bin/npm" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$@" > "$ARGS_FILE"
printf '%s\n' "$NPM_CONFIG_PREFIX" > "$PREFIX_FILE"
MOCK
chmod +x "$tmp/data/npm-global/bin/npm"

export ARGS_FILE="$tmp/args" PREFIX_FILE="$tmp/prefix"
export XDG_DATA_HOME="$tmp/data" XDG_CACHE_HOME="$tmp/cache"

bash "$repo_root/t3code-install-provider" pi
expected=$(printf '%s\n' install -g --ignore-scripts '@earendil-works/pi-coding-agent@latest')
actual=$(cat "$ARGS_FILE")
[[ "$actual" == "$expected" ]] || {
  printf 'unexpected pi npm arguments:\n%s\n' "$actual" >&2
  exit 1
}
[[ $(cat "$PREFIX_FILE") == "$tmp/data/npm-global" ]]

for provider_package in \
  'codex @openai/codex' \
  'claude @anthropic-ai/claude-code' \
  'opencode opencode-ai'; do
  read -r provider package <<< "$provider_package"
  bash "$repo_root/t3code-install-provider" "$provider"
  expected=$(printf '%s\n' install -g "${package}@latest")
  actual=$(cat "$ARGS_FILE")
  [[ "$actual" == "$expected" ]] || {
    printf 'unexpected %s npm arguments:\n%s\n' "$provider" "$actual" >&2
    exit 1
  }
done

if bash "$repo_root/t3code-install-provider" invalid 2>"$tmp/usage"; then
  echo 'invalid provider unexpectedly succeeded' >&2
  exit 1
fi
grep -Fx 'usage: t3code-install-provider {codex|claude|opencode|pi}' "$tmp/usage"
