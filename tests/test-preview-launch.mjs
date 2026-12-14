import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { EventEmitter } from "node:events";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { isolatedPlaywright, saveDownload, stageUploads } from "../preview/adapter.mjs";
import { parent as launchParent } from "../preview/launch.mjs";
import { exposedPath } from "../preview/paths.mjs";

const SUPERVISOR_URL = new URL("../preview/supervisor.mjs", import.meta.url);
const SCRATCH_BASE = path.join(os.homedir(), "agent-scratch/t3-flatpak/preview-unit-tests");

async function makeScratchRoot(prefix) {
  await fs.mkdir(SCRATCH_BASE, { recursive: true });
  return fs.mkdtemp(path.join(SCRATCH_BASE, prefix));
}

async function withEnv(overrides, fn) {
  const previous = new Map();
  for (const [key, value] of Object.entries(overrides)) {
    previous.set(key, process.env[key]);
    if (value === undefined) delete process.env[key];
    else process.env[key] = value;
  }
  try {
    return await fn();
  } finally {
    for (const [key, value] of previous.entries()) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
  }
}

async function createLaunchFixtures(root) {
  const browserDir = path.join(root, "browser");
  const executable = path.join(browserDir, "chrome-headless-shell");
  const profileDir = path.join(root, "profile");
  const transferDir = path.join(root, "t3-preview-transfer-fixture");
  await fs.mkdir(browserDir, { recursive: true });
  await fs.writeFile(executable, "");
  await fs.mkdir(transferDir, { recursive: true });
  return { browserDir, executable, profileDir, transferDir };
}

function createFakeSpawn(onSpawn) {
  return (command, args, options) => {
    const child = new EventEmitter();
    child.stdio = [null, null, null, null, null, { destroy() {} }];
    child.kill = () => {};
    onSpawn?.({ command, args, options, child });
    return child;
  };
}

// --- preview/adapter.mjs ---

test("adapter places transfer directory under XDG_CACHE_HOME/t3-preview-transfer when set", async () => {
  const root = await makeScratchRoot("t3-adapter-xdg-");
  const cacheHome = path.join(root, "xdg-cache");
  const tmpDir = path.join(root, "tmp");
  await fs.mkdir(tmpDir, { recursive: true });
  let capturedOptions;
  const browser = new EventEmitter();
  const chromium = {
    launch: async (options) => {
      capturedOptions = options;
      return browser;
    },
  };
  try {
    await withEnv({ XDG_CACHE_HOME: cacheHome, TMPDIR: tmpDir }, async () => {
      const wrapped = isolatedPlaywright({ chromium });
      await wrapped.chromium.launch({ args: ["--disable-gpu"], headless: true });
      const expectedParent = path.join(await fs.realpath(cacheHome), "t3-preview-transfer");
      assert.equal(path.dirname(capturedOptions.downloadsPath), expectedParent);
      assert(path.basename(capturedOptions.downloadsPath).startsWith("t3-preview-transfer-"));
      assert.equal((await fs.stat(expectedParent)).mode & 0o777, 0o700);
      assert.equal(capturedOptions.headless, true);
      assert.deepEqual(capturedOptions.args, [
        "--disable-gpu",
        `--t3-transfer-dir=${capturedOptions.downloadsPath}`,
      ]);
      await fs.stat(capturedOptions.downloadsPath);
      browser.emit("disconnected");
      // Allow the async cleanup microtask/fs.rm to settle.
      for (let i = 0; i < 50; i++) {
        try {
          await fs.stat(capturedOptions.downloadsPath);
          await new Promise((resolve) => setTimeout(resolve, 10));
        } catch (error) {
          if (error.code === "ENOENT") break;
          throw error;
        }
      }
      await assert.rejects(fs.stat(capturedOptions.downloadsPath), { code: "ENOENT" });
    });
  } finally {
    await fs.rm(root, { recursive: true, force: true });
  }
});

