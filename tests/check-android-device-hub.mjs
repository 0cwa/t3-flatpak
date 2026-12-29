// Run against the installed expo-device-hub, with a fake adb client.
import assert from "node:assert/strict";
import { chmod, mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const hub = pathToFileURL(process.argv[2]);
const routerModule = new URL("../../vendor/serve-emu/dist/middleware.js", hub);
const serverIndexModule = new URL("./index.mjs", hub);
let patchDeviceHub = null;
if (process.env.T3_TEST_APPLY_ANDROID_HUB_PATCH === "1") {
  ({ patchDeviceHub } = await import("../android/device-hub.mjs"));
  patchDeviceHub(hub);
}
process.env.EXPO_DEVICE_HUB_BASE_PATH = "";
process.env.EXPO_DEVICE_HUB_PLATFORM = "android";
delete process.env.EXPO_DEVICE_HUB_SESSION_TOKEN;
const { createRouter } = await import(routerModule);
const { default: hubHandler, shutdownAndroid } = await import(serverIndexModule);

const scratch = await mkdtemp(join(process.env.T3_TEST_SCRATCH || tmpdir(), "android-hub."));
const adb = join(scratch, "adb");
const png = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jfxcAAAAASUVORK5CYII=",
  "base64",
);
await writeFile(adb, `#!${process.execPath}
const expected = ["-s", "emulator-5556", "exec-out", "screencap", "-p"];
if (JSON.stringify(process.argv.slice(2)) !== JSON.stringify(expected)) process.exit(1);
process.stdout.write(Buffer.from("${png.toString("base64")}", "base64"));
`);
await chmod(adb, 0o755);
process.env.PATH = scratch;
delete process.env.EXPO_DEVICE_HUB_SCREENSHOT_DIRECTORY;

let starts = 0;
const token = "android-test-session";
const router = createRouter({ sessionToken: token }, {
  listDevices: async () => [{ serial: "emulator-5556" }, { serial: "emulator-5560" }],
  createApp: async () => {
    starts += 1;
    throw new Error("emulator video stream unavailable");
  },
});
const request = (method, device, headers = { Authorization: `Bearer ${token}` }, query = "") =>
  router.handleRequest(new Request(`http://localhost/api/screenshot?device=${device}${query}`, {
    method, headers,
  }));

