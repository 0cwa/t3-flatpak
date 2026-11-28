import fs from "node:fs";
import net from "node:net";
import os from "node:os";
import { spawn } from "node:child_process";

const [executable, ...args] = process.argv.slice(1);
fs.mkdirSync("/tmp/run", { mode: 0o700, recursive: true });
const lifetime = new net.Socket({ fd: 5, readable: true, writable: false });
let browser;
let stopping = false;
const diagnostics = process.env.T3_PREVIEW_CDP_DIAGNOSTICS === "synthetic-html";
const diagnostic = (message) => { if (diagnostics) console.error(`[T3-HTML-DIAG] ${message}`); };
const kill = (signal) => {
  if (browser?.pid) {
    try { process.kill(-browser.pid, signal); } catch (error) { if (error.code !== "ESRCH") throw error; }
  }
};
const stop = () => {
  if (stopping) return;
  stopping = true;
  kill("SIGTERM");
  setTimeout(() => { kill("SIGKILL"); process.exit(143); }, 1000).unref();
};
lifetime.on("end", stop).on("error", stop).resume();
process.on("SIGTERM", stop).on("SIGINT", stop).on("SIGHUP", stop);
if (diagnostics) {
  diagnostic("phase=browser-spawn");
  browser = spawn(executable, args, { detached: true, stdio: [0, 1, "pipe", "pipe", "pipe"] });
  const commands = fs.createReadStream(null, { fd: 3, autoClose: false });
  const responses = fs.createWriteStream(null, { fd: 4, autoClose: false });
  traceCdp(commands, browser.stdio[3], diagnostic);
  traceCdp(browser.stdio[4], responses, diagnostic);
  browser.stderr.on("data", (data) => {
    process.stderr.write(`[T3-HTML-DIAG] child-stderr ${data.toString()}`);
  });
  browser.on("spawn", () => diagnostic(`phase=browser-spawned pid=${browser.pid}`));
} else {
  browser = spawn(executable, args, { detached: true, stdio: [0, 1, 2, 3, 4] });
}
browser.on("error", (error) => {
  diagnostic(`phase=browser-error code=${error.code ?? "unknown"}`);
  console.error(`Preview isolation: ${error.message}`);
  process.exit(1);
});
browser.on("exit", (code, signal) => {
  diagnostic(`phase=browser-exit code=${code ?? "none"} signal=${signal ?? "none"}`);
  kill("SIGKILL");
  process.exit(code ?? 128 + (os.constants.signals[signal] ?? 1));
});
