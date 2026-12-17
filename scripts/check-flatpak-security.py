#!/usr/bin/env python3
"""Source-level regression check; not a Flatpak runtime confinement test."""

import argparse
import configparser
from pathlib import Path
import posixpath
import re
import sys


def read_permissions(source):
    import yaml

    class ManifestLoader(yaml.SafeLoader):
        """Reject ambiguous duplicate keys instead of silently checking one value."""

        def construct_mapping(self, node, deep=False):
            self.flatten_mapping(node)
            keys = set()
            for key_node, _ in node.value:
                key = self.construct_object(key_node, deep=deep)
                if not isinstance(key, str) or key in keys:
                    raise yaml.constructor.ConstructorError(
                        None, None, "manifest keys must be unique strings", key_node.start_mark
                    )
                keys.add(key)
            return super().construct_mapping(node, deep=deep)

    try:
        manifest = yaml.load(source, Loader=ManifestLoader)
    except yaml.YAMLError as error:
        raise ValueError(error) from error
    if not isinstance(manifest, dict):
        raise ValueError("manifest must be a YAML mapping")
    permissions = manifest.get("finish-args")
    if not isinstance(permissions, list) or not all(
        isinstance(permission, str) for permission in permissions
    ):
        raise ValueError("finish-args must be a list of strings")
    return permissions


UNSAFE_SESSION_BUS_NAMES = (
    "org.freedesktop.Flatpak",
    "org.freedesktop.secrets",
    "org.kde.kwalletd",
    "org.kde.kwalletd5",
    "org.kde.kwalletd6",
)


def includes_unsafe_session_bus_name(name):
    if name == "*":
        return True
    for target in UNSAFE_SESSION_BUS_NAMES:
        if name == target:
            return True
        if name.endswith(".*"):
            prefix = name[:-2]
            if target == prefix or target.startswith(prefix + "."):
                return True
    return False


def includes_flatpak_bus_name(name):
    target = "org.freedesktop.Flatpak"
    if name in (target, "*"):
        return True
    if name.endswith(".*"):
        prefix = name[:-2]
        return target == prefix or target.startswith(prefix + ".")
    return False


def unsafe_filesystem(value):
    path, separator, mode = value.rpartition(":")
    if not separator or mode not in {"ro", "rw", "create"}:
        path = value
    base, _, relative = path.partition("/")
    if base in {"~", "home"} or base.startswith("xdg-"):
        # These names expand before Flatpak resolves '..' on the host.
        relative = posixpath.normpath(relative)
        if relative == ".." or relative.startswith("../"):
            return True
    path = posixpath.normpath(path)
    if path.startswith("/"):
        path = "/" + path.lstrip("/")
    # Flatpak also accepts home/path as a home-relative grant.
    if path.startswith("home/"):
        path = "~/" + path[len("home/"):]
    if path in {"home", "host", "host-os", "host-etc", "/", "/home", "/var/home"}:
        return True

    # Recognize equivalent absolute home paths as well as Flatpak's ~/ syntax.
    for home in ("/root", "/var/roothome"):
        if path == home or path.startswith(home + "/"):
            path = "~" + path[len(home):]
            break
    for homes in ("/home/", "/var/home/"):
        if path.startswith(homes):
            _, _, relative = path[len(homes):].partition("/")
            path = "~/" + relative if relative else "~"
            break

    protected_paths = (
        "~/.ssh", "~/.gnupg", "~/.pi", "~/.gemini", "~/.t3", "~/.agents", "~/.codex", "~/.claude",
        "~/.local/bin", "~/.local/share", "~/.config/gnupg", "xdg-config/gnupg", "xdg-data",
    )
    # Reject a protected directory, its children, and a parent exposing it.
    return any(
        path == protected
        or path.startswith(protected + "/")
        or protected.startswith(path + "/")
        for protected in protected_paths
    )


def persists(permissions, directory):
    """Whether finish-args map ~/<directory> onto app-private persistent storage."""
    for index, permission in enumerate(permissions):
        option, separator, value = permission.partition("=")
        if option != "--persist":
            continue
        if not separator and index + 1 < len(permissions):
            value = permissions[index + 1]
        if posixpath.normpath(value) == directory:
            return True
    return False


REQUIRED_PERSISTENT_DIRS = (
    ".t3", ".agents", ".pi", ".gemini", ".codex", ".claude", ".ssh", ".local/bin",
)


