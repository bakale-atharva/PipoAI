import os from "node:os";
import path from "node:path";
import { definePluginEntry } from "openclaw/plugin-sdk/plugin-entry";
import { evaluateToolCall, isRiskyTool } from "./gate.mjs";

const TURN_TTL_MS = 30 * 60 * 1000;
const MAX_TURNS = 200;

function extractPromptFallback(prompt) {
  if (typeof prompt !== "string") return "";
  return prompt.slice(-1500);
}

export default definePluginEntry({
  id: "pipo-decide",
  name: "Pipo Decide",
  description: "Nemotron 3.5 Decision safety gate for risky tool calls.",
  register(api) {
    const turns = new Map();
    const seenTools = new Set();

    function pruneTurns() {
      const now = Date.now();
      for (const [k, v] of turns) {
        if (now - v.updatedAt > TURN_TTL_MS || turns.size > MAX_TURNS) {
          turns.delete(k);
        }
      }
    }

    function recordTurn(ctx, userRequest, workspaceDir) {
      pruneTurns();
      const entry = {
        userRequest: String(userRequest || "").slice(0, 1500),
        workspaceDir: workspaceDir || api.config?.agents?.defaults?.workspace || path.join(os.homedir(), ".openclaw", "workspace"),
        updatedAt: Date.now(),
      };
      if (ctx?.runId) turns.set(`run:${ctx.runId}`, entry);
      if (ctx?.sessionKey) turns.set(`session:${ctx.sessionKey}`, entry);
      if (ctx?.agentId) turns.set(`agent:${ctx.agentId}`, entry);
    }

    function lookupTurn(event, ctx) {
      const keys = [
        event?.runId ? `run:${event.runId}` : null,
        ctx?.runId ? `run:${ctx.runId}` : null,
        ctx?.sessionKey ? `session:${ctx.sessionKey}` : null,
        ctx?.agentId ? `agent:${ctx.agentId}` : null,
      ].filter(Boolean);
      for (const k of keys) {
        const hit = turns.get(k);
        if (hit) return hit;
      }
      return {
        userRequest: "",
        workspaceDir: api.config?.agents?.defaults?.workspace || path.join(os.homedir(), ".openclaw", "workspace"),
      };
    }

    api.on("before_prompt_build", (event, ctx) => {
      const reqText =
        typeof event.currentUserMessage === "string"
          ? event.currentUserMessage
          : extractPromptFallback(event.prompt);
      recordTurn(ctx, reqText, ctx?.workspaceDir);
    });

    api.on("before_agent_run", (event, ctx) => {
      if (ctx?.runId && turns.has(`run:${ctx.runId}`)) return;
      recordTurn(ctx, extractPromptFallback(event.prompt), ctx?.workspaceDir);
    });

    api.on(
      "before_tool_call",
      async (event, ctx) => {
        const turn = lookupTurn(event, ctx);
        const toolName = String(event?.toolName || "");
        if (toolName && !seenTools.has(toolName)) {
          seenTools.add(toolName);
          const risky = isRiskyTool(event, turn.workspaceDir);
          api.logger.info?.(`pipo-decide: observed tool '${toolName}' (risky=${risky})`);
        }
        return evaluateToolCall({
          event,
          userRequest: turn.userRequest,
          workspaceDir: turn.workspaceDir,
          abortSignal: ctx?.abortSignal,
        });
      },
      { timeoutMs: 3000 },
    );
  },
});
