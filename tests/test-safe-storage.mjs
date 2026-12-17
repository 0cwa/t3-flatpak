import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";

const require = createRequire(import.meta.url);
const {
  MAGIC,
  PORTAL_BACKEND_NAME,
  wrapSafeStorage,
} = require("../secret/safe-storage.cjs");

function makeFakeNative({ available = false, backend = "kwallet6" } = {}) {
  return {
    isEncryptionAvailable: () => available,
    encryptString: (text) => Buffer.concat([Buffer.from("v11"), Buffer.from(text, "utf8")]),
    decryptString: (buf) => {
      if (!buf.subarray(0, 3).equals(Buffer.from("v11"))) {
        throw new Error("not native ciphertext");
      }
      return buf.subarray(3).toString("utf8");
    },
    getSelectedStorageBackend: () => backend,
  };
}

test("portal fallback encrypts and decrypts when native safeStorage is unavailable in Flatpak", () => {
  const rawSecret = Buffer.alloc(64, 0xab);
  let fetchCalls = 0;
  const storage = wrapSafeStorage(makeFakeNative({ available: false }), {
    isFlatpak: () => true,
    fetchSecret: () => {
      fetchCalls += 1;
      return Buffer.from(rawSecret);
    },
  });

  assert.equal(storage.isEncryptionAvailable(), true);
  assert.equal(storage.getSelectedStorageBackend(), PORTAL_BACKEND_NAME);
  assert.equal(fetchCalls, 1);

  const plaintext = JSON.stringify({ version: 1, connections: [{ id: "ssh:prod" }] });
  const enc1 = storage.encryptString(plaintext);
  const enc2 = storage.encryptString(plaintext);

  assert.equal(fetchCalls, 1, "portal secret should be cached after first fetch");
  assert.ok(enc1.subarray(0, MAGIC.length).equals(MAGIC));
  assert.notEqual(enc1.toString("hex"), enc2.toString("hex"), "each encryption must use a fresh IV");
  assert.equal(storage.decryptString(enc1), plaintext);
  assert.equal(storage.decryptString(enc2), plaintext);
});

test("raw secret buffer returned by fetchSecret is zeroed after key derivation", () => {
  const returnedBuffer = Buffer.from("0123456789abcdef0123456789abcdef");
  const storage = wrapSafeStorage(makeFakeNative({ available: false }), {
    isFlatpak: () => true,
    fetchSecret: () => returnedBuffer,
  });

  assert.equal(storage.isEncryptionAvailable(), true);
  assert.ok(returnedBuffer.every((byte) => byte === 0));
});

test("tampered or truncated portal ciphertext fails decryption", () => {
  const storage = wrapSafeStorage(makeFakeNative({ available: false }), {
    isFlatpak: () => true,
    fetchSecret: () => Buffer.alloc(32, 0x42),
  });

  const enc = storage.encryptString("secret-token");
  const tampered = Buffer.from(enc);
  tampered[tampered.length - 1] ^= 0x01;
  assert.throws(() => storage.decryptString(tampered));

  const truncated = enc.subarray(0, MAGIC.length + 10);
  assert.throws(() => storage.decryptString(truncated), /Truncated/);
});

test("native safeStorage is preferred when available, while portal payloads remain readable", () => {
  const secret = Buffer.alloc(32, 0x55);
  const portalOnly = wrapSafeStorage(makeFakeNative({ available: false }), {
    isFlatpak: () => true,
    fetchSecret: () => Buffer.from(secret),
  });
  const portalCiphertext = portalOnly.encryptString("migrated-catalog");

  let fetchCalls = 0;
  const nativeAndPortal = wrapSafeStorage(
    makeFakeNative({ available: true, backend: "gnome_libsecret" }),
    {
      isFlatpak: () => true,
      fetchSecret: () => {
        fetchCalls += 1;
        return Buffer.from(secret);
      },
    }
  );

  assert.equal(nativeAndPortal.isEncryptionAvailable(), true);
  assert.equal(nativeAndPortal.getSelectedStorageBackend(), "gnome_libsecret");
  const nativeCiphertext = nativeAndPortal.encryptString("native-catalog");
  assert.equal(fetchCalls, 0, "portal should not be called while native encryption suffices");
  assert.equal(nativeAndPortal.decryptString(nativeCiphertext), "native-catalog");
  assert.equal(nativeAndPortal.decryptString(portalCiphertext), "migrated-catalog");
  assert.equal(fetchCalls, 1);
});

test("non-Flatpak environments do not invoke the Secret Portal", () => {
  let fetchCalls = 0;
  const storage = wrapSafeStorage(makeFakeNative({ available: false, backend: "basic_text" }), {
    isFlatpak: () => false,
    fetchSecret: () => {
      fetchCalls += 1;
      return Buffer.alloc(32, 0x11);
    },
  });

  assert.equal(storage.isEncryptionAvailable(), false);
  assert.equal(storage.getSelectedStorageBackend(), "basic_text");
  assert.equal(fetchCalls, 0);
  assert.throws(() => storage.encryptString("hello"), /unavailable/);
});

test("portal failure respects cooldown and recovers once portal becomes available", () => {
  let currentMs = 1000;
  let shouldFail = true;
  let fetchCalls = 0;

  const storage = wrapSafeStorage(makeFakeNative({ available: false }), {
    isFlatpak: () => true,
    now: () => currentMs,
    failureCooldownMs: 5000,
    fetchSecret: () => {
      fetchCalls += 1;
      if (shouldFail) {
        throw new Error("wallet locked");
      }
      return Buffer.alloc(32, 0x77);
    },
  });

  assert.equal(storage.isEncryptionAvailable(), false);
  assert.equal(fetchCalls, 1);

  currentMs += 1000;
  assert.equal(storage.isEncryptionAvailable(), false);
  assert.equal(fetchCalls, 1, "should not spam portal during cooldown");

  shouldFail = false;
  currentMs += 5000;
  assert.equal(storage.isEncryptionAvailable(), true);
  assert.equal(fetchCalls, 2);
});
