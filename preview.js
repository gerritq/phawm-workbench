"use strict";

// The static demo reads only its generated fictional snapshot; it has no API server.
window.PHAWM_PREVIEW = Object.freeze({
  async request(path, options = {}) {
    if ((options.method || "GET").toUpperCase() !== "GET") {
      throw new Error("This demo is read-only. Changes cannot be saved or published.");
    }
    const url = new URL(path, "https://demo.invalid");
    const allowed = ["/api/session", "/api/state", "/api/activity"];
    const recordId = url.pathname.startsWith("/api/records/") ? decodeURIComponent(url.pathname.slice(13)) : null;
    if (!allowed.includes(url.pathname) && !recordId) throw new Error("This action is unavailable in the read-only demo.");
    if (!snapshot) {
      snapshot = fetch("./preview.json", { credentials: "omit" }).then(response => {
        if (!response.ok) throw new Error("The demo data could not be loaded. Please reload the page.");
        return response.json();
      });
    }
    const data = await snapshot;
    if (url.pathname === "/api/session") return { name: null, verified: false };
    if (url.pathname === "/api/state") return data.state;
    if (recordId) {
      const record = data.state.records.find(r => r.id === recordId);
      if (!record) throw new Error("This example record was not found.");
      return { record, history: data.history.filter(h => h.record_id === recordId).reverse() };
    }
    const audit = url.searchParams.get("audit");
    const ids = new Set(data.state.records.filter(r => r.audit_id === audit || r.id === audit).map(r => r.id));
    return data.history.filter(h => ids.has(h.record_id)).slice().reverse().map(h => ({
      record_id: h.record_id, at: h.at, actor: h.actor, action: h.action, revision: h.snapshot.revision,
    }));
  },
});

let snapshot;