try {
  assert.equal((await request("POST", "emulator-5556", {})).status, 401);
  assert.equal((await request("POST", "emulator-5556", {
    Authorization: `Bearer ${token}`, Origin: "https://example.invalid",
  })).status, 403);
  assert.equal((await request("GET", "emulator-5556")).status, 405);
  assert.equal((await request("POST", "emulator-5598")).status, 503);

  const response = await request("POST", "emulator-5556");
  assert.equal(response.status, 200, "An unavailable stream must not prevent a screenshot");
  assert.equal(response.headers.get("content-type"), "image/png");
  assert.ok(response.headers.get("x-expo-screenshot-metadata"), "0.26.1 screenshot response must include metadata header");
  assert.deepEqual(Buffer.from(await response.arrayBuffer()), png);
  assert.equal(starts, 0, "Taking a screenshot must not start streaming");

  const base64Response = await request("POST", "emulator-5556", undefined, "&format=base64");
  assert.equal(base64Response.status, 200);
  const base64Payload = await base64Response.json();
  assert.equal(base64Payload.ok, true);
  assert.equal(base64Payload.mimeType, "image/png");
  assert.equal(base64Payload.data, png.toString("base64"));

  const invalidOptions = await request("POST", "emulator-5556", undefined, "&format=bmp");
  assert.equal(invalidOptions.status, 400);
  assert.equal(starts, 0, "Invalid screenshot options must not start streaming");

  const rejected = await request("POST", "emulator-5560");
  assert.equal(rejected.status, 400, "Capture errors must remain errors");
  await router.stopAll();
  assert.equal((await request("POST", "emulator-5556")).status, 503);
  console.log("Android screenshot passed independently of video startup, with scope and failure guards.");

  // Verify ADB fallbacks for emulator naming and shutdown when console auth fails.
  const fakeSdk = join(scratch, "sdk");
  const platformTools = join(fakeSdk, "platform-tools");
  const cmdlineBin = join(fakeSdk, "cmdline-tools", "latest", "bin");
  const avdDir = join(scratch, "avds");
  await mkdir(platformTools, { recursive: true });
  await mkdir(cmdlineBin, { recursive: true });
  for (const name of ["Pixel_Fallback", "Pixel_KernelProp", "Pixel_Console", "Pixel_Unstoppable"]) {
    await mkdir(join(avdDir, `${name}.avd`), { recursive: true });
    await writeFile(join(avdDir, `${name}.avd`, "config.ini"), "hw.lcd.width=1080\nhw.lcd.height=2400\n");
  }
  const stateFile = join(scratch, "emu-state.json");
  const callsFile = join(scratch, "adb-calls.ndjson");
  await writeFile(stateFile, JSON.stringify({
    running: ["emulator-5554", "emulator-5556", "emulator-5558", "emulator-5560"],
  }));
  await writeFile(callsFile, "");

  const fakeAvdmanager = join(cmdlineBin, "avdmanager");
  await writeFile(fakeAvdmanager, `#!${process.execPath}
const avds = ["Pixel_Fallback", "Pixel_KernelProp", "Pixel_Console", "Pixel_Unstoppable"];
for (const name of avds) {
  process.stdout.write(\`    Name: \${name}\\n    Path: ${avdDir}/\${name}.avd\\n  Target: Google APIs (API level 35)\\n---------\\n\`);
}
`);
  await chmod(fakeAvdmanager, 0o755);

  const fakeAdb = join(platformTools, "adb");
  await writeFile(fakeAdb, `#!${process.execPath}
import { appendFileSync, readFileSync, writeFileSync } from "node:fs";
const args = process.argv.slice(2);
appendFileSync(${JSON.stringify(callsFile)}, JSON.stringify(args) + "\\n");
const state = JSON.parse(readFileSync(${JSON.stringify(stateFile)}, "utf8"));
const stop = (serial) => {
  state.running = state.running.filter((s) => s !== serial);
  writeFileSync(${JSON.stringify(stateFile)}, JSON.stringify(state));
};

if (args[0] === "devices") {
  process.stdout.write("List of devices attached\\n");
  for (const serial of state.running) {
    process.stdout.write(\`\${serial} device product:sdk_gphone64_x86_64 model:sdk_gphone64_x86_64 device:emu64xa\\n\`);
  }
  process.exit(0);
}
if (args[0] === "-s") {
  const serial = args[1];
  const cmd = args.slice(2).join(" ");
  if (cmd === "shell getprop") {
    const props = {
      "emulator-5554": "[ro.boot.qemu]: [1]\\n[ro.boot.qemu.avd_name]: [Pixel_Fallback]\\n[ro.build.version.release]: [15]\\n",
      "emulator-5556": "[ro.kernel.qemu]: [1]\\n[ro.kernel.qemu.avd_name]: [Pixel_KernelProp]\\n[ro.build.version.release]: [15]\\n",
      "emulator-5558": "[ro.boot.qemu]: [1]\\n[ro.boot.qemu.avd_name]: [Pixel_Console]\\n[ro.build.version.release]: [15]\\n",
      "emulator-5560": "[ro.boot.qemu]: [1]\\n[ro.boot.qemu.avd_name]: [Pixel_Unstoppable]\\n[ro.build.version.release]: [15]\\n",
    };
    process.stdout.write(props[serial] ?? "");
    process.exit(0);
  }
  if (cmd === "emu avd name") {
    if (serial === "emulator-5554") process.exit(0); // silent auth mismatch
    if (serial === "emulator-5556") process.exit(1); // explicit console error
    if (serial === "emulator-5558") {
      process.stdout.write("Pixel_Console\\r\\nOK\\r\\n");
      process.exit(0);
    }
    if (serial === "emulator-5560") process.exit(0);
  }
  if (cmd === "emu kill") {
    if (serial === "emulator-5554") process.exit(0); // silent auth mismatch
    if (serial === "emulator-5556") process.exit(1); // explicit console error
    if (serial === "emulator-5558") {
      stop(serial);
      process.stdout.write("OK: killing emulator, bye bye\\r\\nOK\\r\\n");
      process.exit(0);
    }
    if (serial === "emulator-5560") process.exit(0);
  }
  if (cmd === "shell reboot -p") {
    if (serial === "emulator-5560") {
      process.stderr.write("error: device offline\\n");
      process.exit(1);
    }
    stop(serial);
    process.stdout.write("Done\\n");
    process.exit(0);
  }
}
process.exit(1);
`);
  await chmod(fakeAdb, 0o755);

  process.env.ANDROID_HOME = fakeSdk;
  process.env.ANDROID_SDK_ROOT = fakeSdk;

  const listResponse = await hubHandler(new Request("http://localhost/api/devices"));
  assert.equal(listResponse.status, 200);
  const listed = await listResponse.json();
  assert.deepEqual(listed.errors, [], "Naming fallback must not leave console errors");
  const byName = new Map(listed.emulators.map((device) => [device.name, device]));
  assert.equal(byName.get("Pixel_Fallback")?.booted, true, "Silent empty emu avd name must fall back to ro.boot.qemu.avd_name");
  assert.equal(byName.get("Pixel_Fallback")?.id, "emulator-5554");
  assert.equal(byName.get("Pixel_KernelProp")?.booted, true, "Failing emu avd name must fall back to ro.kernel.qemu.avd_name");
  assert.equal(byName.get("Pixel_KernelProp")?.id, "emulator-5556");
  assert.equal(byName.get("Pixel_Console")?.booted, true);
  assert.equal(byName.get("Pixel_Console")?.id, "emulator-5558");

  const shutdown = async (id, name) => {
    const res = await hubHandler(new Request("http://localhost/api/devices/shutdown", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ platform: "android", id, name }),
    }));
    assert.equal(res.status, 200);
    return res.json();
  };

  assert.equal((await shutdown("emulator-5554", "Pixel_Fallback")).ok, true, "Silent emu kill failure must fall back to adb shell reboot -p");
  assert.equal((await shutdown("emulator-5556", "Pixel_KernelProp")).ok, true, "Errored emu kill must fall back to adb shell reboot -p");
  assert.equal((await shutdown("emulator-5558", "Pixel_Console")).ok, true, "Normal emu kill must keep working");
  const failedShutdown = await shutdown("emulator-5560", "Pixel_Unstoppable");
  assert.equal(failedShutdown.ok, false, "Shutdown must report failure when both emu kill and reboot -p fail");
  assert.ok(failedShutdown.errors.length > 0);

  const calls = (await readFile(callsFile, "utf8")).trim().split("\n").map((line) => JSON.parse(line));
  assert.ok(
    calls.some((args) => args.join(" ") === "-s emulator-5554 shell reboot -p"),
    "Expected reboot -p fallback for emulator-5554",
  );
  assert.ok(
    calls.some((args) => args.join(" ") === "-s emulator-5556 shell reboot -p"),
    "Expected reboot -p fallback for emulator-5556",
  );
  assert.ok(
    !calls.some((args) => args.join(" ") === "-s emulator-5558 shell reboot -p"),
    "Normal OK emu kill must not invoke reboot -p",
  );
  console.log("Android emulator ADB naming and shutdown fallbacks passed.");

  if (patchDeviceHub) {
    const captureWarnings = (fn) => {
      const warnings = [];
      const originalWarn = console.warn;
      console.warn = (...args) => warnings.push(args.join(" "));
      try {
        fn();
      } finally {
        console.warn = originalWarn;
      }
      return warnings;
    };

    const missingHubEntry = pathToFileURL(join(scratch, "missing-hub", "dist", "server", "cli.mjs"));
    const bothMissing = captureWarnings(() => patchDeviceHub(missingHubEntry));
    assert.equal(bothMissing.length, 2, "Missing both hub targets must warn once per target");
    assert.ok(bothMissing.some((line) => line.includes("middleware.js")), "Expected missing middleware warning");
    assert.ok(bothMissing.some((line) => line.includes("index.mjs")), "Expected missing server index warning");

    const onlyIndexDir = join(scratch, "only-index-hub", "dist", "server");
    await mkdir(onlyIndexDir, { recursive: true });
    await writeFile(join(onlyIndexDir, "index.mjs"), "");
    const missingMiddleware = captureWarnings(() => patchDeviceHub(pathToFileURL(join(onlyIndexDir, "cli.mjs"))));
    assert.equal(missingMiddleware.length, 1, "Missing only middleware must warn once");
    assert.ok(missingMiddleware[0].includes("middleware.js"));

    const onlyMiddlewareRoot = join(scratch, "only-middleware-hub");
    await mkdir(join(onlyMiddlewareRoot, "vendor", "serve-emu", "dist"), { recursive: true });
    await writeFile(join(onlyMiddlewareRoot, "vendor", "serve-emu", "dist", "middleware.js"), "");
    const missingIndex = captureWarnings(() => patchDeviceHub(pathToFileURL(join(onlyMiddlewareRoot, "dist", "server", "cli.mjs"))));
    assert.equal(missingIndex.length, 1, "Missing only server index must warn once");
    assert.ok(missingIndex[0].includes("index.mjs"));
    console.log("Android device hub missing-target warning checks passed.");
  }
} finally {
  await router.stopAll();
  await shutdownAndroid();
  await rm(scratch, { recursive: true, force: true });
}