test("adapter falls back to os.tmpdir() when XDG_CACHE_HOME is unset", async () => {
  const root = await makeScratchRoot("t3-adapter-tmp-");
  let capturedOptions;
  const context = new EventEmitter();
  const chromium = {
    launchPersistentContext: async (_dir, options) => {
      capturedOptions = options;
      return context;
    },
  };
  try {
    await withEnv({ XDG_CACHE_HOME: undefined, TMPDIR: root }, async () => {
      await isolatedPlaywright({ chromium }).chromium.launchPersistentContext("profile");
      assert.equal(path.dirname(capturedOptions.downloadsPath), await fs.realpath(root));
      assert(path.basename(capturedOptions.downloadsPath).startsWith("t3-preview-transfer-"));
      context.emit("close");
    });
  } finally {
    await fs.rm(root, { recursive: true, force: true });
  }
});

test("adapter resolves transfer directory via context.browser() for chromium.launch", async () => {
  const root = await makeScratchRoot("t3-adapter-browser-");
  const cacheHome = path.join(root, "cache");
  let staging;
  const browser = new EventEmitter();
  const context = { browser: () => browser };
  const page = new EventEmitter();
  page.context = () => context;
  const chromium = {
    launch: async (options) => {
      staging = options.downloadsPath;
      return browser;
    },
  };
  try {
    await withEnv({ XDG_CACHE_HOME: cacheHome }, async () => {
      await isolatedPlaywright({ chromium }).chromium.launch();
      const source = path.join(root, "upload.txt");
      await fs.writeFile(source, "via-browser");
      const [staged] = await stageUploads(page, [source]);
      assert.equal(await fs.readFile(staged, "utf8"), "via-browser");
      assert(staged.startsWith(staging + path.sep));

      const artifact = path.join(staging, "downloaded.bin");
      const dest = path.join(root, "saved.bin");
      await fs.writeFile(artifact, "from-browser");
      await saveDownload({ page: () => page, path: async () => artifact }, dest);
      assert.equal(await fs.readFile(dest, "utf8"), "from-browser");

      page.emit("close");
      browser.emit("disconnected");
    });
  } finally {
    await fs.rm(root, { recursive: true, force: true });
  }
});

test("adapter cleans up transfer directory when launch rejects", async () => {
  const root = await makeScratchRoot("t3-adapter-fail-");
  const cacheHome = path.join(root, "cache");
  let attemptedDir;
  const chromium = {
    launch: async (options) => {
      attemptedDir = options.downloadsPath;
      await fs.stat(attemptedDir);
      throw new Error("launch boom");
    },
  };
  try {
    await withEnv({ XDG_CACHE_HOME: cacheHome }, async () => {
      await assert.rejects(
        isolatedPlaywright({ chromium }).chromium.launch(),
        /launch boom/,
      );
      assert(attemptedDir);
      await assert.rejects(fs.stat(attemptedDir), { code: "ENOENT" });
    });
  } finally {
    await fs.rm(root, { recursive: true, force: true });
  }
});

test("adapter caches chromium proxy and forwards non-launch properties", () => {
  const chromium = {
    name() {
      return this.label;
    },
    label: "chromium",
    launch: async () => {},
  };
  const first = isolatedPlaywright({ chromium, extra: 42 });
  const second = isolatedPlaywright({ chromium, extra: 99 });
  assert.equal(first.chromium, second.chromium);
  assert.equal(first.extra, 42);
  assert.equal(second.extra, 99);
  assert.equal(first.chromium.name(), "chromium");
  assert.equal(first.chromium.label, "chromium");
});

// --- preview/launch.mjs ---

