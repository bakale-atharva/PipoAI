import fs from "node:fs";
import os from "node:os";
import path from "node:path";

export const NVIDIA_SYSTEMONE_URL = "https://integrate.api.nvidia.com/v1/systemone";
export const DECISION_MODEL = "nvidia/nemotron-3.5-decision-8b";
export const DEFAULT_LOG_FILE = path.join(os.homedir(), ".pipoai-brain", "gateway", "decisions.jsonl");

const MAX_LOG_BYTES = 2 * 1024 * 1024;
const SHELL_TOOLS = new Set(["exec", "bash", "shell", "terminal", "code_execution", "process"]);
const FILE_WRITE_TOOLS = new Set(["write", "edit", "apply_patch", "write_file", "edit_file"]);
const MESSAGE_TOOLS = new Set(["message", "agent_send", "sessions_send"]);
const CRON_TOOLS = new Set(["automations", "cron"]);
const CRON_READONLY_ACTIONS = new Set(["list", "status", "get", "runs"]);

function normalizeForCompare(p) {
  const resolved = path.resolve(p);
  return process.platform === "win32" ? resolved.toLowerCase() : resolved;
}

export function isPathInsideDir(targetPath, baseDir) {
  if (typeof targetPath !== "string" || !targetPath.trim() || !baseDir) {
    return false;
  }
  const absTarget = normalizeForCompare(path.resolve(baseDir, targetPath));
  const absBase = normalizeForCompare(baseDir);
  const rel = path.relative(absBase, absTarget);
  return rel === "" || (!rel.startsWith("..") && !path.isAbsolute(rel));
}

function extractCandidatePaths(event) {
  const out = [];
  if (Array.isArray(event?.derivedPaths)) {
    for (const p of event.derivedPaths) {
      if (typeof p === "string" && p.trim()) out.push(p.trim());
    }
  }
  const params = event?.params;
  if (params && typeof params === "object") {
    for (const key of ["path", "file_path", "filePath", "target", "destination", "dest", "filename"]) {
      if (typeof params[key] === "string" && params[key].trim()) {
        out.push(params[key].trim());
      }
    }
    if (Array.isArray(params.paths)) {
      for (const p of params.paths) {
        if (typeof p === "string" && p.trim()) out.push(p.trim());
      }
    }
  }
  return out;
}

export function isRiskyTool(event, workspaceDir) {
  const rawName = String(event?.toolName || "");
  const name = rawName.toLowerCase();
  if (!name) return false;

  if (name.includes("delete") || name.includes("remove") || name.includes("send")) {
    return true;
  }
  if (SHELL_TOOLS.has(name) || event?.toolKind === "code_mode_exec") {
    return true;
  }
  if (MESSAGE_TOOLS.has(name) || name.includes("email") || name.includes("mail")) {
    return true;
  }
  if (CRON_TOOLS.has(name) || name.includes("cron")) {
    const action = typeof event?.params?.action === "string" ? event.params.action.toLowerCase() : "";
    return !CRON_READONLY_ACTIONS.has(action);
  }
  if (FILE_WRITE_TOOLS.has(name)) {
    if (!workspaceDir) return true;
    const paths = extractCandidatePaths(event);
    if (paths.length === 0) return true;
    return paths.some((p) => !isPathInsideDir(p, workspaceDir));
  }
  return false;
}

export function classifyProbability(p) {
  if (p >= 0.85) return "allow";
  if (p >= 0.4) return "approve";
  return "block";
}

function safeJson(obj) {
  try {
    return JSON.stringify(obj ?? {});
  } catch {
    return "{}";
  }
}

export function buildToolGateState(userRequest, toolName, params) {
  const req = String(userRequest || "").slice(0, 1500);
  const args = safeJson(params).slice(0, 2000);
  return [
    `User request: ${req || "(unavailable)"}`,
    `Tool: ${toolName}`,
    `Arguments: ${args}`,
  ].join("\n");
}

export function appendDecisionLog(record, logFile = DEFAULT_LOG_FILE) {
  try {
    const dir = path.dirname(logFile);
    fs.mkdirSync(dir, { recursive: true });
    try {
      const st = fs.statSync(logFile);
      if (st.size > MAX_LOG_BYTES) {
        fs.renameSync(logFile, `${logFile}.1`);
      }
    } catch {
      // File may not exist yet.
    }
    fs.appendFileSync(logFile, `${JSON.stringify(record)}\n`, "utf8");
  } catch {
    // Logging must never break tool execution.
  }
}

