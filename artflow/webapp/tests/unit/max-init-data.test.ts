import test from "node:test";
import assert from "node:assert/strict";
import { maxInitDataIsFresh, readMaxInitData, parseStartTarget, registrationBotLink } from "../../src/lib/max.ts";

const now = Math.floor(Date.now() / 1000);
const raw = "auth_date=" + now + "&user=%7B%22id%22%3A1%7D&hash=" + "a".repeat(64);

test("MAX launch data checks freshness and duplicate parameters", () => {
  assert.equal(maxInitDataIsFresh(raw, now), true);
  assert.equal(maxInitDataIsFresh(raw + "&auth_date=" + now, now), false);
  assert.equal(maxInitDataIsFresh("auth_date=" + (now - 3601), now), false);
  assert.equal(maxInitDataIsFresh("auth_date=" + (now + 61), now), false);
});
test("MAX SDK data is passed byte for byte and old launch data cannot override it", () => {
  const g = globalThis as unknown as { window: unknown };
  g.window = { WebApp: { initData: raw }, location: { href: "https://example.test/app/#WebAppData=" + encodeURIComponent(raw + "&x=old") } };
  assert.equal(readMaxInitData(), raw);
  g.window = { WebApp: { initData: "auth_date=1" }, location: { href: "https://example.test/app/#WebAppData=" + encodeURIComponent(raw) } };
  assert.equal(readMaxInitData(), "");
  g.window = { location: { href: "https://example.test/app/#WebAppData=" + encodeURIComponent(raw) } };
  assert.equal(readMaxInitData(), raw);
  g.window = { location: { href: "https://example.test/app/#tgWebAppData=" + encodeURIComponent(raw) } };
  assert.equal(readMaxInitData(), "");
  delete (globalThis as any).window;
});
test("MAX links and start targets do not leave for Telegram", () => {
  assert.equal(registrationBotLink("apix_max_bot", "feed_42"), "https://max.ru/apix_max_bot?startapp=feed_42");
  assert.deepEqual(parseStartTarget("remix_42__ref_abcd"), { kind: "remix", value: "42" });
  assert.equal(parseStartTarget("feed_../42"), null);
});

test("MAX bot sections are exact allowlisted navigation hints", () => {
  for (const section of ["feed","trends","library","settings","studio","owner","pinterest"]) {
    assert.deepEqual(parseStartTarget("section_"+section),{kind:"section",value:section});
  }
  for(const bad of ["section_../owner","section_task_12","section_unknown","section_owner__ref_admin"])
    assert.equal(parseStartTarget(bad),null);
});

test("MAX native feed viewing hint accepts only an exact positive safe id", () => {
  assert.deepEqual(parseStartTarget("feedview_42"),{kind:"feedview",value:"42"});
  assert.deepEqual(parseStartTarget("trendview_42"),{kind:"trendview",value:"42"});
  for(const bad of ["feedview_0","feedview_42__ref_x","feedview_foo","feedview_9007199254740992"])assert.equal(parseStartTarget(bad),null);
});