test("launch validates required, duplicate, relative, executable, CDP, transfer, overlap, and unknown options", async () => {
  const root = await makeScratchRoot("t3-launch-validate-");
  try {
    const { browserDir, executable, profileDir, transferDir } = await createLaunchFixtures(root);
    const otherExec = path.join(browserDir, "chromium");
    await fs.writeFile(otherExec, "");

    const run = (args) => launchParent(args, { spawn: createFakeSpawn(), exit() {}, setExitCode() {} });

    // Missing required options
    await assert.rejects(
      run([`--user-data-dir=${profileDir}`, "--remote-debugging-pipe"]),
      /Expected one --t3-browser-executable/,
    );
    await assert.rejects(
      run([`--t3-browser-executable=${executable}`, "--remote-debugging-pipe"]),
      /Expected one --user-data-dir/,
    );

    // Duplicate options
    await assert.rejects(
      run([
        `--t3-browser-executable=${executable}`,
        `--t3-browser-executable=${executable}`,
        `--user-data-dir=${profileDir}`,
        "--remote-debugging-pipe",
      ]),
      /Expected one --t3-browser-executable/,
    );
    await assert.rejects(
      run([
        `--t3-browser-executable=${executable}`,
        `--user-data-dir=${profileDir}`,
        `--user-data-dir=${profileDir}`,
        "--remote-debugging-pipe",
      ]),
      /Expected one --user-data-dir/,
    );
    await assert.rejects(
      run([
        `--t3-browser-executable=${executable}`,
        `--user-data-dir=${profileDir}`,
        `--t3-transfer-dir=${transferDir}`,
        `--t3-transfer-dir=${transferDir}`,
        "--remote-debugging-pipe",
      ]),
      /Expected one --t3-transfer-dir/,
    );

    // Relative paths
    await assert.rejects(
      run(["--t3-browser-executable=relative/chrome-headless-shell", `--user-data-dir=${profileDir}`, "--remote-debugging-pipe"]),
      /--t3-browser-executable must be an absolute path/,
    );
    await assert.rejects(
      run([`--t3-browser-executable=${executable}`, "--user-data-dir=relative/profile", "--remote-debugging-pipe"]),
      /--user-data-dir must be an absolute path/,
    );
    await assert.rejects(
      run([
        `--t3-browser-executable=${executable}`,
        `--user-data-dir=${profileDir}`,
        "--t3-transfer-dir=relative/t3-preview-transfer-1",
        "--remote-debugging-pipe",
      ]),
      /--t3-transfer-dir must be an absolute path/,
    );

    // Non-chrome-headless-shell executable
    await assert.rejects(
      run([`--t3-browser-executable=${otherExec}`, `--user-data-dir=${profileDir}`, "--remote-debugging-pipe"]),
      /Unsupported preview executable/,
    );

    // Missing --remote-debugging-pipe / forbidden --remote-debugging-port
    await assert.rejects(
      run([`--t3-browser-executable=${executable}`, `--user-data-dir=${profileDir}`]),
      /Preview isolation requires CDP pipes/,
    );
    await assert.rejects(
      run([
        `--t3-browser-executable=${executable}`,
        `--user-data-dir=${profileDir}`,
        "--remote-debugging-pipe",
        "--remote-debugging-port=9222",
      ]),
      /Preview isolation requires CDP pipes/,
    );
    await assert.rejects(
      run([
        `--t3-browser-executable=${executable}`,
        `--user-data-dir=${profileDir}`,
        "--remote-debugging-pipe",
        "--remote-debugging-port",
      ]),
      /Preview isolation requires CDP pipes/,
    );

    // Invalid transfer directory prefix
    const badTransfer = path.join(root, "not-a-transfer-dir");
    await fs.mkdir(badTransfer);
    await assert.rejects(
      run([
        `--t3-browser-executable=${executable}`,
        `--user-data-dir=${profileDir}`,
        `--t3-transfer-dir=${badTransfer}`,
        "--remote-debugging-pipe",
      ]),
      /Invalid transfer directory/,
    );

    // Overlapping directories (profile inside browserDir, transfer inside profileDir)
    await assert.rejects(
      run([
        `--t3-browser-executable=${executable}`,
        `--user-data-dir=${path.join(browserDir, "nested-profile")}`,
        "--remote-debugging-pipe",
      ]),
      /must not overlap/,
    );
    const nestedTransfer = path.join(profileDir, "t3-preview-transfer-nested");
    await fs.mkdir(nestedTransfer, { recursive: true });
    await assert.rejects(
      run([
        `--t3-browser-executable=${executable}`,
        `--user-data-dir=${profileDir}`,
        `--t3-transfer-dir=${nestedTransfer}`,
        "--remote-debugging-pipe",
      ]),
      /must not overlap/,
    );

    // Unknown --t3-* option
    await assert.rejects(
      run([
        `--t3-browser-executable=${executable}`,
        `--user-data-dir=${profileDir}`,
        "--remote-debugging-pipe",
        "--t3-unknown=1",
      ]),
      /Unsupported preview isolation option/,
    );
  } finally {
    await fs.rm(root, { recursive: true, force: true });
  }
});

