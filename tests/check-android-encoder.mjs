// Exercise the real serve-emu resolver and encoder arguments in the installed app.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { pathToFileURL } from 'node:url';

const encoder = await import(pathToFileURL(process.argv[2]));
if (process.argv[3] === 'override') {
  assert.equal(encoder.resolveFfmpeg(), '/app/bin/ffmpeg');
  await encoder.createFfmpegAvailabilityProbe()();
  console.log('Launcher preserved the explicit FFmpeg override.');
  process.exit(0);
}
assert.equal(process.env.SERVE_EMU_FFMPEG, undefined);
assert.equal(encoder.resolveFfmpeg(), 'ffmpeg');
const lookup = spawnSync('sh', ['-c', 'command -v ffmpeg'], { encoding: 'utf8' });
assert.equal(lookup.status, 0, lookup.stderr);
assert.equal(lookup.stdout.trim(), '/app/bin/ffmpeg', 'default must resolve to the packaged encoder');
await encoder.createFfmpegAvailabilityProbe()();
const args = encoder.ffmpegEncoderArgs({ width: 16, height: 16, fps: 30, bitRate: 100000, keyFrameInterval: 1 });
const result = spawnSync(encoder.resolveFfmpeg(), args, { input: Buffer.alloc(16 * 16 * 3), maxBuffer: 1024 * 1024 });
assert.equal(result.status, 0, String(result.stderr));
assert.ok(result.stdout.length > 0, 'encoder produced no H.264');
assert.ok(result.stdout.includes(Buffer.from([0, 0, 0, 1])), 'missing Annex-B start code');
process.env.SERVE_EMU_FFMPEG = ' /app/bin/ffmpeg ';
assert.equal(encoder.resolveFfmpeg(), '/app/bin/ffmpeg');
await encoder.createFfmpegAvailabilityProbe()();
process.env.SERVE_EMU_FFMPEG = '/does-not-exist/t3-encoder';
await assert.rejects(encoder.createFfmpegAvailabilityProbe()(), /does-not-exist/);
console.log('FFmpeg encoded an H.264 frame through the hub resolver; explicit override was honored.');
