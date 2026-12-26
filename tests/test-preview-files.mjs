import assert from "node:assert/strict";
import { constants } from "node:fs";
import fs from "node:fs/promises";
import { EventEmitter } from "node:events";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { isolatedPlaywright, saveDownload, stageUploads } from "../preview/adapter.mjs";
import { parent as launchParent } from "../preview/launch.mjs";
import { exposedPath } from "../preview/paths.mjs";

test("only local desktop connections use Playwright's native transfers", async () => {
  const { chromium } = isolatedPlaywright({ chromium: {
    connectOverCDP: async () => ({}),
  } });
  const pageFor = (browser) => ({ context: () => ({ browser: () => browser }) });
  const desktop = pageFor(await chromium.connectOverCDP("desktop", { isLocal: true }));
  const files = ["/project/photo.png"];
  assert.deepEqual(await stageUploads(desktop, files), files);
  const saved = [];
  const download = (page) => ({ page: () => page, saveAs: async (name) => saved.push(name) });
  await saveDownload(download(desktop), "artwork.png");
  for (const other of [pageFor(await chromium.connectOverCDP("remote")), pageFor({})]) {
    await assert.rejects(stageUploads(other, files), /no file-transfer directory/);
    await assert.rejects(saveDownload(download(other), "other.png"), /no file-transfer directory/);
  }
  assert.deepEqual(saved, ["artwork.png"]);
});

test("transfers preserve authorized content and refuse browser-controlled read paths", async () => {
  const scratch = path.join(os.homedir(), "agent-scratch/t3-flatpak/preview-unit-tests");
  await fs.mkdir(scratch, { recursive: true });
  const root = await fs.mkdtemp(path.join(scratch, "files-"));
  const previousTmpdir = process.env.TMPDIR;
  const previousXdgCache = process.env.XDG_CACHE_HOME;
  process.env.TMPDIR = root;
  process.env.XDG_CACHE_HOME = path.join(root, "cache");
  const context = new EventEmitter();
  const page = new EventEmitter();
  page.context = () => context;
  let staging;
  const chromium = { launchPersistentContext: async (_, options) => {
    staging = options.downloadsPath;
    return context;
  } };
  try {
    await isolatedPlaywright({ chromium }).chromium.launchPersistentContext("profile");
    const source = path.join(root, "source.txt");
    await fs.writeFile(source, "authorized upload");
    const alias = path.join(root, "alias.txt");
    await fs.symlink(source, alias);
    const [uploaded] = await stageUploads(page, [alias]);
    assert.equal(path.basename(uploaded), "alias.txt");
    assert.equal(await fs.readFile(uploaded, "utf8"), "authorized upload");
    const tree = path.join(root, "directory");
    await fs.mkdir(tree);
    await fs.writeFile(path.join(tree, "nested.txt"), "directory upload");
    const [directory] = await stageUploads(page, [tree]);
    assert.equal(await fs.readFile(path.join(directory, "nested.txt"), "utf8"), "directory upload");

    const leakTree = path.join(root, "leak-directory");
    await fs.mkdir(leakTree);
    await fs.symlink(source, path.join(leakTree, "secret-link.txt"));
    await assert.rejects(stageUploads(page, [leakTree]), /symlink/);

    await fs.symlink(tree, path.join(tree, "cycle"));
    await assert.rejects(stageUploads(page, [tree]), /symlink/);

    const download = (filename) => ({ page: () => page, path: async () => filename });
    const artifact = path.join(staging, "artifact");
    const destination = path.join(root, "saved");
    await fs.writeFile(artifact, "download bytes");
    await saveDownload(download(artifact), destination);
    assert.equal(await fs.readFile(destination, "utf8"), "download bytes");
    assert.equal((await fs.stat(destination)).mode & 0o777, 0o600);

    await fs.writeFile(artifact, "updated download bytes");
    await saveDownload(download(artifact), destination);
    assert.equal(await fs.readFile(destination, "utf8"), "updated download bytes");
    assert.equal((await fs.stat(destination)).mode & 0o777, 0o600);
    const leftovers = (await fs.readdir(root)).filter((entry) => entry.startsWith(".saved.t3-download-"));
    assert.deepEqual(leftovers, []);

    const existingDir = path.join(root, "existing-dir");
    await fs.mkdir(existingDir);
    await assert.rejects(saveDownload(download(artifact), existingDir));
    const dirLeftovers = (await fs.readdir(root)).filter((entry) => entry.startsWith(".existing-dir.t3-download-"));
    assert.deepEqual(dirLeftovers, []);

    await assert.rejects(saveDownload(download(source), path.join(root, "escape")), /escaped/);
    await fs.unlink(artifact);
    await fs.symlink(source, artifact);
    await assert.rejects(saveDownload(download(artifact), path.join(root, "symlink")), { code: "ELOOP" });
    assert.equal(await fs.readFile(source, "utf8"), "authorized upload");
    await fs.unlink(artifact);
    await fs.mkdir(artifact);
    await assert.rejects(saveDownload(download(artifact), path.join(root, "directory-download")), /regular file/);
  } finally {
    if (previousTmpdir === undefined) delete process.env.TMPDIR;
    else process.env.TMPDIR = previousTmpdir;
    if (previousXdgCache === undefined) delete process.env.XDG_CACHE_HOME;
    else process.env.XDG_CACHE_HOME = previousXdgCache;
    context.emit("close");
    page.emit("close");
    await fs.rm(root, { recursive: true, force: true });
  }
});