test("launch passes exact flatpak-spawn isolation flags and maps exit codes and signals", async () => {
  const root = await makeScratchRoot("t3-launch-flags-");
  try {
    const { browserDir, executable, profileDir, transferDir } = await createLaunchFixtures(root);
    const realBrowserDir = await fs.realpath(browserDir);
    const realExecutable = await fs.realpath(executable);
    const realTransferDir = await fs.realpath(transferDir);
    const supervisorSource = await fs.readFile(SUPERVISOR_URL, "utf8");

    let spawned;
    let exitedWith;
    const exitDone = new Promise((resolve) => {
      exitedWith = resolve;
    });
    const fakeSpawn = createFakeSpawn((call) => {
      spawned = call;
      queueMicrotask(() => call.child.emit("exit", null, "SIGTERM"));
    });

    await launchParent(
      [
        `--t3-browser-executable=${executable}`,
        `--user-data-dir=${profileDir}`,
        `--t3-transfer-dir=${transferDir}`,
        "--remote-debugging-pipe",
        "--disable-gpu",
      ],
      {
        spawn: fakeSpawn,
        exit: (code) => exitedWith(code),
        setExitCode: (code) => exitedWith(code),
      },
    );

    const exitCode = await exitDone;
    assert.equal(exitCode, 128 + os.constants.signals.SIGTERM);
    const realProfileDir = await fs.realpath(profileDir);

    assert.equal(spawned.command, "/usr/bin/flatpak-spawn");
    assert.deepEqual(spawned.options, { stdio: [0, 1, 2, 3, 4, "pipe"] });
    assert.deepEqual(spawned.args, [
      "--sandbox", "--clear-env", "--watch-bus", "--directory=/",
      `--sandbox-expose-path-ro=${realBrowserDir}`,
      `--sandbox-expose-path=${realProfileDir}`,
      `--sandbox-expose-path=${realTransferDir}`,
      "--forward-fd=3", "--forward-fd=4", "--forward-fd=5",
      "/usr/bin/env", "-i", "PATH=/app/bin:/usr/bin", "HOME=/tmp/home", "LANG=C.UTF-8", "TMPDIR=/tmp",
      "XDG_CONFIG_HOME=/tmp/config", "XDG_CACHE_HOME=/tmp/cache", "XDG_DATA_HOME=/tmp/data", "XDG_RUNTIME_DIR=/tmp/run",
      "/app/bin/node", "--input-type=module", "--eval", supervisorSource,
      "--", realExecutable, "--remote-debugging-pipe", "--disable-gpu", `--user-data-dir=${realProfileDir}`,
    ]);

    // Verify numeric exit code and unknown signal fallback
    for (const [code, signal, expected] of [
      [0, null, 0],
      [42, null, 42],
      [null, "SIGKILL", 128 + os.constants.signals.SIGKILL],
      [null, "UNKNOWN_SIGNAL", 129],
    ]) {
      let result;
      const done = new Promise((resolve) => {
        result = resolve;
      });
      await launchParent(
        [
          `--t3-browser-executable=${executable}`,
          `--user-data-dir=${profileDir}`,
          "--remote-debugging-pipe",
        ],
        {
          spawn: createFakeSpawn(({ child }) => {
            queueMicrotask(() => child.emit("exit", code, signal));
          }),
          exit: (c) => result(c),
          setExitCode: (c) => result(c),
        },
      );
      assert.equal(await done, expected);
    }
  } finally {
    await fs.rm(root, { recursive: true, force: true });
  }
});

test("launch redirects /run/flatpak ephemeral --user-data-dir to /tmp/t3-ephemeral-profile without exposing it", async () => {
  const root = await makeScratchRoot("t3-launch-ephemeral-");
  try {
    const { browserDir, executable, transferDir } = await createLaunchFixtures(root);
    const realBrowserDir = await fs.realpath(browserDir);
    const realTransferDir = await fs.realpath(transferDir);
    let spawned;
    let exitedWith;
    const exitDone = new Promise((resolve) => {
      exitedWith = resolve;
    });
    await launchParent(
      [
        `--t3-browser-executable=${executable}`,
        "--user-data-dir=/run/flatpak/app/com.t3tools.t3code/playwright_chromiumdev_profile-abc",
        `--t3-transfer-dir=${transferDir}`,
        "--remote-debugging-pipe",
      ],
      {
        spawn: createFakeSpawn((call) => {
          spawned = call;
          queueMicrotask(() => call.child.emit("exit", 0, null));
        }),
        exit: (code) => exitedWith(code),
        setExitCode: (code) => exitedWith(code),
      },
    );
    assert.equal(await exitDone, 0);
    assert(spawned.args.includes(`--sandbox-expose-path-ro=${realBrowserDir}`));
    assert.deepEqual(
      spawned.args.filter((arg) => arg.startsWith("--sandbox-expose-path=")),
      [`--sandbox-expose-path=${realTransferDir}`],
    );
    assert(spawned.args.includes("--user-data-dir=/tmp/t3-ephemeral-profile"));
  } finally {
    await fs.rm(root, { recursive: true, force: true });
  }
});