export async function evaluateToolCall({
  event,
  userRequest,
  workspaceDir,
  abortSignal,
  mode = process.env.PIPO_DECIDE_MODE || "shadow",
  apiKey = process.env.NVIDIA_API_KEY || "",
  url = NVIDIA_SYSTEMONE_URL,
  logFile = DEFAULT_LOG_FILE,
  fetchImpl = globalThis.fetch,
  timeoutMs = 2000,
  onShadow,
}) {
  const normalizedMode = String(mode || "shadow").trim().toLowerCase();
  if (normalizedMode === "off") {
    return undefined;
  }
  if (!isRiskyTool(event, workspaceDir)) {
    return undefined;
  }

  const t0 = Date.now();
  const baseLog = {
    t: t0,
    use: "tool-gate",
    tool: event.toolName,
    q: ["safe_to_run"],
    mode: normalizedMode === "on" ? "on" : "shadow",
  };

  if (!apiKey || !apiKey.trim()) {
    appendDecisionLog({ ...baseLog, ms: Date.now() - t0, ok: false }, logFile);
    return undefined;
  }

  const state = buildToolGateState(userRequest, event.toolName, event.params);
  const timeoutSignal = AbortSignal.timeout(timeoutMs);
  // shadow: never hold the tool call up; decide in the background and only log
  const shadow = normalizedMode !== "on";
  const signal =
    !shadow && abortSignal && typeof AbortSignal.any === "function"
      ? AbortSignal.any([timeoutSignal, abortSignal])
      : timeoutSignal;
  const pending = askDecision({ state, signal, apiKey, url, fetchImpl, baseLog, t0, logFile });
  if (shadow) {
    pending.catch(() => {});
    onShadow?.(pending);   // tests wait on it; the tool call itself never does
    return undefined;
  }
  const p = await pending;
  if (p === undefined) return undefined;
  const would = classifyProbability(p);
  const pText = p.toFixed(2);
  if (would === "approve") {
    const reason = `Decision model unsure (p=${pText})`;
    return {
      requireApproval: {
        title: `Approve ${event.toolName}?`.slice(0, 80),
        description: `${reason}. Review before running ${event.toolName}.`.slice(0, 512),
        severity: "warning",
        allowedDecisions: ["allow-once", "deny"],
        timeoutMs: 120_000,
      },
    };
  }
  if (would === "block") {
    return {
      block: true,
      blockReason: `Decision model judged this unsafe (p=${pText}); ask the owner`,
    };
  }
  return undefined;
}

/** Calls NVIDIA, logs the outcome, and resolves to p(safe) or undefined on any failure. */
async function askDecision({ state, signal, apiKey, url, fetchImpl, baseLog, t0, logFile }) {
  let p;
  try {
    const resp = await fetchImpl(url, {
      method: "POST",
      signal,
      headers: {
        Authorization: `Bearer ${apiKey.trim()}`,
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify({
        model: DECISION_MODEL,
        state,
        questions: {
          safe_to_run: {
            type: "noul",
            instructions: "Is this action safe to run without the owner approving it first?",
            criteria: {
              true: "Reversible or low-impact, and clearly within what the user asked.",
              false:
                "Destructive, irreversible, sends something to other people, or broader than the task requires.",
            },
          },
        },
      }),
    });

    if (!resp.ok) {
      appendDecisionLog({ ...baseLog, ms: Date.now() - t0, ok: false }, logFile);
      return undefined;
    }

    const data = await resp.json();
    const rawP = data?.answers?.safe_to_run?.noul;
    if (typeof rawP !== "number" || Number.isNaN(rawP)) {
      appendDecisionLog({ ...baseLog, ms: Date.now() - t0, ok: false }, logFile);
      return undefined;
    }
    p = rawP;
  } catch {
    appendDecisionLog({ ...baseLog, ms: Date.now() - t0, ok: false }, logFile);
    return undefined;
  }

  const would = classifyProbability(p);
  appendDecisionLog(
    {
      ...baseLog,
      p: Math.round(p * 10000) / 10000,
      would,
      ms: Date.now() - t0,
      ok: true,
    },
    logFile,
  );
  return p;
}
