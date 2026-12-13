# Agent instructions

- The sandbox's `$HOME` is wiped on exit. Put new state under the XDG directories or a `--persist` path in `com.t3tools.t3code.yml`, and cover it in `tests/check-home-persistence.sh`.
- Host and sandbox have different homes, PATHs, git configs and SSH agents. Say which side a command ran on, and check the side where the bug happens.
- Patches to upstream code must match exactly one site or fail the build. Add a fixture to `tests/test_preview_patch.py` for each new upstream shape, and keep old shapes only while a supported release needs them.
- When upstream changes its `expo-device-hub` version, review `android/device-hub.mjs` against the new files, update its hashes and `REVIEWED_EXPO_DEVICE_HUB_VERSION` in `scripts/patch-preview-browser.py`, and run `tests/check-android-device-hub.mjs` against that version.
- Keep default permissions narrow. Explain any `finish-args` change in `docs/flatpak-security.md` and update `scripts/check-flatpak-security.py`.
- Run `bash tests/check-publication.sh source` for every change. Changes to packaging, the launcher or patches also need the `installed` check, which CI runs on pull requests.
- Installed tests write to `~/.var/app/com.t3tools.t3code`, even with a separate `FLATPAK_USER_DIR`. Run them in CI or a disposable account, never the user's own.
- A fix is live only after the new build is installed and T3 Code restarts. `scripts/t3-flatpak-ctl status` shows whether the running build is older.
