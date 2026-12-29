# Maintainer notes: packaging changes from upstream

This note records the internal changes the Flatpak build applies on top of the
upstream `x86_64` T3 Code AppImage. For the user-facing summary, see
[`README.md`](../README.md#how-this-flatpak-is-configured). For sandbox and
browser-isolation boundaries, see [`flatpak-security.md`](flatpak-security.md).

## Build-time changes (`com.t3tools.t3code.yml`)

- Removes `app-update.yml` and `dev-app-update.yml` from the extracted AppImage
  so updates arrive only through Flatpak.
- Edits `t3code.desktop` to set `Exec=startt3code %U`, switch the icon to
  `com.t3tools.t3code`, add `x-scheme-handler/t3code`, and remove
  `x-scheme-handler/t3code-dev`.
- Checks the `t3code` binary's Electron fuse wire header and verifies
  `EnableEmbeddedAsarIntegrityValidation` is not enabled before modifying
  `resources/app.asar`.
- Runs `scripts/patch-preview-browser.py --rewrite-desktop-name` to rewrite
  `com.t3tools.T3Code.desktop` to `com.t3tools.t3code.desktop` in `app.asar`
  (updating per-file integrity hashes) so Wayland compositors match the window
  to the exported desktop entry.
- Runs `scripts/patch-preview-browser.py` on `app.asar` (every required site
  must match exactly once):
  - **Preview browser isolation:** routes both server-side preview browser paths
    through `/app/lib/t3-preview/` (`adapter.mjs`, `launch.mjs`, `paths.mjs`,
    `supervisor.mjs`) in a reduced child Flatpak sandbox.
  - **Secret storage:** wraps Electron's `safeStorage` via
    `/app/lib/t3-secret/safe-storage.cjs` and `portal-secret.py` to fall back
    to `org.freedesktop.portal.Secret`.
  - **Android device hub:** preloads `/app/lib/t3-android/device-hub.mjs` into
    the reviewed `expo-device-hub` version (`0.26.1`) for `/api/screenshot`
    without starting video streaming, plus ADB fallbacks for AVD name lookup
    (`ro.boot.qemu.avd_name` / `ro.kernel.qemu.avd_name`) and shutdown
    (`shell reboot -p` when `emu kill` fails). Replaces the missing-SDK error
    with Flatpak setup instructions.
  - **PR watch:** tracks and reports optional checks that appear late after
    required checks pass (`remaining-checks-finished`), and validates upstream's
    goal-delivery routing contract. From v0.1.18 the evaluation lives in its
    own `pullRequestWatch` chunk, and the late wake also waits while a known
    approval hold is open, as upstream's own settled wake does.

## Launcher (`startt3code`)

- Honors a nonempty `TMPDIR` override, requiring an existing writable,
  searchable directory. Otherwise creates a mode `700` per-launch directory
  under `$XDG_CACHE_HOME/tmp/t3code` (falling back to the app's host-backed
  `~/.var/app/$FLATPAK_ID/cache`, never the ephemeral `$HOME/.cache`). Uses
  `/var/tmp` when Flatpak mounts the same cache directory there, keeping
  Unix socket paths short even with long home directory names. Resolves
  symlinked parents in both cases for Codex's `--output-last-message` (#48).
  An exit trap removes only the directory this launcher created, preserving
  overrides and other sessions. If processes remain in the Flatpak instance,
  cleanup runs in the background after they exit. Uncatchable termination can
  leave leftovers. There is no age-based pruning of potentially active files.
- On Wayland, passes `--ozone-platform-hint=auto`, `--enable-wayland-ime`, and
  `--wayland-text-input-version=3`, plus `--disable-gpu-sandbox` when
  `/dev/nvidia0` exists.
- When `ANDROID_HOME` is active, prepends `-gpu swangle` to
  `EXPO_DEVICE_HUB_EMULATOR_EXTRA_ARGS` unless `-gpu swangle` is already set, so
  explicit user GPU flags later in the value still win.
- Wires up `ANDROID_USER_HOME`, `ANDROID_AVD_HOME`, `JAVA_HOME`,
  `NPM_CONFIG_PREFIX`, `NPM_CONFIG_CACHE`, `PIXI_HOME`, `PIXI_CACHE_DIR`,
  `CLAUDE_CONFIG_DIR`, `$XDG_CONFIG_HOME/git/config`, `HISTFILE`, and the
  ephemeral `~/.emulator_console_auth_token` copy (mode `600`).
- Appends `/app/tools/*/bin` after `/app/bin` and `$PIXI_HOME/bin` last on
  `PATH`; adds app-private `~/.local/bin` first only when it matches
  `~/.var/app/com.t3tools.t3code/.local/bin`.

## Host command shim (`host-exec/host-exec`)

- Runs commands via `flatpak-spawn --host --watch-bus` inside `/bin/bash -lc`,
  prepending `/home/linuxbrew/.linuxbrew/bin`,
  `/home/linuxbrew/.linuxbrew/sbin`, `$HOME/.local/bin`, and
  `$HOME/.microsandbox/bin` to `PATH`.
- Remaps the working directory into `~/.var/app/com.t3tools.t3code/…` for
  `.t3`, `.pi`, `.gemini`, `.codex`, `.claude`, `.ssh`, `.agents`,
  `.agent-private`, and `.local/bin` when the sandbox path matches the
  app-private directory (under either the logical or physical home path).
  `.agent-private` is not currently a `--persist` entry in
  `com.t3tools.t3code.yml`.

## Runtime pin updater scope

`scripts/update-bundled-runtime-pins.js` updates only the `nodejs`, `git`, and
`openssh` source pins in `com.t3tools.t3code.yml` plus the Pixi bootstrap pin in
`t3code-tools-setup`. It does not update `gh`, `glab`, `tea`, `make`, `ffmpeg`,
or `x264`.
