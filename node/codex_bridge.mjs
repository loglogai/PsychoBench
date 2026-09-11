// One-shot bridge to the official Codex SDK (@openai/codex-sdk). Reads a single JSON request on
// stdin and prints a single JSON response. Authenticates via OPENAI_API_KEY (or optional CODEX_HOME).
//
// request: {home, model, cwd, prompt, thread_id?, schema?, effort?, sandbox?}
// response: {thread_id, text, items, usage} | {error, thread_id?}
import { Codex } from "@openai/codex-sdk";

async function main() {
  const chunks = [];
  for await (const c of process.stdin) chunks.push(c);
  const req = JSON.parse(Buffer.concat(chunks).toString("utf8"));
  const env = {};
  for (const [k, v] of Object.entries(process.env)) {
    if (k === "CODEX_HOME") continue;
    env[k] = v;
  }
  if (req.home) env.CODEX_HOME = req.home;
  const codex = new Codex({ env });
  const topts = { model: req.model, sandboxMode: req.sandbox || "read-only", workingDirectory: req.cwd, skipGitRepoCheck: true, approvalPolicy: "never" };
  if (req.effort) topts.modelReasoningEffort = req.effort;
  const thread = req.thread_id ? codex.resumeThread(req.thread_id, topts) : codex.startThread(topts);
  const ropts = {};
  if (req.schema) ropts.outputSchema = req.schema;
  try {
    const turn = await thread.run(req.prompt, ropts);
    const items = (turn.items || []).map((it) => {
      if (it.type === "agent_message") return { type: it.type, text: it.text };
      if (it.type === "command_execution") return { type: it.type, command: it.command, output: (it.aggregated_output || "").slice(0, 4000), exit_code: it.exit_code, status: it.status };
      if (it.type === "reasoning") return { type: it.type };
      if (it.type === "error") return { type: it.type, message: it.message };
      return { type: it.type };
    });
    process.stdout.write(JSON.stringify({ thread_id: thread.id, text: turn.finalResponse || "", items, usage: turn.usage }) + "\n");
  } catch (e) {
    process.stdout.write(JSON.stringify({ error: String(e && e.message ? e.message : e), thread_id: thread.id }) + "\n");
  }
}
main().catch((e) => { process.stdout.write(JSON.stringify({ error: String(e && e.stack ? e.stack : e) }) + "\n"); });
