export function traceCdp(source, destination, log) {
  let pending = Buffer.alloc(0);
  source.on("data", (chunk) => {
    destination.write(chunk);
    pending = Buffer.concat([pending, chunk]);
    let boundary;
    while ((boundary = pending.indexOf(0)) !== -1) {
      const frame = pending.subarray(0, boundary);
      pending = pending.subarray(boundary + 1);
      try {
        const message = JSON.parse(frame.toString("utf8"));
        if (typeof message.method === "string" && Number.isInteger(message.id)) {
          log(`cdp-send method=${message.method} id=${message.id}`);
        } else if (typeof message.id === "number") {
          log(`cdp-receive response id=${message.id} error=${Boolean(message.error)}`);
        } else if (typeof message.method === "string") {
          log(`cdp-receive event=${message.method}`);
        }
      } catch {
        log("cdp-frame invalid-json");
      }
    }
  });
  source.on("end", () => destination.end());
  source.on("error", (error) => destination.destroy(error));
  destination.on("error", () => source.destroy());
}
