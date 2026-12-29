# SSH boundary runtime checks

Run this check on a Flatpak-capable host under a disposable OS account or
an ephemeral CI container. `flatpak`, Python 3, and OpenSSH tools are required.
Build or download the bundle from the branch under test first.

```bash
T3_DISPOSABLE_ACCOUNT=1 bash tests/check-ssh-boundary.sh /path/to/t3code.flatpak
```

The script installs the bundle into a temporary user installation. This alone
does not isolate app data: Flatpak installations can share `~/.var/app` state.
Do not run it under an account containing real T3 Code data or credentials.

The check:

- Inspects installed permissions for host directory, host-command, and default
  SSH-agent grants, and checks that app-private `.t3`, `.pi`, `.gemini`,
  `.codex`, `.claude`, `.ssh`, and `.local/bin` directories are persistent.
- Creates dummy canary files in the test account's `.ssh`, `.gnupg`, and
  `.local/bin` directories. They contain no credentials.
- Starts a dedicated temporary agent with a generated test key, leaving any
  existing agent untouched.
- Verifies that a default sandbox cannot read the host canaries or access the
  agent socket.
- Enables `--socket=ssh-auth` for one run and uses `ssh-add -T` to request a test
  signature. Only the public key is mounted; the private-key file and host
  canaries must remain inaccessible.
- Runs the default sandbox again to check that the temporary socket grant did
  not persist.
- Invokes `check-home-persistence.sh` to write unique files under all seven
  persisted home directories (`.t3`, `.pi`, `.gemini`, `.codex`, `.claude`,
  `.ssh`, `.local/bin`), synthetic Pi settings, an **artificial** token (mode
  600), and session data in `~/.pi/agent`, plus a `git config --global` key and
  files under `$CLAUDE_CONFIG_DIR` and `$NPM_CONFIG_PREFIX` after sourcing
  `startt3code`, alongside an ephemeral control file directly in `$HOME`. A
  separate sandbox invocation verifies that all persisted files and git config
  survive while the `$HOME` control file is wiped. The host's Pi canary must
  remain unreadable, and persisted data must be backed under the application's
  private `~/.var/app` directory.
- Invokes `check-antigravity-persistence.sh` to check both global skill
  directories, synthetic managed-runtime files, and a synthetic instance
  token across separate sandbox runs. The host's `.gemini` canary stays hidden.

The EXIT trap stops the temporary agent and removes canaries and temporary
installation files. The disposable account's app data may remain. No server
connection, real private key, or hosting-account configuration is needed.

This exercises installed filesystem, persisted home and Antigravity mounts, and
agent boundaries. It does not launch any provider or establish GUI session restoration.
It does not prove
that all sandbox interfaces are secure or that agent access is harmless:
subprocesses can request authentication with any key available in the agent.