test("launch cleans up transfer directory when sandbox spawn emits error", async () => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "t3-launch-test-"));
  const browserDir = path.join(root, "browser");
  const executable = path.join(browserDir, "chrome-headless-shell");
  const profileDir = path.join(root, "profile");
  const transferDir = path.join(root, "t3-preview-transfer-err");
  await fs.mkdir(browserDir);
  await fs.writeFile(executable, "");
  await fs.mkdir(transferDir);
  await fs.writeFile(path.join(transferDir, "temp.txt"), "stale");

  let resolvedCode;
  const done = new Promise((resolve) => {
    resolvedCode = resolve;
  });
  const fakeSpawn = () => {
    const child = new EventEmitter();
    child.stdio = [null, null, null, null, null, { destroy() {} }];
    child.kill = () => {};
    queueMicrotask(() => child.emit("error", new Error("spawn failed")));
    return child;
  };
  try {
    await launchParent(
      [
        `--t3-browser-executable=${executable}`,
        `--user-data-dir=${profileDir}`,
        `--t3-transfer-dir=${transferDir}`,
        "--remote-debugging-pipe",
      ],
      {
        spawn: fakeSpawn,
        setExitCode: (code) => resolvedCode(code),
        exit: (code) => resolvedCode(code),
      },
    );
    assert.equal(await done, 1);
    await assert.rejects(fs.stat(transferDir), { code: "ENOENT" });
  } finally {
    await fs.rm(root, { recursive: true, force: true });
  }
});

test("exposedPath honors FLATPAK_ID and defaults to com.t3tools.t3code", async () => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "t3-paths-test-"));
  const prevHome = process.env.HOME;
  const prevFlatpakId = process.env.FLATPAK_ID;
  try {
    const fakeHome = path.join(root, "home");
    const defaultBacking = path.join(fakeHome, ".var/app/com.t3tools.t3code/.t3");
    const customBacking = path.join(fakeHome, ".var/app/org.example.Custom/.t3");
    await fs.mkdir(path.join(defaultBacking, "work"), { recursive: true });
    await fs.mkdir(path.join(customBacking, "work"), { recursive: true });
    const homePersisted = path.join(fakeHome, ".t3");
    await fs.symlink(defaultBacking, homePersisted);

    process.env.HOME = fakeHome;
    delete process.env.FLATPAK_ID;
    assert.equal(
      exposedPath(path.join(homePersisted, "work")),
      await fs.realpath(path.join(defaultBacking, "work")),
    );

    await fs.unlink(homePersisted);
    await fs.symlink(customBacking, homePersisted);
    process.env.FLATPAK_ID = "org.example.Custom";
    assert.equal(
      exposedPath(path.join(homePersisted, "work")),
      await fs.realpath(path.join(customBacking, "work")),
    );
  } finally {
    if (prevHome === undefined) delete process.env.HOME;
    else process.env.HOME = prevHome;
    if (prevFlatpakId === undefined) delete process.env.FLATPAK_ID;
    else process.env.FLATPAK_ID = prevFlatpakId;
    await fs.rm(root, { recursive: true, force: true });
  }
});
