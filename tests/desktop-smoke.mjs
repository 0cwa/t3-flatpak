// Runs inside an isolated X11 and D-Bus session as a disposable OS user.
import { spawn, execFileSync } from 'node:child_process';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';

const app = 'com.t3tools.t3code';
const home = process.env.HOME;
const data = join(home, '.var/app', app, '.t3/userdata');
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const check = (condition, message) => { if (!condition) throw new Error(message); };
async function waitFor(fn, description, ms = 60000) {
  const end = Date.now() + ms;
  while (Date.now() < end) { try { const result = await fn(); if (result) return result; } catch {} await delay(500); }
  throw new Error(`Timed out waiting for ${description}`);
}
async function connect() {
  const target = await waitFor(async () => (await (await fetch('http://127.0.0.1:9222/json/list')).json()).find(x => x.type === 'page'), 'app window');
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
  let next = 0;
  const pending = new Map();
  ws.onmessage = event => { const message = JSON.parse(event.data); if (pending.has(message.id)) { pending.get(message.id)(message); pending.delete(message.id); } };
  return { ws, async call(method, params = {}) { const id = ++next; const result = new Promise(resolve => pending.set(id, resolve)); ws.send(JSON.stringify({ id, method, params })); const response = await result; if (response.error) throw new Error(JSON.stringify(response.error)); return response.result; }, async eval(expression) { const result = await this.call('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (result.exceptionDetails) throw new Error(JSON.stringify(result.exceptionDetails)); return result.result.value; } };
}
async function launch() {
  const child = spawn('flatpak', ['run', '--user', app, '--remote-debugging-port=9222'], { stdio: 'inherit' });
  child.on('error', e => console.error(e));
  const cdp = await connect();
  await waitFor(() => cdp.eval('document.body.innerText.length > 0'), 'rendered application');
  return { child, cdp };
}
async function click(cdp, selector) { await waitFor(() => cdp.eval(`Boolean(document.querySelector(${JSON.stringify(selector)}))`), selector); await cdp.eval(`document.querySelector(${JSON.stringify(selector)}).click()`); }
async function clickText(cdp, label) { const expr = `Array.from(document.querySelectorAll('button')).find(x => x.innerText.trim() === ${JSON.stringify(label)})`; await waitFor(() => cdp.eval(`Boolean(${expr})`), label); await cdp.eval(`${expr}.click()`); }
async function close({child, cdp}) {
  // Closing the actual window exercises the desktop's normal shutdown path.
  cdp.call('Runtime.evaluate', {expression:'window.close()'}).catch(() => {});
  const code = await Promise.race([new Promise(resolve => child.once('exit', resolve)), delay(15000).then(() => { throw new Error('App did not exit after closing its window'); })]);
  check(code === 0, `App exited with status ${code}`);
  cdp.ws.close();
}
function terminalLogBytes() {
  try {
    return readdirSync(join(data, 'logs/terminals')).reduce((total, f) => total + readFileSync(join(data, 'logs/terminals', f)).length, 0);
  } catch {
    return 0;
  }
}
async function runTerminalCommand(cdp, command, marker, priorBytes) {
  await waitFor(() => cdp.eval('Boolean(document.querySelector("[aria-label=\\"Toggle terminal drawer\\"]:not(:disabled)"))'), 'terminal drawer toggle');
  if (await cdp.eval('document.querySelector("[aria-label=\\"Toggle terminal drawer\\"]").getAttribute("aria-pressed") !== "true"')) {
    await click(cdp, '[aria-label="Toggle terminal drawer"]:not(:disabled)');
  }
  await waitFor(() => cdp.eval('Boolean(document.querySelector("[aria-label=\\"Terminal input\\"]"))'), 'terminal input');
  await waitFor(() => terminalLogBytes() > priorBytes, 'terminal shell');
  execFileSync('xdotool', ['search', '--onlyvisible', '--name', 'T3 Code', 'windowfocus']);
  await cdp.eval('document.querySelector("[aria-label=\\"Terminal input\\"]").focus()');
  // The output marker differs from the typed command, so echo alone cannot pass.
  execFileSync('xdotool', ['type', '--clearmodifiers', command]);
  execFileSync('xdotool', ['key', 'Return']);
  await waitFor(() => { try { return readdirSync(join(data, 'logs/terminals')).some(f => readFileSync(join(data, 'logs/terminals', f), 'utf8').includes(marker)); } catch { return false; } }, `terminal command output (${marker})`);
}
async function main() {
  let run = await launch();
  await clickText(run.cdp, 'Start without an agent');
  await clickText(run.cdp, 'Start without a project');
  await runTerminalCommand(run.cdp, "printf 'ISSUE30_%s\\n' TERMINAL_OK", 'ISSUE30_TERMINAL_OK', 0);
  await click(run.cdp, '[aria-label="Settings"]');
  await click(run.cdp, '[aria-label="In-app notifications"]');
  await waitFor(() => JSON.parse(readFileSync(join(data, 'client-settings.json'))).inAppNotificationsEnabled === true, 'saved setting');
  await close(run);
  run = await launch();
  await click(run.cdp, '[aria-label="Settings"]');
  await waitFor(() => run.cdp.eval('Boolean(document.querySelector("[aria-label=\\"In-app notifications\\"]"))'), 'settings switch');
  check(await run.cdp.eval('document.querySelector("[aria-label=\\"In-app notifications\\"]").getAttribute("aria-checked")') === 'true', 'Setting did not survive restart');
  await close(run);
  const priorCommit = execFileSync('flatpak', ['info', '--user', '--show-commit', app], {encoding:'utf8'}).trim();
  execFileSync('flatpak', ['install', '--user', '-y', '--reinstall', '--no-deps', '--bundle', process.argv[2]], {stdio:'inherit'});
  const candidateCommit = execFileSync('flatpak', ['info', '--user', '--show-commit', app], {encoding:'utf8'}).trim();
  check(priorCommit !== candidateCommit, 'Candidate did not replace the prior package');
  run = await launch();
  await click(run.cdp, '[aria-label="Settings"]');
  await waitFor(() => run.cdp.eval('Boolean(document.querySelector("[aria-label=\\"In-app notifications\\"]"))'), 'settings switch');
  check(await run.cdp.eval('document.querySelector("[aria-label=\\"In-app notifications\\"]").getAttribute("aria-checked")') === 'true', 'Setting did not survive upgrade');
  await click(run.cdp, '[aria-label="In-app notifications"]');
  await waitFor(() => JSON.parse(readFileSync(join(data, 'client-settings.json'))).inAppNotificationsEnabled === false, 'candidate saved setting');
  await close(run);
  const priorTerminalBytes = terminalLogBytes();
  run = await launch();
  await runTerminalCommand(run.cdp, "printf 'CANDIDATE_%s\\n' TERMINAL_OK", 'CANDIDATE_TERMINAL_OK', priorTerminalBytes);
  await click(run.cdp, '[aria-label="Settings"]');
  await waitFor(() => run.cdp.eval('Boolean(document.querySelector("[aria-label=\\"In-app notifications\\"]"))'), 'candidate settings switch');
  check(await run.cdp.eval('document.querySelector("[aria-label=\\"In-app notifications\\"]").getAttribute("aria-checked")') === 'false', 'Candidate setting did not survive restart');
  await close(run);
  console.log('Desktop launch, terminal, restart, upgrade and candidate verification passed');
}
try { await main(); } catch (error) {
  console.error(error);
  try { execFileSync('import', ['-window', 'root', join(process.env.T3_DESKTOP_EVIDENCE, 'screen.png')]); } catch {}
  try { execFileSync('flatpak', ['kill', app]); } catch {}
  process.exitCode = 1;
}
