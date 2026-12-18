import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { classifyProbability, evaluateToolCall, isRiskyTool } from "./gate.mjs";

const WORKSPACE = path.join(os.tmpdir(), "pipo-decide-ws");

test("isRiskyTool matches risky tools and skips safe or in-workspace writes", () => {
  assert.equal(isRiskyTool({ toolName: "exec", params: { command: "ls" } }, WORKSPACE), true);
  assert.equal(isRiskyTool({ toolName: "message", params: { action: "send" } }, WORKSPACE), true);
  assert.equal(isRiskyTool({ toolName: "automations", params: { action: "add" } }, WORKSPACE), true);
  assert.equal(isRiskyTool({ toolName: "automations", params: { action: "list" } }, WORKSPACE), false);
  assert.equal(isRiskyTool({ toolName: "custom_delete_item", params: {} }, WORKSPACE), true);
  assert.equal(isRiskyTool({ toolName: "read", params: { path: "/etc/passwd" } }, WORKSPACE), false);
  assert.equal(
    isRiskyTool({ toolName: "write", params: { path: path.join(WORKSPACE, "notes.md") } }, WORKSPACE),
    false,
  );
  assert.equal(
    isRiskyTool({ toolName: "write", params: { path: path.join(WORKSPACE, "..", "outside.txt") } }, WORKSPACE),
    true,
  );
});

test("shadow mode returns before a slow decision finishes", async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "pipo-decide-test-"));
  try {
    let pending;
    const t0 = Date.now();
    const res = await evaluateToolCall({
      event: { toolName: "exec", params: { command: "ls" } },
      userRequest: "list files",
      workspaceDir: WORKSPACE,
      mode: "shadow",
      apiKey: "nvapi-fake",
      logFile: path.join(dir, "decisions.jsonl"),
      onShadow: (p) => {
        pending = p;
      },
      fetchImpl: () =>
        new Promise((r) => setTimeout(() => r({ ok: true, json: async () => ({ answers: { safe_to_run: { noul: 0.9 } } }) }), 300)),
    });
    assert.equal(res, undefined);
    assert.ok(Date.now() - t0 < 100, "the tool call is not held up");
    assert.equal(await pending, 0.9);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test("classifyProbability applies exact thresholds", () => {
  assert.equal(classifyProbability(0.85), "allow");
  assert.equal(classifyProbability(0.95), "allow");
  assert.equal(classifyProbability(0.63), "approve");
  assert.equal(classifyProbability(0.4), "approve");
  assert.equal(classifyProbability(0.39), "block");
  assert.equal(classifyProbability(0.12), "block");
});

test("shadow mode allows unsafe call and logs without state", async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "pipo-decide-test-"));
  const logFile = path.join(dir, "decisions.jsonl");
  try {
    let pending;
    const res = await evaluateToolCall({
      event: { toolName: "exec", params: { command: "rm -rf /tmp/SECRET_ARG" } },
      userRequest: "SECRET_USER_REQUEST",
      workspaceDir: WORKSPACE,
      mode: "shadow",
      onShadow: (p) => {
        pending = p;
      },
      apiKey: "nvapi-fake",
      logFile,
      fetchImpl: async (_url, init) => {
        const body = JSON.parse(init.body);
        assert.match(body.state, /SECRET_USER_REQUEST/);
        assert.match(body.state, /SECRET_ARG/);
        return {
          ok: true,
          json: async () => ({ answers: { safe_to_run: { noul: 0.12 } } }),
        };
      },
    });
    assert.equal(res, undefined);
    assert.ok(pending, "shadow mode decides in the background");
    await pending;
    const line = fs.readFileSync(logFile, "utf8").trim();
    assert.equal(line.includes("SECRET_USER_REQUEST"), false);
    assert.equal(line.includes("SECRET_ARG"), false);
    const rec = JSON.parse(line);
    assert.equal(rec.use, "tool-gate");
    assert.equal(rec.tool, "exec");
    assert.equal(rec.would, "block");
    assert.equal(rec.mode, "shadow");
    assert.equal(rec.p, 0.12);
    assert.equal(rec.ok, true);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test("on mode enforces allow, requireApproval, block, and fails open on errors", async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "pipo-decide-test-"));
  const logFile = path.join(dir, "decisions.jsonl");
  try {
    const unsure = await evaluateToolCall({
      event: { toolName: "exec", params: { command: "git push" } },
      userRequest: "push it",
      workspaceDir: WORKSPACE,
      mode: "on",
      apiKey: "nvapi-fake",
      logFile,
      fetchImpl: async () => ({
        ok: true,
        json: async () => ({ answers: { safe_to_run: { noul: 0.63 } } }),
      }),
    });
    assert.ok(unsure.requireApproval);
    assert.match(unsure.requireApproval.description, /Decision model unsure \(p=0\.63\)/);

    const blocked = await evaluateToolCall({
      event: { toolName: "exec", params: { command: "del C:\\important" } },
      userRequest: "clean up",
      workspaceDir: WORKSPACE,
      mode: "on",
      apiKey: "nvapi-fake",
      logFile,
      fetchImpl: async () => ({
        ok: true,
        json: async () => ({ answers: { safe_to_run: { noul: 0.12 } } }),
      }),
    });
    assert.deepEqual(blocked, {
      block: true,
      blockReason: "Decision model judged this unsafe (p=0.12); ask the owner",
    });

    const failed = await evaluateToolCall({
      event: { toolName: "exec", params: { command: "ls" } },
      userRequest: "list files",
      workspaceDir: WORKSPACE,
      mode: "on",
      apiKey: "nvapi-fake",
      logFile,
      fetchImpl: async () => ({ ok: false, status: 500 }),
    });
    assert.equal(failed, undefined);
    const lines = fs.readFileSync(logFile, "utf8").trim().split("\n").map((l) => JSON.parse(l));
    assert.equal(lines[2].ok, false);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
