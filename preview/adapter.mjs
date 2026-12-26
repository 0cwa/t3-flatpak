import { randomBytes } from "node:crypto";
import { constants, createReadStream, createWriteStream } from "node:fs";
import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { pipeline } from "node:stream/promises";
import { exposedPath } from "./paths.mjs";

const transfers = new WeakMap();
const desktopBrowsers = new WeakSet();
const wrappers = new WeakMap();
const remove = (directory) => fsp.rm(directory, { recursive: true, force: true });

async function createTransferDirectory() {
  const cacheHome = process.env.XDG_CACHE_HOME;
  if (cacheHome && path.isAbsolute(cacheHome)) {
    const base = path.join(cacheHome, "t3-preview-transfer");
    await fsp.mkdir(base, { recursive: true, mode: 0o700 });
    return fsp.mkdtemp(path.join(base, "t3-preview-transfer-"));
  }
  return fsp.mkdtemp(path.join(os.tmpdir(), "t3-preview-transfer-"));
}

export function isolatedPlaywright(playwright) {
  let chromium = wrappers.get(playwright.chromium);
  if (!chromium) {
    chromium = new Proxy(playwright.chromium, {
      get(target, property) {
        // T3 connects to Electron's own webview over local CDP. It shares
        // the app's filesystem and never launched through the child sandbox.
        if (property === "connectOverCDP") {
          return async (...args) => {
            const browser = await target.connectOverCDP(...args);
            if (args[1]?.isLocal === true) desktopBrowsers.add(browser);
            return browser;
          };
        }
        if (property !== "launch" && property !== "launchPersistentContext") {
          const value = Reflect.get(target, property);
          return typeof value === "function" ? value.bind(target) : value;
        }
        return async (...args) => {
          const directory = await createTransferDirectory();
          const exposed = exposedPath(directory);
          const options = args[property === "launch" ? 0 : 1] ?? {};
          args[property === "launch" ? 0 : 1] = {
            ...options,
            downloadsPath: exposed,
            args: [...options.args ?? [], `--t3-transfer-dir=${exposed}`],
          };
          try {
            const browser = await target[property](...args);
            transfers.set(browser, exposed);
            browser.once(property === "launch" ? "disconnected" : "close", () => void remove(directory).catch(() => {}));
            return browser;
          } catch (error) {
            await remove(directory);
            throw error;
          }
        };
      },
    });
    wrappers.set(playwright.chromium, chromium);
  }
  return { ...playwright, chromium };
}

function transferDirectory(page) {
  const context = page.context();
  if (transfers.has(context)) return transfers.get(context);
  const browser = context.browser();
  if (desktopBrowsers.has(browser)) return null;
  const directory = transfers.get(browser);
  if (!directory) throw new Error("The isolated browser has no file-transfer directory.");
  return directory;
}

async function copyUpload(source, directory, name, ancestors = new Set()) {
  const stat = await fsp.lstat(source);
  const destination = `/proc/self/fd/${directory.fd}/${name}`;
  if (stat.isSymbolicLink()) {
    throw new Error("Upload directory cannot contain symlinks.");
  } else if (stat.isFile()) {
    await fsp.copyFile(source, destination, constants.COPYFILE_EXCL);
  } else if (stat.isDirectory()) {
    const key = `${stat.dev}:${stat.ino}`;
    if (ancestors.has(key)) throw new Error("Upload directory contains a symlink cycle.");
    await fsp.mkdir(destination, { mode: 0o700 });
    const child = await fsp.open(destination, constants.O_RDONLY | constants.O_DIRECTORY | constants.O_NOFOLLOW);
    try {
      for (const entry of await fsp.readdir(source)) {
        await copyUpload(path.join(source, entry), child, entry, new Set([...ancestors, key]));
      }
    } finally {
      await child.close();
    }
  } else {
    throw new Error("Only regular files and directories can be uploaded.");
  }
}

export async function stageUploads(page, paths) {
  const root = transferDirectory(page);
  if (root === null) return [...paths];
  const staged = [];
  for (const filename of paths) {
    const source = await fsp.realpath(filename);
    const name = path.basename(path.resolve(filename));
    if (!name) throw new Error("Uploading the filesystem root is unsupported.");
    const directory = await fsp.mkdtemp(path.join(root, "upload-"));
    const handle = await fsp.open(directory, constants.O_RDONLY | constants.O_DIRECTORY | constants.O_NOFOLLOW);
    let failed = false;
    try {
      await copyUpload(source, handle, name);
    } catch (error) {
      failed = true;
      throw error;
    } finally {
      await handle.close();
      if (failed) await remove(directory).catch(() => {});
    }
    page.once("close", () => void remove(directory).catch(() => {}));
    staged.push(path.join(directory, name));
  }
  return staged;
}

export async function saveDownload(download, destination) {
  const root = transferDirectory(download.page());
  if (root === null) return download.saveAs(destination);
  const source = await download.path();
  if (!source || path.dirname(source) !== root) throw new Error("Download escaped its staging directory.");
  const directory = await fsp.open(root, constants.O_RDONLY | constants.O_DIRECTORY | constants.O_NOFOLLOW);
  const tempPath = path.join(
    path.dirname(destination),
    `.${path.basename(destination)}.t3-download-${randomBytes(8).toString("hex")}`,
  );
  let input;
  let output;
  let tempCreated = false;
  try {
    input = await fsp.open(`/proc/self/fd/${directory.fd}/${path.basename(source)}`, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
    if (!(await input.stat()).isFile()) throw new Error("Download is not a regular file.");
    output = await fsp.open(tempPath, constants.O_WRONLY | constants.O_CREAT | constants.O_EXCL | constants.O_NOFOLLOW, 0o600);
    tempCreated = true;
    await pipeline(
      createReadStream("", { fd: input.fd, autoClose: false, emitClose: false }),
      createWriteStream("", { fd: output.fd, autoClose: false, emitClose: false }),
    );
    await output.close();
    output = undefined;
    await fsp.rename(tempPath, destination);
    tempCreated = false;
  } finally {
    await input?.close();
    await output?.close();
    await directory.close();
    if (tempCreated) {
      await fsp.rm(tempPath, { force: true }).catch(() => {});
    }
  }
}
