import test from "node:test";
import assert from "node:assert/strict";
import { happyWanPromptLength, happyWanPromptTooLong, acceptsHappyWanPrice, decodeHappyWan, defaultHappyWan, happyWanBody, singleHappyWanPhoto } from "../../src/lib/happywan.ts";

test("text never forwards parked refs unlike PRO", () => {
  const options = { ...defaultHappyWan(), image_urls: ["https://media.example/first.jpg"] };
  assert.deepEqual(happyWanBody(options).image_urls, []);
  assert.deepEqual(happyWanBody({ ...options, scenario: "reference" }).image_urls, options.image_urls);
});

test("edit inherits duration and ratio, retains ordered and repeated source roles", () => {
  const refs = ["https://media.example/a.mp4", "https://media.example/b.mp4", "https://media.example/a.mp4"];
  const body = happyWanBody({ ...defaultHappyWan(), scenario: "edit", video_urls: refs });
  assert.equal("duration" in body, false);
  assert.equal("aspect_ratio" in body, false);
  assert.deepEqual(body.video_urls, refs);
});

test("restored drafts reject bad options or injected URLs and discard unknown fields", () => {
  const options = defaultHappyWan();
  assert.equal(decodeHappyWan({ ...options, duration: 46 }), undefined);
  assert.equal(decodeHappyWan({ ...options, image_urls: ["javascript:alert(1)"] }), undefined);
  assert.deepEqual(decodeHappyWan({ ...options, model: "alien", billing: 0 }), options);
});

test("owner photo shortcut requires precisely one completed image result", () => {
  const url = "https://apix.example/static/result.png";
  const photo = { status: "done", gen_type: "image", result_url: url, result_urls: [url] };
  assert.equal(singleHappyWanPhoto(photo), url);
  assert.equal(singleHappyWanPhoto({ ...photo, result_urls: [url, "https://apix.example/static/second.png"] }), undefined);
  assert.equal(singleHappyWanPhoto({ ...photo, gen_type: "video" }), undefined);
  assert.equal(singleHappyWanPhoto({ ...photo, status: "pending" }), undefined);
});

test("HappyWan accepts only a charge no higher than the visible price", () => {
  const quote = { cost_credits: 12, billable_seconds: 5, can_run: true };
  assert.equal(acceptsHappyWanPrice(undefined, quote), false);
  assert.equal(acceptsHappyWanPrice(10, quote), false);
  assert.equal(acceptsHappyWanPrice(12, quote), true);
  assert.equal(acceptsHappyWanPrice(15, quote), true);
  assert.equal(acceptsHappyWanPrice(15, { ...quote, can_run: false }), false);
  assert.equal(acceptsHappyWanPrice(15, { ...quote, cost_credits: Number.NaN }), false);
});


test("HappyWan native maximum counts Unicode codepoints, not UTF-16 units", () => {
  const prompt = "😀".repeat(20_000);
  assert.equal(happyWanPromptLength(prompt), 20_000);
  assert.equal(happyWanPromptTooLong(prompt), false);
  assert.equal(happyWanPromptTooLong(prompt + "x"), true);
});

test("owner-scoped media IDs survive the native HappyWan draft round trip",()=>{
 const ref="/api/v1/media/00000000-0000-4000-8000-000000000001";
 const d={...defaultHappyWan(),scenario:"reference" as const,image_urls:[ref],video_urls:[ref],audio_urls:[ref]};
 assert.deepEqual(decodeHappyWan(d),d);
 assert.deepEqual(happyWanBody(d).video_urls,[ref]);
 assert.equal(decodeHappyWan({...d,audio_urls:[ref+"?x=1"]}),undefined);
});
