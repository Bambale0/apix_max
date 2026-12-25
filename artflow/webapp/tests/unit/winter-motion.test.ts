import test from "node:test";
import assert from "node:assert/strict";
import { winterFrames, WINTER_FRAMES, WINTER_FPS, WINTER_DURATION, type WinterTrack } from "../../src/features/winter/winter-motion.ts";

test("winter assets use 150 sampled frames in a five second 30 Hz cycle", () => {
  assert.equal(WINTER_FRAMES, 150);
  assert.equal(WINTER_FPS, 30);
  assert.equal(WINTER_DURATION, 5000);
  for (const track of ["snow","sway","twinkle","orbit","frost"] as WinterTrack[]) {
    const frames = winterFrames(track, .25);
    assert.equal(frames.length, 151);
    assert.equal(frames[0].offset, 0);
    assert.equal(frames.at(-1)?.offset, 1);
    for(let i=1;i<frames.length;i++) assert.ok(Number(frames[i].offset)>Number(frames[i-1].offset));
    const {offset: _start, ...first}=frames[0];
    const {offset: _end, ...last}=frames[150];
    if(track !== "orbit") assert.deepEqual(first,last);
    else assert.equal(first.opacity,last.opacity); // endpoint rotation differs by exactly 360 degrees
  }
});

test("phase shifts create different decorative poses without changing cycle length", () => {
  assert.notDeepEqual(winterFrames("snow", 0)[0], winterFrames("snow", .5)[0]);
  assert.notDeepEqual(winterFrames("twinkle", 0)[0], winterFrames("twinkle", .25)[0]);
});
