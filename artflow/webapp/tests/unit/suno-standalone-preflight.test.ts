import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const script = readFileSync(new URL("../../../landing/js/generation-parity.js", import.meta.url), "utf8");

function studio(options: { credits?: number; currentPrice?: number; style?: string; title?: string } = {}) {
  const calls: Array<{ path: string; body: Record<string, unknown> | null }> = [];
  const fields: Record<string, string> = { title: options.title ?? "", style: options.style ?? "" };
  const ctx = {
    FormData,
    state: { generationKind: "music" },
    window: { addEventListener() {} },
    document: {
      addEventListener() {},
      querySelector: () => ({ querySelector: (selector: string) => {
        const name = selector.match(/name='([^']+)'/)?.[1] ?? "";
        return { value: fields[name] ?? "" };
      } }),
    },
    currentRequestModel: () => ({ key: "suno/v5.5", credits: 20 }),
    request: async (path: string, opt?: { body?: string }) => {
      calls.push({ path, body: opt?.body ? JSON.parse(opt.body) : null });
      if (path === "/me") return { credits: options.credits ?? 25 };
      if (path === "/models/music") return [{ key: "suno/v5.5", credits: options.currentPrice ?? 20 }];
      return { id: 1 };
    },
  };
  vm.runInNewContext(script, ctx);
  const generate = (prompt: string) => ctx.request("/generate/music", { body: JSON.stringify({ prompt }) });
  return { calls, generate };
}

test("standalone rejects 501 effective simple characters before network", async () => {
  const client = studio();
  await assert.rejects(client.generate("x".repeat(501)), /500/);
  assert.deepEqual(client.calls, []);
});

test("standalone checks the live wallet before generation and reports shortfall", async () => {
  const client = studio({ credits: 7.5 });
  await assert.rejects(client.generate("x"), /12[.,]5/);
  assert.equal(client.calls.filter(({ path }) => path === "/generate/music").length, 0);
});

test("standalone rejects a changed tariff before generation", async () => {
  const client = studio({ currentPrice: 21 });
  await assert.rejects(client.generate("x"), /стоимость/i);
  assert.equal(client.calls.filter(({ path }) => path === "/generate/music").length, 0);
});

test("standalone accepts 500 unicode code points and keeps selected model", async () => {
  const client = studio();
  await client.generate("🎵".repeat(500));
  assert.equal(client.calls.at(-1)?.body?.model, "suno/v5.5");
  assert.equal(client.calls.at(-1)?.body?.quoted_credits, 20);
});

test("standalone leaves valid custom prompts larger than 500 available", async () => {
  const client = studio({ style: "jazz", title: "Test" });
  await client.generate("x".repeat(501));
  assert.equal(client.calls.at(-1)?.body?.style, "jazz");
});
