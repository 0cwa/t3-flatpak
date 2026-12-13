import { createHash } from "node:crypto";
import { existsSync, realpathSync } from "node:fs";
import { registerHooks } from "node:module";
import { pathToFileURL } from "node:url";

// expo-device-hub 0.26.1 mounts this router for local Android devices.
const middlewareHash = "fb5b14fb26f501b2dedd36a7c8d954e159b7188f4f4dd0bab22bf60f4d54dfdd";
const serverIndexHash = "db714c503eca5f622d4f9f2c39e71c098f115b640fbe798b3f6b71c4d2b623e7";
const emuAvdNameBlock = `  if (isEmulator) {
    const named = await runAdbEmuAvdName(adb, serial);
    if (named.error) {
      return result({
        serial,
        isEmulator,
        avdName,
        properties
      }, named.error);
    }
    avdName = parseEmuAvdName(named.value);
  }`;
const emuAvdNameFallback = `  if (isEmulator) {
    const named = await runAdbEmuAvdName(adb, serial);
    avdName = named.error ? null : parseEmuAvdName(named.value);
    if (!avdName) {
      const propAvdName = (properties["ro.boot.qemu.avd_name"] || properties["ro.kernel.qemu.avd_name"] || "").trim();
      if (propAvdName) {
        avdName = propAvdName;
      } else if (named.error) {
        return result({
          serial,
          isEmulator,
          avdName,
          properties
        }, named.error);
      }
    }
  }`;
const emuKillFn = `async function runAdbEmuKill(adbPath2, serial) {
  try {
    await execFileAsync2(adbPath2, buildEmuKillArgs(serial));
    return result(true);
  } catch (error) {
    return result(false, reportError(\`[android-utils] Failed to run \\\`adb -s \${serial} emu kill\\\`:\`, error));
  }
}`;
const emuKillFallback = `async function runAdbEmuKill(adbPath2, serial) {
  try {
    const { stdout } = await execFileAsync2(adbPath2, buildEmuKillArgs(serial));
    if (/^OK(?:[:\\s]|$)/m.test(stdout ?? "")) {
      return result(true);
    }
  } catch {
    // Fall through to ADB power-off when console auth or port access fails.
  }
  try {
    await execFileAsync2(adbPath2, ["-s", serial, "shell", "reboot", "-p"]);
    return result(true);
  } catch (error) {
    return result(false, reportError(\`[android-utils] Failed to run \\\`adb -s \${serial} emu kill\\\` or \\\`adb -s \${serial} shell reboot -p\\\`:\`, error));
  }
}`;
const screenshotGate = `        // Capture has side effects, so the method gate runs before ensure() resolves or starts a device.
        if (url.pathname === "/api/screenshot" && req.method !== "POST") {
            return new Response("method not allowed", {
                status: 405
            });
        }`;
const screenshotRoute = `        // Take a still image without starting or waiting for the video stream.
        if (url.pathname === "/api/screenshot") {
            if (req.method !== "POST") return new Response("method not allowed", { status: 405 });

            let serial;
            try {
                serial = await resolveSerial(url.searchParams.get("device"));
                if (stopped || stoppingSerials.has(serial)) throw new Error("Device session is stopping");
            } catch (err) {
                return Response.json({ ok: false, error: errMsg(err) }, { status: 503 });
            }

            const operation = beginOperation(serial, req.signal);
            try {
                return await screenshotResponse(async () => {
                    const png = await screencapPng(serial, (command, args, options) =>
                        execBuffer(command, args, { ...options, signal: operation.signal }));
                    throwIfAborted(operation.signal, "Screenshot was cancelled");
                    return { png };
                }, url);
            } catch (err) {
                return Response.json({ ok: false, error: errMsg(err) }, { status: 400 });
            } finally {
                operation.finish();
            }
        }`;

function patchMiddleware(result) {
  const source = Buffer.from(result.source);
  const hash = createHash("sha256").update(source).digest("hex");
  if (hash !== middlewareHash) {
    console.warn(`T3 Flatpak: Android screenshot compatibility patch skipped for an unreviewed device hub (${hash.slice(0, 12)}).`);
    return result;
  }
  const text = source.toString();
  if (!text.includes(screenshotGate)) {
    console.warn("T3 Flatpak: Android screenshot compatibility patch skipped; expected gate missing.");
    return result;
  }
  return {
    ...result,
    source: 'import { execBuffer } from "./exec.js";\n'
      + text.replace(screenshotGate, screenshotRoute),
  };
}

function patchServerIndex(result) {
  const source = Buffer.from(result.source);
  const hash = createHash("sha256").update(source).digest("hex");
  if (hash !== serverIndexHash) {
    console.warn(`T3 Flatpak: Android emulator ADB fallback patch skipped for an unreviewed device hub (${hash.slice(0, 12)}).`);
    return result;
  }
  const text = source.toString();
  if (!text.includes(emuAvdNameBlock) || !text.includes(emuKillFn)) {
    console.warn("T3 Flatpak: Android emulator ADB fallback patch skipped; expected target missing.");
    return result;
  }
  return {
    ...result,
    source: text
      .replace(emuAvdNameBlock, emuAvdNameFallback)
      .replace(emuKillFn, emuKillFallback),
  };
}

export function patchDeviceHub(hubEntry) {
  const middlewarePath = new URL("../../vendor/serve-emu/dist/middleware.js", hubEntry);
  const serverIndexPath = new URL("./index.mjs", hubEntry);
  const middleware = existsSync(middlewarePath) ? pathToFileURL(realpathSync(middlewarePath)).href : null;
  const serverIndex = existsSync(serverIndexPath) ? pathToFileURL(realpathSync(serverIndexPath)).href : null;
  if (!middleware) {
    console.warn(`T3 Flatpak: Android screenshot compatibility patch skipped; expected target missing (${middlewarePath.pathname}).`);
  }
  if (!serverIndex) {
    console.warn(`T3 Flatpak: Android emulator ADB fallback patch skipped; expected target missing (${serverIndexPath.pathname}).`);
  }
  if (!middleware && !serverIndex) return;
  registerHooks({
    load(url, context, nextLoad) {
      const result = nextLoad(url, context);
      if (result.format !== "module") return result;
      if (url === middleware) return patchMiddleware(result);
      if (url === serverIndex) return patchServerIndex(result);
      return result;
    },
  });
}

if (process.argv[1]?.endsWith("/expo-device-hub/dist/server/cli.mjs")) {
  patchDeviceHub(pathToFileURL(process.argv[1]));
}
