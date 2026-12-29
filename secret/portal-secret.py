#!/usr/bin/env python3
"""Retrieve the app-scoped secret from org.freedesktop.portal.Secret.

Writes the raw secret bytes to stdout on success, never logging them.
"""

import ctypes
import os
import select
import sys
import time


G_BUS_TYPE_SESSION = 2
G_DBUS_CALL_FLAGS_NONE = 0
MIN_SECRET_BYTES = 16
DEFAULT_TIMEOUT_SECONDS = 10.0


def fetch_portal_secret(timeout_seconds=DEFAULT_TIMEOUT_SECONDS):
    gio = ctypes.CDLL("libgio-2.0.so.0")
    glib = ctypes.CDLL("libglib-2.0.so.0")
    gobject = ctypes.CDLL("libgobject-2.0.so.0")

    gio.g_bus_get_sync.argtypes = [
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    gio.g_bus_get_sync.restype = ctypes.c_void_p

    gio.g_unix_fd_list_new.argtypes = []
    gio.g_unix_fd_list_new.restype = ctypes.c_void_p

    gio.g_unix_fd_list_append.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    gio.g_unix_fd_list_append.restype = ctypes.c_int

    glib.g_variant_new_handle.argtypes = [ctypes.c_int32]
    glib.g_variant_new_handle.restype = ctypes.c_void_p

    glib.g_variant_type_new.argtypes = [ctypes.c_char_p]
    glib.g_variant_type_new.restype = ctypes.c_void_p

    glib.g_variant_type_free.argtypes = [ctypes.c_void_p]
    glib.g_variant_type_free.restype = None

    glib.g_variant_builder_new.argtypes = [ctypes.c_void_p]
    glib.g_variant_builder_new.restype = ctypes.c_void_p

    glib.g_variant_builder_end.argtypes = [ctypes.c_void_p]
    glib.g_variant_builder_end.restype = ctypes.c_void_p

    glib.g_variant_builder_unref.argtypes = [ctypes.c_void_p]
    glib.g_variant_builder_unref.restype = None

    glib.g_variant_new_tuple.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_size_t]
    glib.g_variant_new_tuple.restype = ctypes.c_void_p

    glib.g_variant_unref.argtypes = [ctypes.c_void_p]
    glib.g_variant_unref.restype = None

    glib.g_error_free.argtypes = [ctypes.c_void_p]
    glib.g_error_free.restype = None

    gio.g_dbus_connection_call_with_unix_fd_list_sync.argtypes = [
        ctypes.c_void_p,
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    gio.g_dbus_connection_call_with_unix_fd_list_sync.restype = ctypes.c_void_p

    gobject.g_object_unref.argtypes = [ctypes.c_void_p]
    gobject.g_object_unref.restype = None

    err = ctypes.c_void_p()
    conn = gio.g_bus_get_sync(G_BUS_TYPE_SESSION, None, ctypes.byref(err))
    if err:
        glib.g_error_free(err)
        err = ctypes.c_void_p()
    if not conn:
        raise RuntimeError("session D-Bus is unavailable")

    read_fd, write_fd = os.pipe()
    fd_list = None
    out_fd_list = ctypes.c_void_p()
    res = None
    try:
        fd_list = gio.g_unix_fd_list_new()
        if not fd_list:
            raise RuntimeError("could not allocate GUnixFDList")
        fd_index = gio.g_unix_fd_list_append(fd_list, write_fd, ctypes.byref(err))
        os.close(write_fd)
        write_fd = -1
        if err:
            glib.g_error_free(err)
            err = ctypes.c_void_p()
            raise RuntimeError("could not attach secret pipe fd")
        if fd_index < 0:
            raise RuntimeError("could not attach secret pipe fd")

        dict_type = glib.g_variant_type_new(b"a{sv}")
        builder = glib.g_variant_builder_new(dict_type)
        glib.g_variant_type_free(dict_type)
        options_var = glib.g_variant_builder_end(builder)
        glib.g_variant_builder_unref(builder)

        handle_var = glib.g_variant_new_handle(fd_index)
        children = (ctypes.c_void_p * 2)(handle_var, options_var)
        params = glib.g_variant_new_tuple(children, 2)

        res = gio.g_dbus_connection_call_with_unix_fd_list_sync(
            conn,
            b"org.freedesktop.portal.Desktop",
            b"/org/freedesktop/portal/desktop",
            b"org.freedesktop.portal.Secret",
            b"RetrieveSecret",
            params,
            None,
            G_DBUS_CALL_FLAGS_NONE,
            int(timeout_seconds * 1000),
            fd_list,
            ctypes.byref(out_fd_list),
            None,
            ctypes.byref(err),
        )
        # Drop our reference to fd_list immediately so the dup'd write end
        # closes in this process and EOF arrives once the portal finishes.
        gobject.g_object_unref(fd_list)
        fd_list = None
        if out_fd_list:
            gobject.g_object_unref(out_fd_list)
            out_fd_list = ctypes.c_void_p()
        if res:
            glib.g_variant_unref(res)
            res = None
        if err:
            glib.g_error_free(err)
            err = ctypes.c_void_p()
            raise RuntimeError("org.freedesktop.portal.Secret.RetrieveSecret failed")

        deadline = time.monotonic() + timeout_seconds
        chunks = []
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError("timed out waiting for portal secret")
            ready, _, _ = select.select([read_fd], [], [], remaining)
            if not ready:
                raise RuntimeError("timed out waiting for portal secret")
            chunk = os.read(read_fd, 4096)
            if not chunk:
                break
            chunks.append(chunk)
        secret = b"".join(chunks)
        if len(secret) < MIN_SECRET_BYTES:
            raise RuntimeError("portal secret was empty or too short")
        return secret
    finally:
        if fd_list:
            gobject.g_object_unref(fd_list)
        if out_fd_list:
            gobject.g_object_unref(out_fd_list)
        if res:
            glib.g_variant_unref(res)
        if err:
            glib.g_error_free(err)
        if write_fd >= 0:
            os.close(write_fd)
        os.close(read_fd)
        gobject.g_object_unref(conn)


def main():
    try:
        secret = fetch_portal_secret()
    except Exception as error:
        sys.stderr.write(f"portal-secret: {error}\n")
        return 1
    sys.stdout.buffer.write(secret)
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
