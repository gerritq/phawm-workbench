"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

async function check() {
  const calls = [];
  const record = { id: "example", audit_id: "audit", data: { synthetic: true } };
  const data = {
    state: { records: [record] },
    history: [{ record_id: "example", actor: "Fictional example", action: "created", snapshot: { revision: 1 } }],
  };
  const context = { window: {}, URL, fetch: async (url, options) => {
    calls.push({ url, options });
    return { ok: true, json: async () => data };
  } };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../static/preview.js"), "utf8"), context);
  const api = context.window.PHAWM_PREVIEW;
  for (const method of ["POST", "patch", "DELETE", "PUT"]) {
    await assert.rejects(api.request("/api/wikibase/push", { method }), /read-only/);
  }
  await assert.rejects(api.request("/api/wikibase/status"), /unavailable/);
  assert.equal(calls.length, 0, "Blocked operations must not reach the network");
  assert.equal((await api.request("/api/session")).name, null);
  assert.equal((await api.request("/api/state")).records[0].id, "example");
  const result = await api.request("/api/records/example");
  assert.equal(result.record.id, "example");
  assert.equal(result.history[0].snapshot.revision, 1);
  assert.equal((await api.request("/api/activity?audit=audit"))[0].revision, 1);
  await assert.rejects(api.request("/api/records/missing"), /not found/);
  assert.equal(calls.length, 1, "All browsing reads use one cached snapshot");
  assert.equal(calls[0].url, "./preview.json");
  assert.equal(calls[0].options.credentials, "omit");
  console.log("Read-only preview checks passed: writes blocked, snapshot-only reads, history available.");
}

check().catch(error => { console.error(error); process.exitCode = 1; });