def check_permissions(permissions):
    errors = []
    persistent = set()
    watched = {
        "--filesystem",
        "--talk-name",
        "--own-name",
        "--system-talk-name",
        "--system-own-name",
        "--socket",
        "--device",
        "--allow",
        "--persist",
    }
    index = 0
    while index < len(permissions):
        permission = permissions[index]
        index += 1
        option, separator, value = permission.partition("=")
        if option not in watched:
            continue
        if not separator:
            if index == len(permissions) or permissions[index].startswith("--"):
                errors.append(f"missing value for permission: {option}")
                continue
            value = permissions[index]
            index += 1
        if not value:
            errors.append(f"missing value for permission: {option}")
            continue
        if option == "--persist":
            persistent.add(posixpath.normpath(value))
            continue
        unsafe = (
            (option == "--filesystem" and unsafe_filesystem(value))
            or (option in {"--talk-name", "--own-name"} and includes_unsafe_session_bus_name(value))
            or option in {"--system-talk-name", "--system-own-name"}
            or (option == "--socket" and value in {"session-bus", "system-bus", "ssh-auth"})
            or (option == "--device" and value not in {"dri", "kvm"})
            or (option == "--allow" and value == "devel")
        )
        if unsafe:
            errors.append(f"unsafe default permission: {option}={value}")
    for required in REQUIRED_PERSISTENT_DIRS:
        if required not in persistent:
            errors.append(f"missing required persistent directory: {required}")
    return errors


def check_installed_permissions(permissions_path):
    parser = configparser.ConfigParser(interpolation=None, delimiters=("=",))
    parser.optionxform = str
    try:
        content = permissions_path.read_text()
        parser.read_string(content)
    except (OSError, configparser.Error) as error:
        return [str(error)]
    if not parser.has_section("Context"):
        return ["missing [Context] section in installed permissions"]

    errors = []
    context = parser["Context"]
    sockets = [entry for entry in context.get("sockets", "").split(";") if entry]
    if "ssh-auth" in sockets:
        errors.append("SSH agent must be opt-in")
    for socket in sockets:
        if socket in {"session-bus", "system-bus"}:
            errors.append(f"unsafe default permission: --socket={socket}")

    devices = {device for device in context.get("devices", "").split(";") if device}
    if devices != {"dri", "kvm"}:
        errors.append(f"Expected only the narrow dri and kvm grants: {sorted(devices)}")

    persistent = {
        posixpath.normpath(entry)
        for entry in context.get("persistent", "").split(";")
        if entry
    }
    for required in REQUIRED_PERSISTENT_DIRS:
        if required not in persistent:
            errors.append(f"missing required persistent directory: {required}")

    for grant in context.get("filesystems", "").split(";"):
        if grant and unsafe_filesystem(grant):
            errors.append(f"unsafe default permission: --filesystem={grant}")

    features = {feature for feature in context.get("features", "").split(";") if feature}
    if "devel" in features:
        errors.append("unsafe default permission: --allow=devel")

    if parser.has_section("Session Bus Policy"):
        for name, mode in parser["Session Bus Policy"].items():
            if includes_unsafe_session_bus_name(name) and mode != "none":
                errors.append(f"unsafe session bus policy: {name}={mode}")

    if parser.has_section("System Bus Policy"):
        for name, mode in parser["System Bus Policy"].items():
            if mode != "none":
                errors.append(f"unsafe system bus policy: {name}={mode}")

    return errors


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--installed",
        type=Path,
        metavar="PERMISSIONS_FILE",
        help="validate output of `flatpak info --show-permissions`",
    )
    parser.add_argument("manifest", nargs="?", type=Path)
    parser.add_argument("launcher", nargs="?", type=Path)
    args = parser.parse_args(argv)

    if args.installed is not None:
        if args.manifest is not None or args.launcher is not None:
            parser.error("--installed does not take manifest or launcher arguments")
        errors = check_installed_permissions(args.installed)
        if errors:
            sys.exit("FAIL:\n" + "\n".join(errors))
        print("Installed permission checks passed")
        return

    manifest = args.manifest or Path("com.t3tools.t3code.yml")
    launcher = args.launcher or Path("startt3code")
    try:
        permissions = read_permissions(manifest.read_text())
        launcher_source = launcher.read_text()
    except (OSError, ValueError) as error:
        sys.exit(f"FAIL: {error}")
    errors = check_permissions(permissions)
    if re.search(r"\bflatpak-spawn\b", launcher_source):
        errors.append("launcher references flatpak-spawn")
    # Without --persist, ~/.local/bin could only come from a host grant. With it,
    # the directory is app-private storage that native installers write to.
    if re.search(r"\$HOME/\.local/bin|\$\{HOME\}/\.local/bin", launcher_source) and not persists(
        permissions, ".local/bin"
    ):
        errors.append("launcher references ~/.local/bin without --persist=.local/bin")
    if errors:
        sys.exit("FAIL:\n" + "\n".join(errors))
    print("PASS: no known default host-command or credential grants in source")


if __name__ == "__main__":
    main()
