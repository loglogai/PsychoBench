// JSON-lines stepper for a compiled ink story.
// stdin:  {"op":"start"} | {"op":"choose","index":N} | {"op":"vars","names":[...]}
// stdout: {"text":..., "choices":[...], "ended":bool, "vars":{...}}
const { Story } = require("inkjs");
const fs = require("fs");
const readline = require("readline");
const raw = fs.readFileSync(process.argv[2], "utf8").replace(/^﻿/, "");
const story = new Story(JSON.parse(raw));
const watch = (process.argv[3] || "").split(",").filter(Boolean);
function flush() { let t = ""; while (story.canContinue) t += story.Continue(); return t; }
function vars() { const o = {}; for (const v of watch) { try { o[v] = story.variablesState[v]; } catch (e) { o[v] = null; } } return o; }
function state(text) {
  const choices = story.currentChoices.map((c) => c.text);
  return { text, choices, ended: choices.length === 0 && !story.canContinue, vars: vars() };
}
const rl = readline.createInterface({ input: process.stdin });
rl.on("line", (line) => {
  if (!line.trim()) return;
  let msg; try { msg = JSON.parse(line); } catch (e) { console.log(JSON.stringify({ error: "bad json" })); return; }
  try {
    if (msg.op === "start") console.log(JSON.stringify(state(flush())));
    else if (msg.op === "choose") { story.ChooseChoiceIndex(msg.index); console.log(JSON.stringify(state(flush()))); }
    else if (msg.op === "vars") console.log(JSON.stringify({ vars: vars() }));
    else console.log(JSON.stringify({ error: "unknown op" }));
  } catch (e) { console.log(JSON.stringify({ error: String(e && e.message || e) })); }
});
