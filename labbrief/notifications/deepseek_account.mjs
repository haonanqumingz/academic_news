// One text request using the locally installed DeepSeek Harness account provider.
// No agent loop, project configuration, tool plugins or saved conversations.
import { createRequire } from "node:module";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { readFileSync } from "node:fs";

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
      ["dsh-llm-deepseek-account", { reasoningEffort: "off", maxTokens: 8192 }],
    ]) {
      const plugin = await load(name);
      await ctx.plugin(plugin.default ?? plugin, config);
    }
    const stream = ctx.llm.stream({
      provider: "deepseek-account", model: "deepseek-flash", reasoningEffort: "off",
      system, messages: [{ role: "user", content: [{ type: "text", text: content }] }],
      tools: [], maxTokens: 8192, signal: AbortSignal.timeout(110000),
    });
    let text = "", complete = false;
    for await (const chunk of stream) {
      if (chunk.type === "text-delta") text += chunk.text;
      if (chunk.type === "finish") complete = chunk.reason.kind === "stop";
    }
    if (!complete || !text.trim()) throw new Error("Incomplete response");
    return text;
  } finally {
    await ctx.fiber.dispose();
  }
}

translate().then(text => process.stdout.write(text)).catch(() => { process.exitCode = 1; });
