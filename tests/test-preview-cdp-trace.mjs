import assert from "node:assert/strict";
import { PassThrough } from "node:stream";
import test from "node:test";
import { traceCdp } from "../preview/cdp-trace.mjs";

test("CDP diagnostic forwards messages and logs names without payloads", async () => {
  const source = new PassThrough();
  const destination = new PassThrough();
  const logs = [];
  const received = [];
  destination.on("data", (chunk) => received.push(chunk));
  traceCdp(source, destination, (message) => logs.push(message));

  const messages = [
    { id: 7, method: "Page.enable", params: { secret: "must-not-be-logged" } },
    { method: "Page.loadEventFired", params: { timestamp: 42 } },
    { id: 7, result: { secret: "must-not-be-logged" } },
  ];
  const wire = Buffer.from(messages.map((message) => JSON.stringify(message) + "\0").join(""));
  source.write(wire.subarray(0, 17));
  source.end(wire.subarray(17));
  await new Promise((resolve) => destination.on("finish", resolve));

  assert.deepEqual(Buffer.concat(received), wire);
  assert.deepEqual(logs, [
    "cdp-send method=Page.enable id=7",
    "cdp-receive event=Page.loadEventFired",
    "cdp-receive response id=7 error=false",
  ]);
  assert(!logs.join(" ").includes("must-not-be-logged"));
});
