// One text request using the locally installed DeepSeek Harness account provider.
// No agent loop, project configuration, tool plugins or saved conversations.
import { createRequire } from "node:module";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { readFileSync, writeFileSync } from "node:fs";
import { subscribe } from "node:diagnostics_channel";

// Never log URLs, request headers, provider errors or text from the stream.
const start = Date.now();
function mark(stage, status = 0) {
  writeFileSync(2, "LBDS " + stage + " " + (Date.now() - start) + " " + status + "\n");
}
subscribe("undici:request:create", ({ request }) => {
  if (request.method === "POST") mark("request");
});
subscribe("undici:request:headers", ({ request, response }) => {
  mark(request.method === "POST" ? "response" : "catalog", response.statusCode);
});

// A pending stream read need not wake on abort. Bound the whole worker as well.
const total = 110000;
const deadline = setTimeout(() => {
  mark("deadline");
  process.exit(1);
}, total);
let settled = false;
function settle(ok) {
  if (settled) return;
  settled = true;
  clearTimeout(deadline);
  process.exitCode = ok ? 0 : 1;
  // Give the iterator and Harness a chance to dispose, even with a stale socket.
  setTimeout(() => process.exit(process.exitCode), 1500).unref();
}

async function translate() {
  const { system, content } = JSON.parse(readFileSync(0, "utf8"));
  const locate = createRequire(join(process.env.APPDATA, "npm", "node_modules", "@deepseek-ai", "dsh", "package.json"));
  const load = name => import(pathToFileURL(locate.resolve("@deepseek-ai/" + name)).href);
  const { Context } = await load("cordis");
  const ctx = new Context();
  try {
    for (const [name, config = {}] of [
      ["dsh-credentials-local", { watch: false }],
      ["dsh-authorization"],
      ["dsh-deepseek-account"],
      ["dsh-llm"],
      ["dsh-llm-deepseek-account", { reasoningEffort: "off", maxTokens: 8192, streamIdleTimeoutMs: 60000 }],
    ]) {
      const plugin = await load(name);
      await ctx.plugin(plugin.default ?? plugin, config);
    }
    mark("loaded");
    const stream = ctx.llm.stream({
      provider: "deepseek-account", model: "deepseek-flash", reasoningEffort: "off",
      system, messages: [{ role: "user", content: [{ type: "text", text: content }] }],
      tools: [], maxTokens: 8192, signal: AbortSignal.timeout(total),
    });
    let text = "";
    for await (const chunk of stream) {
      if (chunk.type === "text-delta") {
        if (!text) mark("first-text");
        text += chunk.text;
      }
      if (chunk.type !== "finish") continue;
      if (chunk.reason.kind !== "stop" || !text.trim()) {
        mark(chunk.reason.kind === "max-tokens" ? "truncated" : "incomplete");
        settle(false);
        return;
      }
      // Harness emits stop only after message_stop and closure of all blocks.
      // Commit before iterator.return() or dispose() can stall.
      writeFileSync(1, text);
      settle(true);
      mark("complete");
      return;
    }
    mark("incomplete");
  } finally {
    settle(false);
    await ctx.fiber.dispose();
    mark("closed");
  }
}

translate().catch(() => settle(false));
