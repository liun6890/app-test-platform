import test, { before, after } from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

let vite;
let validRunParameters;

before(async () => {
  vite = await createServer({
    root: fileURLToPath(new URL("../", import.meta.url)), configFile: false,
    server: { middlewareMode: true, hmr: false, watch: null },
    optimizeDeps: { noDiscovery: true },
  });
  ({ validRunParameters } = await vite.ssrLoadModule("/src/lib/runs.ts"));
});
after(async () => { await vite?.close(); });

test("operator concurrency above previous limits is accepted", () => {
  for (const workers of [1, 10, 40, 100]) {
    assert.equal(validRunParameters({ duration: 10, cycles: 1, throttle: 250, workers }), true);
  }
});

test("operator concurrency must still be a positive integer", () => {
  for (const workers of [0, -1, 1.5, NaN, Infinity]) {
    assert.equal(validRunParameters({ duration: 10, cycles: 1, throttle: 250, workers }), false);
  }
});