// --- preview/supervisor.mjs ---

test("supervisor terminates child cleanly when fd 5 pipe closes", async () => {
  const root = await makeScratchRoot("t3-supervisor-");
  const supervisorSource = await fs.readFile(SUPERVISOR_URL, "utf8");
  const childScript = 'console.log("ready"); setInterval(() => {}, 1000);';
  const runtimeDir = path.join(root, "run");
  const child = spawn(
    process.execPath,
    ["--input-type=module", "--eval", supervisorSource, "--", process.execPath, "-e", childScript],
    {
      stdio: ["ignore", "pipe", "pipe", "pipe", "pipe", "pipe"],
      env: { ...process.env, XDG_RUNTIME_DIR: runtimeDir },
    },
  );
  let stdout = "";
  let stderr = "";
  child.stderr.on("data", (chunk) => { stderr += chunk; });
  const exited = new Promise((resolve) => {
    child.on("exit", (code, signal) => resolve({ code, signal }));
  });
  try {
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error(`Timed out waiting for supervisor ready; stderr=${stderr}`)), 10_000);
      child.stdout.on("data", (chunk) => {
        stdout += chunk;
        if (stdout.includes("ready")) {
          clearTimeout(timer);
          resolve();
        }
      });
      child.on("exit", (code, signal) => {
        clearTimeout(timer);
        reject(new Error(`Exited before ready: code=${code} signal=${signal} stderr=${stderr}`));
      });
    });
    child.stdio[5].destroy();
    const result = await exited;
    assert.equal(result.signal, null, stderr);
    assert.equal(result.code, 128 + os.constants.signals.SIGTERM, stderr);
  } finally {
    if (child.exitCode === null && child.signalCode === null) {
      child.kill("SIGKILL");
      await exited;
    }
    await fs.rm(root, { recursive: true, force: true });
  }
});

// --- preview/paths.mjs ---

test("exposedPath leaves non-.t3 paths, ~/.t3-other prefix collisions, and mismatched dev/ino unchanged", async () => {
  const root = await makeScratchRoot("t3-paths-edge-");
  try {
    const fakeHome = path.join(root, "home");
    const nonT3 = path.join(fakeHome, "Documents/file.txt");
    const prefixCollision = path.join(fakeHome, ".t3-other/work");
    const realT3Work = path.join(fakeHome, ".t3/work");
    const backingT3Work = path.join(fakeHome, ".var/app/com.t3tools.t3code/.t3/work");
    await fs.mkdir(path.dirname(nonT3), { recursive: true });
    await fs.writeFile(nonT3, "hello");
    await fs.mkdir(prefixCollision, { recursive: true });
    await fs.mkdir(realT3Work, { recursive: true });
    await fs.mkdir(backingT3Work, { recursive: true });

    await withEnv({ HOME: fakeHome, FLATPAK_ID: "com.t3tools.t3code" }, async () => {
      // Non-.t3 path
      assert.equal(exposedPath(nonT3), await fs.realpath(nonT3));

      // ~/.t3-other must not collide with ~/.t3 prefix
      assert.equal(exposedPath(prefixCollision), await fs.realpath(prefixCollision));

      // --filesystem=home: ~/.t3/work and ~/.var/app/.../.t3/work are distinct directories (different dev/ino)
      assert.equal(exposedPath(realT3Work), await fs.realpath(realT3Work));
      assert.notEqual(exposedPath(realT3Work), await fs.realpath(backingT3Work));
    });
  } finally {
    await fs.rm(root, { recursive: true, force: true });
  }
});
