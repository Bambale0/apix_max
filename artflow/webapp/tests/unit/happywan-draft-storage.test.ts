import assert from "node:assert/strict";
import test from "node:test";
import { hasDraftInput, readUserDrafts, saveUserDrafts } from "../../src/lib/draft-storage.ts";
import { defaultHappyWan, HAPPYWAN, happyWanBody } from "../../src/lib/happywan.ts";
import type { HappyWanOptions } from "../../src/lib/happywan.ts";
import type { GenerationDraft } from "../../src/lib/types";

function draft(options = defaultHappyWan()): GenerationDraft {
  return { kind: "video", model: HAPPYWAN, prompt: "", promptId: null, sourceTitle: "",
    aspectRatio: "9:16", quality: "basic", count: 1, taskCount: 1, mode: "text", duration: 5, resolution: "720p",
    referenceUrls: [], videoUrl: "", videoStart: 0, videoEnd: null, audioIds: [], characterIds: [],
    seed: null, grokMode: "normal", happywan: options };
}
function storage() {
  const values = new Map<string, string>();
  return { getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => { values.set(key, value); } };
}
const cases: [string, Partial<HappyWanOptions>][] = [
  ["parked photo", { image_urls: ["https://media.example.test/photo.png"] }],
  ["parked video", { video_urls: ["https://media.example.test/input.mp4"] }],
  ["parked audio", { audio_urls: ["https://media.example.test/voice.wav"] }],
  ["reference mode", { scenario: "reference" }],
  ["edit mode", { scenario: "edit", video_urls: ["https://media.example.test/edit.mp4"] }],
  ["modified settings", { duration: 8, resolution: "1080p", aspect_ratio: "9:16", generate_audio: false }],
];
for (const [label, patch] of cases) {
  test("HappyWan draft protects and restores " + label + " without a prompt", () => {
    const options = { ...defaultHappyWan(), ...patch };
    const video = draft(options);
    const s = storage();
    assert.equal(hasDraftInput(video), true, "must not replace unfinished draft");
    assert.equal(saveUserDrafts(s, 7, { video }), true);
    assert.deepEqual(readUserDrafts(s, 7).video?.happywan, options);
    assert.deepEqual(readUserDrafts(s, 8), {});
    if (options.scenario === "text") {
      assert.deepEqual(happyWanBody(options).image_urls, []);
      assert.deepEqual(happyWanBody(options).video_urls, []);
      assert.deepEqual(happyWanBody(options).audio_urls, []);
    }
  });
}
test("a genuinely empty HappyWan draft can be replaced and clears persisted input", () => {
  const s = storage();
  assert.equal(hasDraftInput(draft()), false);
  assert.equal(saveUserDrafts(s, 7, { video: draft({ ...defaultHappyWan(), duration: 8 }) }), true);
  assert.equal(saveUserDrafts(s, 7, { video: draft() }), true);
  assert.deepEqual(readUserDrafts(s, 7), {});
});
test("private template is not persisted as an ordinary draft", () => {
  const s = storage();
  const video = { ...draft({ ...defaultHappyWan(), duration: 8 }), promptId: 42 };
  assert.equal(hasDraftInput(video), false);
  assert.equal(saveUserDrafts(s, 7, { video }), true);
  assert.deepEqual(readUserDrafts(s, 7), {});
});
