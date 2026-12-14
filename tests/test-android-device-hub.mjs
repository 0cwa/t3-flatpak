import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import { patchDeviceHub } from "../android/device-hub.mjs";

const REPO_ROOT = path.resolve(fileURLToPath(new URL("..", import.meta.url)));

async function captureWarnings(fn) {
  const warnings = [];
  const originalWarn = console.warn;
  console.warn = (...args) => warnings.push(args.join(" "));
  try {
    await fn(warnings);
  } finally {
    console.warn = originalWarn;
  }
  return warnings;
}

test("patchDeviceHub warns when both expected target files are missing", async () => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "t3-device-hub-missing-"));
  try {
    const hubEntry = pathToFileURL(path.join(root, "dist/server/cli.mjs"));
    const warnings = await captureWarnings(async () => {
      patchDeviceHub(hubEntry);
    });
    assert.equal(warnings.length, 2);
    assert.match(warnings[0], /Android screenshot compatibility patch skipped; expected target missing/);
    assert.match(warnings[1], /Android emulator ADB fallback patch skipped; expected target missing/);
  } finally {
    await fs.rm(root, { recursive: true, force: true });
  }
});

test("patchDeviceHub fails open and warns on SHA-256 mismatch for middleware.js and index.mjs", async () => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "t3-device-hub-hash-"));
  try {
    const middlewarePath = path.join(root, "vendor/serve-emu/dist/middleware.js");
    const serverIndexPath = path.join(root, "dist/server/index.mjs");
    const hubEntryPath = path.join(root, "dist/server/cli.mjs");
    await fs.mkdir(path.dirname(middlewarePath), { recursive: true });
    await fs.mkdir(path.dirname(serverIndexPath), { recursive: true });
    await fs.writeFile(path.join(root, "package.json"), JSON.stringify({ type: "module" }));
    const middlewareSource = 'export const marker = "unreviewed-middleware";\n';
    const serverIndexSource = 'export const marker = "unreviewed-server-index";\n';
    await fs.writeFile(middlewarePath, middlewareSource);
    await fs.writeFile(serverIndexPath, serverIndexSource);
    await fs.writeFile(hubEntryPath, "");

    const middlewareDigest = createHash("sha256").update(middlewareSource).digest("hex").slice(0, 12);
    const serverIndexDigest = createHash("sha256").update(serverIndexSource).digest("hex").slice(0, 12);

    const warnings = await captureWarnings(async () => {
      patchDeviceHub(pathToFileURL(hubEntryPath));
      const middlewareMod = await import(pathToFileURL(middlewarePath).href);
      const serverIndexMod = await import(pathToFileURL(serverIndexPath).href);
      assert.equal(middlewareMod.marker, "unreviewed-middleware");
      assert.equal(serverIndexMod.marker, "unreviewed-server-index");
    });

    assert.equal(warnings.length, 2);
    assert(
      warnings.some((line) =>
        line.includes(`Android screenshot compatibility patch skipped for an unreviewed device hub (${middlewareDigest})`),
      ),
      `Unexpected warnings: ${JSON.stringify(warnings)}`,
    );
    assert(
      warnings.some((line) =>
        line.includes(`Android emulator ADB fallback patch skipped for an unreviewed device hub (${serverIndexDigest})`),
      ),
      `Unexpected warnings: ${JSON.stringify(warnings)}`,
    );
  } finally {
    await fs.rm(root, { recursive: true, force: true });
  }
});

test("patchDeviceHub passes through non-module result.format without attempting to patch", async () => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "t3-device-hub-cjs-"));
  try {
    const middlewarePath = path.join(root, "vendor/serve-emu/dist/middleware.js");
    const hubEntryPath = path.join(root, "dist/server/cli.mjs");
    await fs.mkdir(path.dirname(middlewarePath), { recursive: true });
    await fs.mkdir(path.dirname(hubEntryPath), { recursive: true });
    await fs.writeFile(path.join(root, "package.json"), JSON.stringify({ type: "commonjs" }));
    await fs.writeFile(middlewarePath, 'module.exports = { marker: "cjs-middleware" };\n');
    await fs.writeFile(hubEntryPath, "");

    const warnings = await captureWarnings(async (recorded) => {
      patchDeviceHub(pathToFileURL(hubEntryPath));
      // Clear the expected missing-index warning from registration so we only assert on load().
      recorded.length = 0;
      const mod = await import(pathToFileURL(middlewarePath).href);
      assert.equal(mod.default.marker, "cjs-middleware");
    });

    assert.deepEqual(warnings, []);
  } finally {
    await fs.rm(root, { recursive: true, force: true });
  }
});

test("android/device-hub.mjs reviewed version matches REVIEWED_EXPO_DEVICE_HUB_VERSION", async () => {
  const [deviceHubSource, patchScriptSource] = await Promise.all([
    fs.readFile(path.join(REPO_ROOT, "android/device-hub.mjs"), "utf8"),
    fs.readFile(path.join(REPO_ROOT, "scripts/patch-preview-browser.py"), "utf8"),
  ]);
  const hubMatch = deviceHubSource.match(/^\/\/ expo-device-hub ([0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?)\b/m);
  const pyMatch = patchScriptSource.match(/^REVIEWED_EXPO_DEVICE_HUB_VERSION = "([^"]+)"/m);
  assert(hubMatch, "Missing reviewed expo-device-hub version comment in android/device-hub.mjs");
  assert(pyMatch, "Missing REVIEWED_EXPO_DEVICE_HUB_VERSION in scripts/patch-preview-browser.py");
  assert.equal(hubMatch[1], pyMatch[1]);
});
