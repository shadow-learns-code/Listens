import assert from "node:assert/strict";
import { test } from "node:test";
import { outputDeviceIds, removedOutputDevices } from "./audioDevices.ts";

test("only disconnected audio outputs pause playback", () => {
  const previous = outputDeviceIds([
    { kind: "audioinput", deviceId: "mic" },
    { kind: "audiooutput", deviceId: "headphones" },
    { kind: "audiooutput", deviceId: "speakers" },
  ]);
  const current = outputDeviceIds([
    { kind: "audiooutput", deviceId: "speakers" },
    { kind: "audiooutput", deviceId: "bluetooth" },
  ]);
  assert.deepEqual(removedOutputDevices(previous, current), ["headphones"]);
});

test("adding an output device does not count as a disconnect", () => {
  const previous = outputDeviceIds([{ kind: "audiooutput", deviceId: "speakers" }]);
  const current = outputDeviceIds([
    { kind: "audiooutput", deviceId: "speakers" },
    { kind: "audiooutput", deviceId: "headphones" },
  ]);
  assert.deepEqual(removedOutputDevices(previous, current), []);
});
