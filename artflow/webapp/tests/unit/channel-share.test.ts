import assert from "node:assert/strict";
import { test } from "node:test";
import { parseStartTarget } from "../../src/lib/telegram.ts";

test("channel post startapp keeps exact generation id despite referral attribution", () => {
  assert.deepEqual(parseStartTarget("remix_123__ref_Abc"), { kind: "remix", value: "123" });
});

import { channelShareLink, registrationBotLink } from "../../src/lib/telegram.ts";
test("channel share starts private draft and never posts directly", () => {
  assert.equal(channelShareLink("@TestBot", 123), "https://t.me/TestBot?start=sharefeed_123");
  assert.equal(channelShareLink("https://evil.example/", 123), "");
  assert.equal(channelShareLink("TestBot", -1), "");
});
test("locked users retain channel post target and referral", () => {
  assert.equal(registrationBotLink("TestBot", "remix_123__ref_Abc"), "https://t.me/TestBot?start=ref_Abc__feed_123");
  assert.equal(registrationBotLink("TestBot", "remix_123"), "https://t.me/TestBot?start=feed_123");
  assert.deepEqual(parseStartTarget("remix_123"), { kind: "remix", value: "123" });
});
