"use strict";

const childProcess = require("node:child_process");
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");

const MAGIC = Buffer.from("T3FP1\0", "ascii");
const IV_BYTES = 12;
const TAG_BYTES = 16;
const MIN_SECRET_BYTES = 16;
const KEY_BYTES = 32;
const HKDF_INFO = Buffer.from("com.t3tools.t3code:safeStorage:v1", "utf8");
const DEFAULT_HELPER_PATH = path.join(__dirname, "portal-secret.py");
const DEFAULT_FAILURE_COOLDOWN_MS = 5000;
const PORTAL_BACKEND_NAME = "org.freedesktop.portal.Secret";

function defaultIsFlatpak() {
  return fs.existsSync("/.flatpak-info");
}

function defaultFetchSecret(helperPath) {
  return childProcess.execFileSync("python3", [helperPath], {
    timeout: 10000,
    stdio: ["ignore", "pipe", "pipe"],
  });
}

function derivePortalKey(rawSecret) {
  if (!Buffer.isBuffer(rawSecret) || rawSecret.length < MIN_SECRET_BYTES) {
    throw new Error("Portal secret is missing or too short");
  }
  const derived = crypto.hkdfSync(
    "sha256",
    rawSecret,
    Buffer.alloc(0),
    HKDF_INFO,
    KEY_BYTES
  );
  return Buffer.from(derived);
}

function hasPortalHeader(buffer) {
  return buffer.length >= MAGIC.length && buffer.subarray(0, MAGIC.length).equals(MAGIC);
}

function wrapSafeStorage(nativeSafeStorage, options = {}) {
  const isFlatpak = options.isFlatpak || defaultIsFlatpak;
  const helperPath = options.helperPath || DEFAULT_HELPER_PATH;
  const fetchSecret = options.fetchSecret || (() => defaultFetchSecret(helperPath));
  const now = options.now || (() => Date.now());
  const failureCooldownMs =
    typeof options.failureCooldownMs === "number"
      ? options.failureCooldownMs
      : DEFAULT_FAILURE_COOLDOWN_MS;

  let cachedKey = null;
  let retryAfterMs = 0;

  function isNativeAvailable() {
    try {
      return Boolean(nativeSafeStorage.isEncryptionAvailable());
    } catch {
      return false;
    }
  }

  function getPortalKey() {
    if (cachedKey !== null) {
      return cachedKey;
    }
    if (!isFlatpak()) {
      return null;
    }
    if (now() < retryAfterMs) {
      return null;
    }
    let rawSecret = null;
    try {
      rawSecret = fetchSecret();
      cachedKey = derivePortalKey(rawSecret);
      retryAfterMs = 0;
      return cachedKey;
    } catch {
      retryAfterMs = now() + failureCooldownMs;
      return null;
    } finally {
      if (Buffer.isBuffer(rawSecret)) {
        rawSecret.fill(0);
      }
    }
  }

  return {
    isEncryptionAvailable() {
      if (isNativeAvailable()) {
        return true;
      }
      return getPortalKey() !== null;
    },

    encryptString(plainText) {
      if (typeof plainText !== "string") {
        throw new TypeError("plainText must be a string");
      }
      if (isNativeAvailable()) {
        return nativeSafeStorage.encryptString(plainText);
      }
      const key = getPortalKey();
      if (key === null) {
        throw new Error("Flatpak Secret Portal encryption is unavailable");
      }
      const iv = crypto.randomBytes(IV_BYTES);
      const cipher = crypto.createCipheriv("aes-256-gcm", key, iv);
      cipher.setAAD(MAGIC);
      const ciphertext = Buffer.concat([
        cipher.update(plainText, "utf8"),
        cipher.final(),
      ]);
      const tag = cipher.getAuthTag();
      return Buffer.concat([MAGIC, iv, tag, ciphertext]);
    },

    decryptString(encrypted) {
      const buffer = Buffer.isBuffer(encrypted) ? encrypted : Buffer.from(encrypted);
      if (hasPortalHeader(buffer)) {
        const key = getPortalKey();
        if (key === null) {
          throw new Error("Flatpak Secret Portal decryption is unavailable");
        }
        if (buffer.length < MAGIC.length + IV_BYTES + TAG_BYTES) {
          throw new Error("Truncated portal-encrypted payload");
        }
        const ivStart = MAGIC.length;
        const tagStart = ivStart + IV_BYTES;
        const dataStart = tagStart + TAG_BYTES;
        const iv = buffer.subarray(ivStart, tagStart);
        const tag = buffer.subarray(tagStart, dataStart);
        const ciphertext = buffer.subarray(dataStart);
        const decipher = crypto.createDecipheriv("aes-256-gcm", key, iv);
        decipher.setAAD(MAGIC);
        decipher.setAuthTag(tag);
        const plain = Buffer.concat([decipher.update(ciphertext), decipher.final()]);
        return plain.toString("utf8");
      }
      return nativeSafeStorage.decryptString(buffer);
    },

    getSelectedStorageBackend() {
      if (isNativeAvailable()) {
        return nativeSafeStorage.getSelectedStorageBackend();
      }
      if (getPortalKey() !== null) {
        return PORTAL_BACKEND_NAME;
      }
      return nativeSafeStorage.getSelectedStorageBackend();
    },
  };
}

module.exports = {
  MAGIC,
  PORTAL_BACKEND_NAME,
  wrapSafeStorage,
};
