# T3 Code Flatpak

[T3 Code](https://github.com/pingdotgg/t3code) repackaged as a Flatpak from the upstream AppImage.

It is still technically the upstream AppImage payload, installed into a Flatpak wrapper for immutable and atomic systems. This repository is based on the packaging pattern used by the [Vesktop Flathub repo](https://github.com/flathub/dev.vencord.Vesktop).

## How this Flatpak is configured

### Base and changes from upstream

- **Upstream payload and runtime:** Built from the pinned `x86_64` T3 Code AppImage in `com.t3tools.t3code.yml` (branch `master`), running on `org.freedesktop.Platform//26.08` with `org.electronjs.Electron2.BaseApp//26.08`. Launched via `startt3code` and `zypak-wrapper`.
- **Flatpak-managed updates:** Deletes Electron's `app-update.yml` and `dev-app-update.yml` from the extracted AppImage so updates arrive only through Flatpak (see [CI and update maintenance](#ci-and-update-maintenance)).
- **Desktop integration:** Edits `t3code.desktop` to run `startt3code %U`, use the `com.t3tools.t3code` icon ID, add `x-scheme-handler/t3code`, and remove `x-scheme-handler/t3code-dev`. Verifies Electron's `EnableEmbeddedAsarIntegrityValidation` fuse is off, then rewrites `com.t3tools.T3Code.desktop` to `com.t3tools.t3code.desktop` inside `app.asar` (updating per-file integrity hashes) so Wayland compositors match the window to the exported desktop entry.
- **Integration patches (`scripts/patch-preview-browser.py`):** Every required site must match once or the build fails before modifying `app.asar`:
  - **Preview browser isolation:** Wraps both server-side preview browser paths in a reduced child Flatpak sandbox via `/app/lib/t3-preview/` (`adapter.mjs`, `launch.mjs`, `paths.mjs`, `supervisor.mjs`) (see [Preview browser](#preview-browser)).
  - **Secret storage:** Wraps Electron's `safeStorage` via `/app/lib/t3-secret/safe-storage.cjs` and `portal-secret.py` so it falls back to the app-scoped XDG Secret Portal (`org.freedesktop.portal.Secret`) without keyring D-Bus permissions (see [`docs/flatpak-security.md`](docs/flatpak-security.md)).
  - **Android device hub:** Preloads `/app/lib/t3-android/device-hub.mjs` into the reviewed `expo-device-hub` version (`0.26.1`) for still screenshots without starting video streaming and ADB fallbacks for emulator name/shutdown, and replaces the missing-SDK error with Flatpak setup instructions (see [Optional Android emulator](#optional-android-emulator)).
  - **PR watch:** Tracks and reports optional checks that appear late after required checks pass, and validates upstream's goal-delivery routing contract.
- **Launcher (`startt3code`):** Sets a non-symlinked `TMPDIR` under `$XDG_RUNTIME_DIR/app/com.t3tools.t3code` (fallback `/tmp`) for Codex's `--output-last-message`, passes Wayland flags (see [Wayland](#wayland)), wires up app-private `PATH` entries and optional Android/Java/Pixi/extension variables (see [Sandbox runtime tools](#sandbox-runtime-tools)), and steers `CLAUDE_CONFIG_DIR`, global Git config, and `HISTFILE` into persistent storage (see [Persistent data](#persistent-data)).
- **Bundled runtime tools:** Real sandbox-local binaries in `/app/bin` (not host wrappers): `node`, `npm`, `npx`, `corepack`, `git`, `make`, OpenSSH client tools (`ssh`, `scp`, `sftp`, `ssh-add`, `ssh-agent`, `ssh-keygen`, `ssh-keyscan`), `gh`, `glab`, `tea`, and static GPL `ffmpeg` with `libx264` (see [Sandbox runtime tools](#sandbox-runtime-tools) and [Optional Android emulator](#optional-android-emulator)).

### Default permissions

These are all `finish-args` in `com.t3tools.t3code.yml`:

| Permission | Why |
|---|---|
| `--device=dri` | GPU rendering for Electron compositing and animations (see [Graphics acceleration](#graphics-acceleration)) |
| `--device=kvm` | Hardware acceleration for the optional Android emulator (see [Optional Android emulator](#optional-android-emulator)) |
| `--socket=wayland` | Native Wayland display (see [Wayland](#wayland)) |
| `--socket=fallback-x11` | X11 display when no Wayland session is available |
| `--socket=pulseaudio` | Microphone input in Electron |
| `--share=ipc` | Shared memory for X11 and Electron |
| `--share=network` | Provider APIs, Git remotes, local dev servers, and preview browser networking |
| `--env=GTK_USE_PORTAL=1` | Portal-based file pickers instead of broad filesystem access |
| `--env=T3CODE_SERVER_BROWSER_SANDBOX=0` | Disables Chrome's inner sandbox inside Flatpak while keeping the separate child browser sandbox (see [Preview browser](#preview-browser)) |
| `--env=XCURSOR_PATH=/run/host/user-share/icons:/run/host/share/icons` | Host cursor themes on Wayland |
| `--persist=.t3`, `.agents`, `.pi`, `.gemini`, `.codex`, `.claude`, `.ssh`, `.local/bin` | Maps those home-relative paths into `~/.var/app/com.t3tools.t3code/` (see [Persistent data](#persistent-data)) |

### Left out by default

| What is omitted | How to turn it on |
|---|---|
| Project directories (`home` / `host` filesystems) | Explicit per-directory `--filesystem` override (see [Project access](#project-access)) |
| Host SSH agent (`--socket=ssh-auth`) | `flatpak override --user --socket=ssh-auth com.t3tools.t3code` (see [Optional SSH-agent access](#optional-ssh-agent-access)) |
| Host GPG agent (`--socket=gpg-agent`), `.gnupg` persistence, and GnuPG binary | `flatpak override --user --socket=gpg-agent --persist=.gnupg com.t3tools.t3code`; `gpg` is not bundled (see [Optional GPG-agent access](#optional-gpg-agent-access)) |
| Host command execution (`org.freedesktop.Flatpak`) | Authorize the portal talk name manually, then run `t3code-install-host-exec` (see [Optional host command shim](#optional-host-command-shim)) |
| Unscoped host keyring D-Bus names (`org.freedesktop.secrets`, `org.kde.kwalletd*`) | Not needed; uses the app-scoped XDG Secret Portal (see [`docs/flatpak-security.md`](docs/flatpak-security.md)) |
| Host `~/.ssh`, `~/.gnupg`, `~/.local/bin`, `~/.pi`, `~/.gemini`, `~/.t3`, `~/.agents`, `~/.codex`, `~/.claude` | Never mounted; sandbox-local equivalents persist inside app data (see [Persistent data](#persistent-data)) |
| Provider CLIs and Antigravity runtime | Install with `t3code-install-provider`, Anthropic's native installer, or **Settings > Providers** (see [Provider CLIs](#provider-clis) and [Google Antigravity](#google-antigravity)) |
| Android SDK and Java | Install with `t3code-android-setup` or mount a read-only host SDK (see [Optional Android emulator](#optional-android-emulator)) |
| Extra CLI tools and `com.t3tools.t3code.Tools` extensions (`no-autodownload: true`) | Bootstrap Pixi with `t3code-tools-setup` or install matching `26.08` extensions explicitly (see [Install individual command-line tools](#install-individual-command-line-tools) and [Optional tool extensions](#optional-tool-extensions)) |

### Helper commands

| Command | Run from | What it does |
|---|---|---|
| `t3code-install-provider {codex\|claude\|opencode\|pi}` | Inside Flatpak | Installs the mapped npm provider package into `npm-global` (`pi` uses `--ignore-scripts`) (see [Provider CLIs](#provider-clis)) |
| `t3code-tools-setup` | Inside Flatpak (terminal) | Downloads and verifies pinned Pixi into `$XDG_DATA_HOME/t3code/pixi/bin` (see [Install individual command-line tools](#install-individual-command-line-tools)) |
| `t3code-android-setup [setup\|install-java\|diagnostics]` | Inside Flatpak | Installs pinned Microsoft JDK 17 and Android command-line tools/SDK packages, or runs diagnostics (see [Optional Android emulator](#optional-android-emulator)) |
| `t3code-android-diagnostics` | Inside Flatpak | Shorthand for `t3code-android-setup diagnostics` |
| `t3code-install-host-exec [--replace]` | Inside Flatpak | Symlinks `npm-global/bin/host-exec` to `/app/lib/t3-host-exec/host-exec`; adds no permissions (see [Optional host command shim](#optional-host-command-shim)) |
| `scripts/t3-flatpak-ctl {status\|doctor\|check-path\|plan}` | Host (this repo) | Read-only checks for manifest, overrides, running instances, health, path access, and previewed commands (see [Inspect permissions and tool extensions](#inspect-permissions-and-tool-extensions)) |

### Where data is stored

All app data, persisted home subdirectories, XDG directories, npm globals, Android SDK/Java/AVDs, Pixi environments, and bash history stay under `~/.var/app/com.t3tools.t3code/`. Everything else in the sandbox `$HOME` is discarded on exit. Host dotfiles are separate unless `--filesystem=home` is granted. See [Persistent data](#persistent-data) for the full table.

### How it is updated

- **Application:** Installed from the signed GitHub Pages repo (`https://0cwa.github.io/t3-flatpak/`) and updated with `flatpak update --user com.t3tools.t3code`. Upstream Electron auto-updating is removed. An hourly GitHub Actions workflow checks stable `pingdotgg/t3code` releases, validates source and installed checks on each candidate, then pushes to `main`, tags `t3code-v…`, and dispatches release and Pages publishing (see [Installation and automatic updates](#installation-and-automatic-updates) and [CI and update maintenance](#ci-and-update-maintenance)).
- **Bundled runtimes:** A weekly workflow opens a pull request updating Node.js, Git, OpenSSH, and the Pixi bootstrap pin within their current major versions (unless `allow_major` is set); `gh`, `glab`, `tea`, `make`, `ffmpeg`, and `x264` are pinned in `com.t3tools.t3code.yml` and not updated by that workflow.
- **Optional user installs:** Provider CLIs, Antigravity, Pixi and its packages, and Android SDK packages update through their own settings or commands rather than Flatpak updates.

## Wayland

T3 Code runs natively on Wayland when launched from a Wayland session, with
`startt3code` passing `--ozone-platform-hint=auto`, `--enable-wayland-ime`, and
`--wayland-text-input-version=3` (plus `--disable-gpu-sandbox` when
`/dev/nvidia0` is present). The build also rewrites the desktop name inside
`app.asar` to `com.t3tools.t3code.desktop` so compositors match the window to
the exported desktop entry. X11 is still available as a fallback on non-Wayland
sessions through Flatpak's `fallback-x11` socket.

## Graphics acceleration

The sandbox grants `--device=dri` so Electron can use the GPU for page
compositing, rasterization, and animations. Without that permission Electron
can fall back to software rendering, making navigation and animations laggy.

For an older installation missing the permission, enable it locally and restart
T3 Code:

```bash
flatpak override --user --device=dri com.t3tools.t3code
```

## Preview browser

T3 Code's server-side preview browser (used by `html_preview` and headless
browser tabs) is a downloaded Chrome that normally starts its own sandbox. Inside
Flatpak that fails with "No usable sandbox", and T3 Code then wrongly tells you to
run `t3 browser setup` for AppArmor. The manifest sets
`T3CODE_SERVER_BROWSER_SANDBOX=0` so Chrome runs without its own inner sandbox.
Both server-side preview paths launch in a separate reduced Flatpak sandbox
with only the browser resources, selected profile, and file-transfer staging
directory exposed. T3/provider credentials and project directories are hidden
from that browser. Network access remains shared, including local development
servers; the HTML renderer also retains its public-only proxy restrictions.

For an older installation, set it locally and restart T3 Code:

```bash
flatpak override --user --env=T3CODE_SERVER_BROWSER_SANDBOX=0 com.t3tools.t3code
```

That override alone does not add the separate browser sandbox to older builds.
Setting the value to `1` requires Chrome's own sandbox as well; on installations
that block user namespaces, previews fail rather than retrying without isolation.

## Sandbox

The default sandbox grants display (Wayland with X11 fallback), GPU (`--device=dri`),
KVM (`--device=kvm`), PulseAudio microphone input (`--socket=pulseaudio`), IPC,
network, portal-based file picking, cursor theme access,
`T3CODE_SERVER_BROWSER_SANDBOX=0`, and app-private `--persist` directories (see
[Default permissions](#default-permissions)). It does not grant access to the
full home directory, SSH agent, GPG agent, host command execution, unscoped host
keyrings, host private keys, or broad host filesystems.
SSH-agent and GPG-agent access are available through explicit user overrides
described below. These are optional authentication permissions, not requirements
for launching T3 Code or using every provider.

Provider CLIs can be installed into app data with the sandbox-local helper below.
Project directory access still requires an explicit per-path override.

## Sandbox runtime tools

The Flatpak bundles sandbox-local `node`, `npm`, `npx`, `corepack`, `git`, `make`, OpenSSH client tools, the `gh`, `glab`, and `tea` hosting CLIs, and static GPL `ffmpeg` with `libx264` (see [Optional Android emulator](#optional-android-emulator) for license details). These are real binaries inside `/app`, not host wrappers. The launcher adds the app-private `~/.local/bin` to `PATH`, never the host's. The manifest does not grant host command execution, home access, or SSH-agent access.

The launcher configures a non-symlinked `TMPDIR` (the resolved
`$XDG_RUNTIME_DIR/app/com.t3tools.t3code`, falling back to `/tmp`, so Codex's
`--output-last-message` does not reject a symlinked parent directory), npm
globals and cache under T3 Code app data, optional Pixi and tool extension
directories, and Android/Java directories when present:

```bash
NPM_CONFIG_PREFIX=${XDG_DATA_HOME:-$HOME/.local/share}/npm-global
NPM_CONFIG_CACHE=${XDG_CACHE_HOME:-$HOME/.cache}/npm
PATH=$HOME/.local/bin:$NPM_CONFIG_PREFIX/bin:/app/bin:/app/tools/*/bin:$PATH:$PIXI_HOME/bin
```

When `JAVA_HOME` (or `$XDG_DATA_HOME/t3code/android/java/current`) is available,
the launcher prepends `$JAVA_HOME/bin`. When `ANDROID_HOME` (or
`ANDROID_SDK_ROOT` or `$XDG_DATA_HOME/t3code/android/sdk/current`) is available,
it prepends `$ANDROID_HOME/platform-tools:$ANDROID_HOME/emulator` and appends
`$ANDROID_HOME/cmdline-tools/latest/bin`.

Inside the sandbox, `$HOME/.local/bin` is app-private storage
(`~/.var/app/com.t3tools.t3code/.local/bin`), not the host directory. If an
override such as `--filesystem=home` exposes the host's `~/.local/bin` instead,
the launcher leaves it off `PATH`.

When installed normally, those resolve under `~/.var/app/com.t3tools.t3code/data/npm-global` and `~/.var/app/com.t3tools.t3code/cache/npm`.

## Inspect permissions and tool extensions

Run the read-only controller from a host terminal in this repository. It
requires Python 3.9 or newer and Flatpak with `flatpak info --file-access`.

```bash
./scripts/t3-flatpak-ctl status
./scripts/t3-flatpak-ctl doctor
./scripts/t3-flatpak-ctl check-path "$HOME/Dev/my-project"
./scripts/t3-flatpak-ctl plan project "$HOME/Dev/my-project"
./scripts/t3-flatpak-ctl plan extension my-tools com.t3tools.t3code.Tools.Example
```

The default inspection scope is the user installation. Use `--system`
before `status`, `doctor`, or `check-path` to inspect the default system
installation.
`status --json` reports the same fields as the text view without override
environment values. It shows the app manifest, global and per-app overrides,
Flatpak's installed permission defaults, and readable running instances
separately. An instance can still be on an older build or have different
permissions due to its launch options.

`doctor` (and `doctor --json`) runs read-only, offline checks against the
installed app, effective permissions, running instances, and a short probe
inside a fresh sandbox (required `--persist` directories, broken or shadowed
provider binaries, an outdated or static `host-exec` shim, sandbox `ssh-auth` reachability when enabled, GitHub
SSH/HTTPS remote mismatches under `~/.t3/projects`, stale running builds, and
`statev2.sqlite` disk usage). It exits `0` when there are no errors (including
warnings and info notes) and `1` when any error is found.

`check-path` prints Flatpak's file-access estimate for the requested and
resolved paths when they differ. A running process or a portal grant can
have different access. A matching Tools ref has the declared architecture
and branch. The mounted-tool list comes from each running instance.

`plan` prints a command and a restart reminder. Project plans use a
read-only filesystem grant. Extension plans take a remote you choose and
use the branch declared by the app. Verify the publisher and the remote
before using the printed install command.

## Optional host command shim

If you have already authorized host command execution for this Flatpak, you
can explicitly install the `host-exec` shim into T3 Code's app data:

```bash
flatpak run --command=t3code-install-host-exec com.t3tools.t3code
```

The installer adds no Flatpak permissions. With the default permissions the
host portal denies the shim's requests. An authorized shim runs commands with
your host user's access, so use it only for commands you trust.

Run `host-exec pwd` in a T3 Code shell to check the working directory on the
host. The shim runs commands with `flatpak-spawn --host --watch-bus` inside
`/bin/bash -lc`, prepending `/home/linuxbrew/.linuxbrew/bin`,
`/home/linuxbrew/.linuxbrew/sbin`, `$HOME/.local/bin`, and
`$HOME/.microsandbox/bin` to `PATH`. It maps `.t3`, `.pi`, `.gemini`, `.codex`,
`.claude`, `.ssh`, `.agents`, `.agent-private`, and `.local/bin` (when the
sandbox path matches the app-private directory), including T3 worktrees, when
the sandbox reports the home path under either the logical or physical path
(such as `/home/…` or `/var/home/…`). Note that `.agent-private` is not
currently a `--persist` entry in `com.t3tools.t3code.yml`.
The installer symlinks `npm-global/bin/host-exec` to
`/app/lib/t3-host-exec/host-exec` inside the app, so app updates also update it.
Older installs are separate copies. To replace one, save any local
customizations and rerun the installer with `--replace` after the app ID.

Under the default sandbox permissions, `~/.local/bin` is app-private and
separate from the host's `~/.local/bin` (if you grant `--filesystem=home`,
the launcher omits `~/.local/bin` from `PATH`). A command that `host-exec`
installs into the host's `~/.local/bin` works through `host-exec` but is
missing inside T3 Code. If it is a script in a directory T3 Code can already
read, link it from a T3 Code shell without `host-exec`:

```bash
ln -s "/path/to/my-tool/my-script.sh" "$HOME/.local/bin/my-tool"
```

The script then runs inside the sandbox with T3 Code's bundled tools and paths.

## Optional Android emulator

Android support is opt-in. The default install downloads no Android SDK or Java.
The bundle includes FFmpeg with x264 for Android video streaming. This FFmpeg
binary is GPL-licensed; its and x264's license texts are in
`/app/share/licenses/t3code`. The exact source revisions and build instructions
are in `com.t3tools.t3code.yml`. An explicit `SERVE_EMU_FFMPEG` still selects
the user's chosen executable.
Run diagnostics to see the SDK, Java, and KVM state available inside the
Flatpak:

```bash
flatpak run --command=t3code-android-diagnostics com.t3tools.t3code
```

To install the pinned Microsoft Java 17 runtime and official Android command
line tools into T3 Code app data, choose an x86_64 system image:

```bash
flatpak run --command=t3code-android-setup com.t3tools.t3code \
  --system-image 'system-images;android-36;google_apis;x86_64'
```

The helper verifies the Java and command-line tools SHA-256 checksums published
by [Microsoft](https://learn.microsoft.com/en-us/java/openjdk/download) and
[Android Developers](https://developer.android.com/studio/) before extracting
them, then uses Google's `sdkmanager` to install platform-tools, the emulator,
and the selected image. Without the flag, the helper prints the terms link and
requires you to type `accept` before downloading, then passes that consent to
`sdkmanager --licenses`. Add `--accept-licenses` only after reviewing and
explicitly accepting [Google's Android SDK terms](https://developer.android.com/studio/terms).
The SDK, Java, preferences, and AVDs
remain under T3 Code app data; T3 Code must restart after setup so its device
host discovers the new SDK. Setup verifies the license record, executable
tools, and package metadata before switching to a new generation. Failures
leave active generations in place.

The Flatpak grants only `/dev/kvm` for emulator acceleration. Without usable
KVM access, emulator acceleration checks report the limitation; a system image
may still run with software acceleration. A host SDK can be used as a secondary
option by exposing only that SDK directory read-only. If the host SDK is not at
`$HOME/Android/Sdk`, substitute its actual path in both options, then restart
T3 Code:

```bash
flatpak override --user \
  --filesystem="$HOME/Android/Sdk:ro" \
  --env=ANDROID_HOME="$HOME/Android/Sdk" \
  com.t3tools.t3code
```

If that SDK does not have a Java runtime visible in the sandbox, install only
the pinned JDK into app data; this does not change the read-only SDK:

```bash
flatpak run --command=t3code-android-setup com.t3tools.t3code install-java
```

The launcher honors explicit `ANDROID_HOME`, `ANDROID_SDK_ROOT`, `JAVA_HOME`,
and Android state-directory variables. When `ANDROID_HOME` is active, it also
prepends `-gpu swangle` to `EXPO_DEVICE_HUB_EMULATOR_EXTRA_ARGS` (unless already
present) so explicit user GPU options later in that variable still win. The
packaged `android/device-hub.mjs` preload hook adds still screenshots without
starting the video stream and ADB fallbacks for emulator name lookup and
shutdown for the reviewed `expo-device-hub` version (`0.26.1`).
`t3code-android-setup` accepts `setup` (default), `install-java`, and
`diagnostics`. Setup refuses to alter an SDK or Java
selected by an external override; clear those variables before installing the
full app-private SDK. The `install-java` action honors the selected read-only
SDK and leaves it unchanged. It never grants host home access,
`--device=all`, or host command execution.

## Install individual command-line tools

In a T3 Code terminal, run the setup command once, then choose your own
[Pixi global tools](https://pixi.prefix.dev/latest/global_tools/introduction/).
For example, install any subset of these four tools:

```sh
t3code-tools-setup
pixi global install patch rsync tmux shellcheck
pixi global list
pixi global update
pixi global uninstall tmux
```

Setup downloads Pixi from GitHub and checks the pinned SHA-256 before
installing it. Use `"$PIXI_HOME/bin/pixi" self-update` to update this copy of Pixi. T3 Code never
downloads these tools at startup. Pixi stores its environments and manifest
under `$XDG_DATA_HOME/t3code/pixi` and caches downloads under
`$XDG_CACHE_HOME/pixi`. Its bin directory comes last on the terminal and
agent PATH, so existing commands keep precedence. If another Pixi is first
on PATH, use `"$PIXI_HOME/bin/pixi"` in place of `pixi` above.

Pixi uses conda-forge by default. Only install packages you trust. They run
with T3 Code's permissions, including access to mounted projects.

## Optional tool extensions

Separately maintained tool sets can use the `com.t3tools.t3code.Tools`
extension point. Extensions are installed explicitly; installing or updating
T3 Code does not automatically download them.

For a separately maintained toolset, configure its remote and install its
matching branch. Replace the example remote and extension name below with
those supplied by its maintainer:

```bash
flatpak install --user <remote> com.t3tools.t3code.Tools.Example//26.08
```

The extension branch must match T3 Code's Freedesktop runtime version, currently
`26.08`. A runtime upgrade requires a matching extension build. Restart T3 Code
after installing, updating, or removing an extension.

Extensions mount at `/app/tools/<Name>`. The launcher adds their existing `bin`
directories to `PATH` in glob order, after npm globals and `/app/bin`,
but before the inherited runtime paths. Flatpak registers each extension's
`lib` directory with the dynamic loader. Tool-specific configuration belongs
in the extension. Extension loading adds no sandbox permissions, but extension
commands run with the application's existing access to app data, network, and
mounted projects. Only install extensions from maintainers you trust.

The [integration check](tests/README.md) runs in CI after the application build.
It installs the bundle under a disposable account, builds and installs
`tests/extension-fixture/com.t3tools.t3code.Tools.Test.yml`, verifies command
and shared-library loading, then uninstalls the fixture and checks the launcher
again. The fixture has no rpath, so successful execution checks Flatpak's
library loading as well as command discovery. A separate Flatpak installation
still shares app data; use a disposable OS account for local runs.

## Provider CLIs

Install supported provider CLIs from inside the Flatpak sandbox:

```bash
flatpak run --command=t3code-install-provider com.t3tools.t3code codex
flatpak run --command=t3code-install-provider com.t3tools.t3code claude
flatpak run --command=t3code-install-provider com.t3tools.t3code opencode
flatpak run --command=t3code-install-provider com.t3tools.t3code pi
```

The helper accepts `codex`, `claude`, `opencode`, or `pi`, and installs the
mapped npm package into the same app-owned npm prefix used by the launcher. The
Pi package is installed with npm lifecycle scripts disabled.
Grok and Cursor agent installs are intentionally not supported by this helper.

To use Gemini models with Pi, create a Gemini API key in
[Google AI Studio](https://aistudio.google.com/), then open a terminal in T3
Code and run:

```bash
pi auth login google --api-key
```

Enter the key at Pi's prompt. In **Settings > Providers**, enable Pi and refresh
its status, then select Pi and a Google Gemini model in a T3 Code thread. Pi
stores the key in its sandbox-local `~/.pi/agent/auth.json`, which
persists across restarts. Keep that file private. To remove the stored Pi
credential, run `pi auth logout google`; revoke the key in Google AI Studio if
you also want to disable it at Google. If a custom Pi provider instance uses a
different home or `PI_CODING_AGENT_DIR`, sign in using that same configuration.

Gemini API usage is billed separately from the Antigravity subscription quota.
Google AI Pro includes monthly Google Cloud developer credits that can be used
for eligible Gemini API usage after you claim them through the
[Google Developer Program](https://developers.google.com/profile/help/benefits)
and link an eligible billing account. Some billing plans require a prepaid
balance, and usage beyond available credits can incur charges. Check model
availability and billing in your Google account.

The helper stops if an app-private `~/.local/bin/<provider>` launcher would
take precedence over the npm install, or if `$NPM_CONFIG_PREFIX/bin/<provider>`
is a symlink pointing outside `$NPM_CONFIG_PREFIX/lib/node_modules/`. T3 Code
enables one-click in-app updates for existing-mode provider CLIs installed in
the Flatpak's npm prefix (as well as supported native updaters such as Claude
Code's `~/.local/bin/claude`), but not for manually extracted binaries in other
paths. To switch back to npm-installed updates for a provider, remove the
shadowing `~/.local/bin/<provider>` launcher (and any foreign symlink at
`$NPM_CONFIG_PREFIX/bin/<provider>`), clear any custom binary path in
**Settings > Providers**, and rerun `t3code-install-provider <provider>`.

Claude Code can also be installed with Anthropic's native installer, which
T3 Code suggests during setup. Run it in a T3 Code terminal:

```bash
curl -fsSL https://claude.ai/install.sh | bash
```

It keeps versions in `$XDG_DATA_HOME/claude/versions` and its `claude` launcher in
the app-private `~/.local/bin`. Both persist, so `claude update` and T3 Code's
update button switch to the new version.

Installing a provider downloads executable code into the T3 Code Flatpak
sandbox. That code can access T3 Code app data and any project paths explicitly
mounted into the Flatpak later. It does not gain broad host filesystem access
unless you grant it.

## Google Antigravity

Use T3 Code's built-in Antigravity provider. Its managed installation runs
Google's official agent through the
[Agent Client Protocol (ACP)](https://antigravity.google/docs/cli/acp), inside
the Flatpak sandbox. The Antigravity IDE and a host installation are not
required.

Use the T3 Code 0.1.11 package or newer. The previous 0.1.9 package downloaded
Antigravity 1.4.5, which upstream now marks as unsupported. This package uses
the current CLI installer and sign-in flow from
[T3 Code 0.1.11](https://github.com/pingdotgg/t3code/releases/tag/v0.1.11).
Updating the Flatpak does not install an agent automatically; use the provider's
**Install** or **Update** action to replace an older managed runtime.

Open **Settings > Providers**, select the local environment, and enable
**Antigravity**. Leave **Binary path** blank and use **Install** there, then
choose **Sign in**. Finish the Google sign-in in your browser and wait for
T3 Code to confirm account access and load the available models. If Google
shows a code, paste it or the page's full address into T3 Code's sign-in dialog.
The separate
`t3code-install-provider` helper installs npm-based providers; Antigravity's
download, validation, and updates belong to its provider settings.

For a Gemini API key, select that sign-in method in the Antigravity provider
settings, enter the key, and choose **Connect**. T3 Code keeps the key outside
its settings file. An ambient `GEMINI_API_KEY` does not override the method
selected for that provider instance.

The managed provider uses its own profile in app data for sign-in; it does not
need access to the host's Antigravity credentials or Secret Service. The agent
runs with the same mounted projects as T3 Code. The model list comes from
Google for your account and this client; T3 Code identifies itself as T3 Code.

The managed runtime and each instance's sign-in are already stored under the
persisted `~/.t3` directory. Global Antigravity skills and rules use the
separately persisted, app-private `~/.gemini` directory. Inside a T3 Code
terminal, put shared skills in `~/.gemini/config/skills` or
`~/.gemini/antigravity-cli/skills`. Project skills belong in the mounted
project's `.agents/skills` or `.gemini/skills`. A host Antigravity installation's
settings and credentials are separate.

For an older Flatpak without `.gemini` persistence, add the mapping before
creating shared skills, then restart T3 Code:

```bash
flatpak override --user --persist=.gemini com.t3tools.t3code
```

This maps the directory to T3 Code's app data; it does not expose the host's
`~/.gemini`. If `--filesystem=home` has been granted separately, Flatpak ignores
these persistence mappings and uses the host home instead.

If setup fails, first update the Flatpak, clear any custom **Binary path**,
and install or update the managed runtime in provider settings. Use **Refresh
provider status** after signing in. Installing a separate `agy` on the host
does not update the sandbox's managed runtime. Missing models, account access,
or quota errors must be resolved through the Google account or provider
message; changing Flatpak filesystem permissions does not grant model access.

## Persistent data

Without home directory access, `$HOME` inside the sandbox is a temporary
filesystem that is discarded when T3 Code exits. Only
`~/.var/app/com.t3tools.t3code` and explicitly granted project paths survive.
The package therefore maps every state location T3 Code and its tools use into
that app directory:

| Inside the sandbox | Stored on the host | Contents | Mechanism |
|---|---|---|---|
| `~/.t3` | `~/.var/app/com.t3tools.t3code/.t3` | T3 Code settings, keybindings, threads (`userdata/statev2.sqlite`), login tokens, secrets, worktrees | `--persist=.t3` |
| `~/.agents` | `~/.var/app/com.t3tools.t3code/.agents` | Cross-agent global skills (`~/.agents/skills`) shared across sandboxed providers | `--persist=.agents` |
| `~/.pi` | `~/.var/app/com.t3tools.t3code/.pi` | Pi settings, sessions, and provider credentials (including `agent/auth.json`) | `--persist=.pi` |
| `~/.codex` | `~/.var/app/com.t3tools.t3code/.codex` | Codex CLI config and auth | `--persist=.codex` |
| `~/.claude` | `~/.var/app/com.t3tools.t3code/.claude` | Claude Code config, including `.claude.json` | `--persist=.claude` + `CLAUDE_CONFIG_DIR` |
| `~/.gemini` | `~/.var/app/com.t3tools.t3code/.gemini` | Antigravity global skills and rules; managed provider sign-ins stay under `~/.t3` | `--persist=.gemini` |
| `~/.local/bin` | `~/.var/app/com.t3tools.t3code/.local/bin` | launchers from native installers such as Claude Code's; not the host `~/.local/bin` | `--persist=.local/bin` |
| `~/.ssh` | `~/.var/app/com.t3tools.t3code/.ssh` | sandbox-local SSH configuration and verified `known_hosts`; not the host SSH directory | `--persist=.ssh` |
| `$XDG_CONFIG_HOME/git/config` | `~/.var/app/com.t3tools.t3code/config/git/config` | `git config --global` settings | launcher creates the file so git prefers it over `~/.gitconfig` |
| `~/.emulator_console_auth_token` | `~/.var/app/com.t3tools.t3code/data/t3code/android/emulator-console-token` | Android emulator console token, so T3 Code still recognizes emulators left running from an earlier session | launcher copies it into place |
| `$HISTFILE` | `~/.var/app/com.t3tools.t3code/.local/state/bash/history` | terminal shell history | launcher sets `HISTFILE` |
| `$XDG_CONFIG_HOME`, `$XDG_DATA_HOME`, `$XDG_CACHE_HOME` | `~/.var/app/com.t3tools.t3code/{config,data,cache}` | Electron profile, OpenCode, npm globals and cache | Flatpak default |
| `$XDG_DATA_HOME/t3code/android/{sdk,java,user,user/avd}` | `~/.var/app/com.t3tools.t3code/data/t3code/android/…` | Optional Android SDK, JDK, preferences, and AVDs | `t3code-android-setup` and launcher |
| `$XDG_DATA_HOME/t3code/pixi`, `$XDG_CACHE_HOME/pixi` | `~/.var/app/com.t3tools.t3code/{data/t3code/pixi,cache/pixi}` | Optional Pixi binary, environments, and download cache | `t3code-tools-setup` and launcher (`PIXI_HOME`, `PIXI_CACHE_DIR`) |
| `$XDG_DATA_HOME/claude/versions` | `~/.var/app/com.t3tools.t3code/data/claude/versions` | Native Claude Code installer versions | Anthropic's native installer |
| `$XDG_CACHE_HOME/t3-preview-transfer` | `~/.var/app/com.t3tools.t3code/cache/t3-preview-transfer` | Temporary per-browser preview upload/download staging (removed on close) | `preview/adapter.mjs` |

`TMPDIR` is set to the resolved `$XDG_RUNTIME_DIR/app/com.t3tools.t3code` (falling
back to `/tmp`); it is ephemeral runtime storage, not persistent.

The app-specific state is separate from the host's `~/.t3`, `~/.agents`, `~/.pi`,
`~/.codex`, `~/.claude`, `~/.gemini`, `~/.ssh`, and `~/.gitconfig`. Host credential and tool
directories are not exposed. If you grant `--filesystem=home`, Flatpak ignores
`--persist` and uses the host home directly. From a terminal opened on a
project, `cd .pi` looks for a `.pi` directory inside that project; use
`cd ~/.pi/agent` to inspect Pi's sandbox-local data. On the host, that data is
stored under `~/.var/app/com.t3tools.t3code/.pi/agent`.

Pi normally uses `~/.pi/agent` for user settings, sessions, and credentials.
A custom `PI_CODING_AGENT_DIR` or Pi `sessionDir` outside this persisted tree
needs its own persistent destination. Project-local `.pi` configuration is
separate and is available only when that project is explicitly granted access.

T3 Code worktrees live under `~/.t3/worktrees` inside the sandbox. Host-side
git sees those worktree paths as missing, so `git worktree prune` on the host
(which `git gc` also runs for entries older than `gc.worktreePruneExpire`,
three months by default) would drop their metadata. Manage those worktrees
from inside T3 Code.

## Optional SSH-agent access

Git can authenticate to SSH remotes through the host SSH agent without reading
host private-key files or running host commands. Opt in with:

```bash
flatpak override --user --socket=ssh-auth com.t3tools.t3code
```

Restart T3 Code. On the host, ensure the agent contains the intended key.
Inside T3 Code's terminal, `ssh-add -l` lists the available agent identities.
Git then uses the bundled SSH client for authentication.

The package already includes `--persist=.ssh`, so current builds do not need a
separate persistence override. For an older build without it, use:

```bash
flatpak override --user --persist=.ssh --socket=ssh-auth com.t3tools.t3code
```

Every provider, extension, and project subprocess inherits agent access. An
agent does not normally disclose private-key material, but those processes can
request authentication with its loaded keys while access lasts. Prefer a
dedicated agent containing a limited-scope key. Where supported, load it with
`ssh-add -c` for per-use confirmation and `ssh-add -t` for a limited lifetime.
Hardware-backed keys requiring touch can provide another confirmation boundary.

The app has its own persistent `~/.ssh/config` and `~/.ssh/known_hosts`. Configure
host aliases there and verify server fingerprints against a trusted source,
such as the hosting service's published fingerprints. Do not disable host-key
checking or blindly trust `ssh-keyscan` output. The host's SSH config and known
hosts are not automatically imported.

To revoke agent access, run:

```bash
flatpak override --user --nosocket=ssh-auth com.t3tools.t3code
```

Restart the application after revoking access. Users who previously granted
host credential directories or the host command bridge should also revoke
those older overrides:

```bash
flatpak override --user --nofilesystem=~/.ssh --nofilesystem=~/.gnupg \
  --nofilesystem=~/.local/bin --no-talk-name=org.freedesktop.Flatpak com.t3tools.t3code
```

These revocations cannot undo earlier credential disclosure. Agent access is a
separate permission and does not require any of those directory or D-Bus grants.
See [the disposable SSH boundary checks](tests/ssh-boundary.md) for runtime validation.

## Optional GPG-agent access

If your workflow needs the host GPG agent, for example for GPG-signed Git
commits, grant access and preserve sandbox-local GnuPG state with:

```bash
flatpak override --user --socket=gpg-agent --persist=.gnupg com.t3tools.t3code
```

Restart T3 Code after changing permissions. This preserves the sandbox's own
`~/.gnupg` under `~/.var/app/com.t3tools.t3code/.gnupg`; it does not expose or
import the host's `~/.gnupg`, public keyring, or configuration. The socket grant
alone does not install a GPG client or configure Git signing. Check that `gpg`
is available inside T3 Code's terminal and configure the required public keys
and signing identity there. This package does not explicitly bundle GnuPG, and
the SSH boundary test does not validate GPG signing.

All sandbox processes gain access to the agent socket, including providers,
extensions, and project commands. They can request operations permitted by the
agent; do not assume that every request requires fresh confirmation. Only
enable this permission if you trust those processes with that access.

To revoke GPG-agent access:

```bash
flatpak override --user --nosocket=gpg-agent com.t3tools.t3code
```

Restart T3 Code after revoking access. Revocation does not delete the persisted
sandbox-local GnuPG state.

## Project access

T3 Code's private app data lives under `~/.var/app/com.t3tools.t3code` (see
[Persistent data](#persistent-data)). The
default Flatpak sandbox does not grant access to your repositories.

For persistent access to one project directory, add a narrow user override:

```bash
flatpak override --user --filesystem=/path/to/project:rw com.t3tools.t3code
```

If a project is a symlink whose destination lies outside the granted directory,
grant access to the resolved destination as well. Access to the directory
containing a symlink does not expose an otherwise inaccessible target:

```bash
realpath "$HOME/projects/example"
flatpak override --user --filesystem="$(realpath "$HOME/projects/example"):rw" com.t3tools.t3code
```

Here, `$HOME/projects/example` is the symlink. Keep access to its containing
directory if you want to open the project through that link. The additional
grant covers the resolved destination at the time of the command. If the link
is changed to point elsewhere, review and grant its new destination separately.
Do not grant `home` or `host` just to expose arbitrary symlink targets.

To revoke that project later:

```bash
flatpak override --user --nofilesystem=/path/to/project com.t3tools.t3code
```

For a symlink target grant, revoke the actual destination path that was granted,
even if the link has since changed or been removed:

```bash
flatpak override --user --nofilesystem=/actual/path/to/project com.t3tools.t3code
```

Inspect active permissions with:

```bash
flatpak info --show-permissions com.t3tools.t3code
flatpak override --user --show com.t3tools.t3code
```

Mounted project paths are visible to T3 Code and any sandbox-local tools it runs,
including terminals and provider CLIs. Broad `home` or `host` filesystem grants
are intentionally not recommended.

## Building locally

To build the x86_64 Flatpak bundle locally, install Podman and run the Flathub Flatpak build image from the repository root. The named `t3-flatpak-build` volume keeps Flatpak's SDK, build state, and OSTree repository between runs. The generated bundle is written to `out/t3code.flatpak`.

```bash
mkdir -p out
podman run --rm --privileged \
  -v "$PWD":/src:ro \
  -v "$PWD/out":/out \
  -v t3-flatpak-build:/build \
  -e FLATPAK_USER_DIR=/build/flatpak \
  ghcr.io/flathub-infra/flatpak-github-actions:freedesktop-26.08 \
  sh -euxc '
    flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
    flatpak-builder --user --force-clean --install-deps-from=flathub --disable-rofiles-fuse \
      --state-dir=/build/state --repo=/build/repo \
      /build/builddir /src/com.t3tools.t3code.yml
    flatpak build-bundle /build/repo /out/t3code.flatpak com.t3tools.t3code master \
      --runtime-repo=https://flathub.org/repo/flathub.flatpakrepo
  '
```

The container needs network access to Flathub and the upstream source hosts. `--privileged` is required by the supplied build image for its Flatpak build setup. `--force-clean` recreates the build directory, while cached downloads and the repository remain in the named volume. To start with a fresh cache and build repository, remove that volume with `podman volume rm t3-flatpak-build` after stopping other builds that use it.

## Installation and automatic updates

This repository publishes a signed x86_64 Flatpak repository at:

<https://0cwa.github.io/t3-flatpak/>

Add the remote and install T3 Code with:

```bash
flatpak remote-add --user --if-not-exists t3code https://0cwa.github.io/t3-flatpak/t3code.flatpakrepo
flatpak install --user t3code com.t3tools.t3code
```

After installation, normal Flatpak updates discover new T3 Code releases from
the same signed remote:

```bash
flatpak update --user com.t3tools.t3code
```

The standalone app reference is also available for one-click installation:

```bash
flatpak install --user https://0cwa.github.io/t3-flatpak/t3code.flatpakref
```

This package intentionally supports x86_64 only. The manifest and Pages
workflow publish `app/com.t3tools.t3code/x86_64/master`; no aarch64 ref is
promised.

## GitHub Pages publishing setup

The `Publish Flatpak Repository to GitHub Pages` workflow builds an unsigned
x86_64 OSTree repository, transfers it as a short-lived artifact, and uses a
separate trusted job to validate, sign, and publish only the exact application
ref. It generates `t3code.flatpakrepo`, `t3code.flatpakref`, and an install
index under the Pages site.

Before the first publish:

1. Create a dedicated GPG key for this Flatpak repository. Back up the private
   key securely; users trust its public key from the generated descriptors.
2. Add `FLATPAK_GPG_PRIVATE_KEY` as an ASCII-armored GitHub Actions secret.
3. Add `FLATPAK_GPG_KEY_ID` as the signing key ID or fingerprint secret.
4. The AppImage updater uses the default `github.token` to push commits and
   tags, then explicitly dispatches downstream CI and release workflows.
   It dispatches Pages only when `PUBLISH_FLATPAK_REPO` is `true`.
   Optionally add `GH_TOKEN` as a token authorized to push commits and tags;
   its pushes trigger downstream workflows automatically instead. Allow GitHub
   Actions to create pull requests for the bundled-runtime updater.
   Set the repository's default branch to `main` so scheduled workflows use
   the same maintained branch as builds and publishing.
5. Set the public repository variable `PUBLISH_FLATPAK_REPO` to `true` after
   the signing secrets are ready. Automatic publication is restricted to
   `refs/heads/main`; manual dispatch is also restricted to that ref.
6. Optionally set `FLATPAK_REPO_URL` to a custom HTTPS Pages site root without
   the trailing slash or `/repo/`. The workflow appends `/repo/` when it
   generates repository metadata. To keep the documented URL when the GitHub
   repository slug is not `t3-flatpak`, set it to
   `https://0cwa.github.io/t3-flatpak`.
7. In repository Settings → Pages, set the source to **GitHub Actions**. A
   branch/folder Pages source will not deploy this workflow's artifact.

Do not rotate or replace the repository signing key casually. Existing clients
that trusted the generated `.flatpakrepo` may reject future updates after a key
change; plan rotation as a migration while the old key remains available.

The workflow keeps branch-scoped Actions caches for the unsigned build
repository and final signed repository. Cache hits preserve OSTree history and
static-delta inputs; a cache miss is safe because the current x86_64 ref is
rebuilt. The final repository is not pruned, so reachable update history is not
discarded between successful publishes.

## CI and update maintenance

GitHub Actions builds the x86_64 Flatpak bundle on pushes to `main`, pull
requests, and manual dispatches. Release tags matching `v*` or `t3code-v*` run
a verified release workflow that checks the source inputs and runs the full
installed-app regressions before publishing bundle artifacts. The Pages
repository build passes the same checks before its separate signing job.

**This package follows the latest stable T3 Code release automatically.** The
`Update T3 Code AppImage` workflow checks upstream every hour. When GitHub
publishes a SHA-256 `asset.digest`, `update-t3code-appimage.js` pins it
directly without downloading the AppImage (skipping the build when the URL and
digest already match the manifest, and letting Flatpak Builder verify the
downloaded bytes during candidate validation); it falls back to downloading
and hashing the AppImage locally only when no digest is published.

A changed candidate must pass the source tests, Flatpak build, sandbox and
persistence checks, and installed provider/browser/runtime regressions before
the updater changes `main` or creates a release tag. Publication uses the exact
validated manifest and base commit. A failed candidate leaves the published
version in place; a concurrent change to `main` stops promotion so the next
hourly check can validate against the new base. Successful updates publish
their manifest commit and matching `t3code-v...` release tag atomically.

With the default token, the updater checks for existing build,
permission-regression, release, and opted-in Pages runs and requests only
missing workflows. Rerunning the updater recovers interrupted dispatches;
rerun an existing failed downstream run from Actions. With `GH_TOKEN`
configured, pushes trigger downstream workflows automatically instead.

The versioned source URL and SHA-256 in the manifest record the exact input
that was tested for each build. They are updated automatically; they are not
a policy to keep users on a particular T3 version. The updater accepts both
the current `T3-Code-x86_64.AppImage` filename and the older versioned filename.

The Flatpak build removes upstream Electron updater metadata from the extracted
AppImage, verifies Electron's ASAR integrity fuse is off, rewrites the Wayland
desktop name and `.desktop` URI handlers, and runs
`scripts/patch-preview-browser.py` (see [Base and changes from upstream](#base-and-changes-from-upstream)).
Application updates arrive through the Flatpak remote, which replaces
the read-only application as a complete tested build. Keep `x-checker-data`
pointed at `latest-linux.yml`; it is packaging metadata.

The integration patcher and runtime tests discover the active server modules
and generated identifiers from the AppImage. Harmless chunk renames and
identifier renumbering do not require per-release edits. Required patch sites
must still match exactly once, and the full behavioral tests must pass. A real
upstream integration change can therefore stop an update with an actionable
compatibility failure, while ordinary compatible releases publish automatically.

The scheduled `Update Bundled Runtime Pins` workflow keeps the sandbox-local
Node.js, Git, OpenSSH and optional Pixi bootstrap pins current independently from T3 Code
AppImage releases (it does not update `gh`, `glab`, `tea`, `make`, `ffmpeg`, or `x264`). It stays within the currently pinned major versions by
default, validates the updater scripts and launchers, and opens a pull request
instead of publishing directly to `main`. Use its manual `allow_major` input
when you intentionally want to review a major runtime upgrade.

Codeberg/Forgejo Actions support is available in `.forgejo/workflows/build.yml`.
It targets a privileged `tumbleweed` runner container, installs build and check
dependencies, runs `bash tests/check-publication.sh source`, builds the x86_64
Flatpak bundle with network access to Flathub and GitHub release assets, and
uploads `t3code.flatpak` and `t3code.flatpak.sha256` as the `t3code-flatpak`
artifact. If hosted Codeberg CI is required instead of a runner that supports
privileged Flatpak builds, Woodpecker is the practical Codeberg-hosted path.

## Contributor credits

[Matěj Cepl (@mcepl)](https://github.com/mcepl) contributed the work in
[#2](https://github.com/0cwa/t3-flatpak/pull/2),
[#4](https://github.com/0cwa/t3-flatpak/pull/4),
[#5](https://github.com/0cwa/t3-flatpak/pull/5),
[#6](https://github.com/0cwa/t3-flatpak/pull/6),
[#7](https://github.com/0cwa/t3-flatpak/pull/7),
[#8](https://github.com/0cwa/t3-flatpak/pull/8),
[#10](https://github.com/0cwa/t3-flatpak/pull/10), and
[#11](https://github.com/0cwa/t3-flatpak/pull/11). Those contributor commits
were preserved when the changes were integrated through
[#13](https://github.com/0cwa/t3-flatpak/pull/13) and
[#15](https://github.com/0cwa/t3-flatpak/pull/15). The related updater fix
in [#16](https://github.com/0cwa/t3-flatpak/pull/16) also includes a
`Co-authored-by` commit trailer crediting Matěj. Three early commits in #2
retain `Unknown` as their original Git author name; this acknowledgement
makes the PR-level attribution explicit without rewriting their history.

The work in #6, #7, and #8 was adapted from earlier **Codefloe** commits,
as documented in those pull requests. Credit for that source work belongs
alongside the contributors who adapted and integrated it.
