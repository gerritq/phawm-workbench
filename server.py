#!/usr/bin/env python3
"""Local, dependency-free pilot. No Wikimedia identity or remote writes are implied."""

import argparse
import base64
import csv
import hashlib
import html
import io
import json
import mimetypes
from pathlib import Path
import secrets
import sqlite3
import threading
from datetime import datetime, timezone
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
import uuid
import zipfile

from semantic import audit_graph, jsonld, ontology_graph, turtle
from wikibase import ORIGIN, ATTACHMENT_FIELDS, WikibaseError, WikibaseSync, validate_attachment


ROOT = Path(__file__).resolve().parent
SCHEMA = json.loads((ROOT / "schema.json").read_text())
MAX_BODY = 8 * 1024 * 1024
MAX_FILE = 5 * 1024 * 1024
LINKS = {
    "request_id": "request", "evaluation_ids": "evaluation",
    "tool_id": "tool", "observation_id": "observation", "observation_ids": "observation",
    "effect_id": "effect", "effect_ids": "effect", "evidence_ids": "evidence",
    "thread_id": "thread", "thread_ids": "thread", "finding_ids": "finding",
    "criterion_id": "criterion", "recommendation_id": "recommendation", "reply_to": "comment",
}
FIELDS = {
    "title", "description", "synthetic", "url", "version", "maintainer", "tool_id", "status",
    "project", "language", "community", "policies", "workflow", "topic", "affected_groups",
    "observation_id", "observation_ids", "occurrence", "valence", "likelihood", "magnitude",
    "evidence_type", "content", "file_id", "source_version", "captured_at", "claim_id",
    "thread_id", "thread_ids", "reply_to", "stance", "effect_id", "effect_ids", "criterion_id",
    "metric_type", "threshold", "method", "result", "evidence_ids", "uncertainty", "dissent",
    "finding_ids", "target", "recommendation_id", "resulting_status", "target_id", "resolution",
}
FIELDS.update(ATTACHMENT_FIELDS, LINKS)
LISTS = {"evaluation_ids", "observation_ids", "thread_ids", "evidence_ids", "finding_ids", "effect_ids"}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


class Invalid(ValueError):
    pass


class Conflict(Invalid):
    pass


class Store:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.directory / "workbench.sqlite3", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS records (
                id TEXT PRIMARY KEY, kind TEXT NOT NULL, audit_id TEXT,
                payload TEXT NOT NULL, revision INTEGER NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, created_by TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS history (
                sequence INTEGER PRIMARY KEY AUTOINCREMENT, record_id TEXT NOT NULL,
                at TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, snapshot TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS files (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, mime TEXT NOT NULL,
                content BLOB NOT NULL, sha256 TEXT NOT NULL, created_by TEXT NOT NULL, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS reports (
                id TEXT PRIMARY KEY, audit_id TEXT NOT NULL, created_at TEXT NOT NULL,
                created_by TEXT NOT NULL, snapshot TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, name TEXT NOT NULL);
        """)

    def record(self, row):
        if row is None:
            return None
        result = dict(row)
        result["data"] = json.loads(result.pop("payload"))
        return result

    def get(self, identifier):
        return self.record(self.db.execute("SELECT * FROM records WHERE id=?", (identifier,)).fetchone())

    def records(self):
        return [self.record(row) for row in self.db.execute("SELECT * FROM records ORDER BY created_at, id")]

    def validate(self, kind, audit_id, data, identifier=None, allow_archived=False):
        if kind not in SCHEMA["entities"]:
            raise Invalid("Unknown record type")
        if not isinstance(data, dict) or set(data) - FIELDS - {"moderation"}:
            raise Invalid("Unknown or invalid fields")
        for key, value in data.items():
            if key in LISTS:
                if not isinstance(value, list) or any(not isinstance(x, str) for x in value):
                    raise Invalid(f"{key} must be a list of record IDs")
            elif key in {"likelihood", "magnitude"}:
                if isinstance(value, bool) or not isinstance(value, (float, int)) or not 0 <= value <= 1:
                    raise Invalid(f"{key} must be between 0 and 1")
            elif key == "synthetic":
                if not isinstance(value, bool):
                    raise Invalid("synthetic must be true or false")
            elif not isinstance(value, str) or len(value) > 50000:
                raise Invalid(f"{key} must be text under 50,000 characters")
        for field in SCHEMA["entities"][kind]["required"]:
            value = data.get(field)
            if value is None or value == [] or (isinstance(value, str) and not value.strip()):
                raise Invalid(f"{field.replace('_', ' ')} is required")
        if len(data["title"]) > 240:
            raise Invalid("Title must be under 240 characters")
        if data.get("url") and urlparse(data["url"]).scheme not in {"http", "https"}:
            raise Invalid("Evidence and tool links must use http or https")
        if data.get("url") and not urlparse(data["url"]).netloc:
            raise Invalid("A complete URL is required")
        if kind == "tool":
            if audit_id:
                raise Invalid("Tools do not belong to an audit")
        elif kind == "audit":
            if audit_id:
                raise Invalid("Audits cannot be nested")
        else:
            audit = self.get(audit_id)
            if not audit or audit["kind"] != "audit":
                raise Invalid("A valid audit is required")
            if audit["data"]["status"] == "Archived" and not allow_archived:
                raise Invalid("Reopen the archived audit before contributing")
        for field, expected in LINKS.items():
            values = data.get(field, []) if field in LISTS else [data[field]] if data.get(field) else []
            for target_id in values:
                target = self.get(target_id)
                if not target or target["kind"] != expected:
                    raise Invalid(f"Invalid {field.replace('_', ' ')}")
                if expected != "tool" and target["audit_id"] != audit_id:
                    raise Invalid("Linked records must belong to the same audit")
                if target["data"].get("moderation") == "hidden" and not allow_archived:
                    raise Invalid("Hidden content cannot support a new contribution")
        if data.get("reply_to"):
            reply = self.get(data["reply_to"])
            if reply["data"]["thread_id"] != data["thread_id"]:
                raise Invalid("A reply must belong to this discussion thread")
            visited = {identifier} if identifier else set()
            while reply:
                if reply["id"] in visited:
                    raise Invalid("Reply relationships cannot contain a cycle")
                visited.add(reply["id"])
                reply = self.get(reply["data"].get("reply_to"))
        if kind in {"audit", "recommendation"} and data["status"] not in SCHEMA["entities"][kind]["statuses"]:
            raise Invalid("Invalid status")
        if kind == "audit" and data["status"] == "Active":
            for other in self.records():
                if other["kind"] == "audit" and other["id"] != identifier and other["data"].get("tool_id") == data["tool_id"] and other["data"].get("status") == "Active":
                    raise Invalid("This tool already has an active audit; contribute there or create a Tool record for a new version")
        if kind == "effect":
            if data["occurrence"] not in {"Actual", "Potential"} or data["valence"] not in {"Helpful", "Harmful"}:
                raise Invalid("Choose whether the effect is actual/potential and helpful/harmful")
        if kind == "evidence":
            if data["evidence_type"] not in {"URL", "Reference", "Screenshot", "Diff", "Tool output", "Policy", "Document", "Note"}:
                raise Invalid("Invalid evidence type")
            if not any(data.get(k) for k in {"url", "content", "file_id"}):
                raise Invalid("Evidence requires a link, text, or an uploaded file")
        if data.get("file_id") and not self.db.execute("SELECT 1 FROM files WHERE id=?", (data["file_id"],)).fetchone():
            raise Invalid("Uploaded evidence file was not found")
        validate_attachment(data)
        if kind == "criterion" and data["metric_type"] not in {"Qualitative", "Quantitative"}:
            raise Invalid("Invalid criterion type")
        if kind == "evaluation" and data.get("request_id") and not allow_archived:
            request = self.get(data["request_id"])
            criterion = self.get(data["criterion_id"])
            if criterion["data"].get("request_id") not in (None, "", request["id"]):
                raise Invalid("Choose a criterion from this request or a general criterion")
            if request["data"]["status"] == "Closed" and not identifier:
                raise Invalid("This request is closed")
        if kind == "evaluation" and data["result"] not in {"Meets criterion", "Does not meet", "Uncertain"}:
            raise Invalid("Invalid evaluation result")
        if kind == "request" and data["status"] not in SCHEMA["entities"]["request"]["statuses"]:
            raise Invalid("Choose Open or Closed")
        if kind in {"thread", "recommendation"}:
            sources = ["observation_ids", "evaluation_ids"]
            sources.append("request_id" if kind == "thread" else "finding_ids")
            if not any(data.get(field) for field in sources):
                raise Invalid("Select at least one source for this contribution")
        if kind == "finding":
            observations = set(data["observation_ids"])
            for evidence_id in data["evidence_ids"]:
                if self.get(evidence_id)["data"]["observation_id"] not in observations:
                    raise Invalid("Finding evidence must belong to one of its supporting observations")
        if kind == "response" and data["resulting_status"] not in SCHEMA["entities"]["recommendation"]["statuses"]:
            raise Invalid("Invalid resulting recommendation status")
        if kind == "flag":
            target = self.get(data["target_id"])
            if not target or (target["audit_id"] or target["id"]) != audit_id:
                raise Invalid("Invalid report target")
            if data["status"] not in {"Open", "Resolved"}:
                raise Invalid("Invalid report status")
        if data.get("moderation", "visible") not in {"visible", "hidden"}:
            raise Invalid("Invalid moderation state")

    def save(self, kind, audit_id, data, actor, identifier=None, revision=None, action="created"):
        with self.lock, self.db:
            return self._save(kind, audit_id, data, actor, identifier, revision, action)

    def _save(self, kind, audit_id, data, actor, identifier=None, revision=None, action="created"):
        original = self.get(identifier) if identifier else None
        if identifier and not original:
            raise Invalid("Record not found")
        if original and original["revision"] != revision:
            raise Conflict("Someone changed this record. Reload it before saving your changes.")
        if "moderation" in data and data.get("moderation") != (original or {}).get("data", {}).get("moderation", "visible") and action != "moderated":
            raise Invalid("Use the moderation action to hide or restore content")
        self.validate(kind, audit_id, data, identifier, allow_archived=action == "moderated")
        if original and kind == "evidence" and original["data"]["observation_id"] != data["observation_id"]:
            for finding in self.records():
                if finding["kind"] == "finding" and identifier in finding["data"].get("evidence_ids", []) and data["observation_id"] not in finding["data"]["observation_ids"]:
                    raise Invalid("This evidence supports a finding. Update that finding before moving the evidence to another observation.")
        if original and kind == "comment" and original["data"]["thread_id"] != data["thread_id"]:
            if any(r["kind"] == "comment" and r["data"].get("reply_to") == identifier for r in self.records()):
                raise Invalid("A comment with replies cannot be moved to another discussion")
        if kind == "response" and original and (original["data"]["resulting_status"] != data["resulting_status"] or original["data"]["recommendation_id"] != data["recommendation_id"]):
            raise Invalid("Add a new response to change the resulting status; earlier responses remain historical")
        stamp = now()
        identifier = identifier or f"{kind}-{uuid.uuid4().hex[:12]}"
        record = {"id": identifier, "kind": kind, "audit_id": audit_id, "data": data,
                  "revision": original["revision"] + 1 if original else 1,
                  "created_at": original["created_at"] if original else stamp,
                  "updated_at": stamp, "created_by": original["created_by"] if original else actor}
        self.db.execute("INSERT OR REPLACE INTO records VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (
            identifier, kind, audit_id, json.dumps(data), record["revision"], record["created_at"], stamp, record["created_by"]))
        self.db.execute("INSERT INTO history (record_id, at, actor, action, snapshot) VALUES (?, ?, ?, ?, ?)",
                        (identifier, stamp, actor, action, json.dumps(record)))
        if kind == "response" and not original:
            recommendation = self.get(data["recommendation_id"])
            updated = dict(recommendation["data"], status=data["resulting_status"])
            self._save("recommendation", audit_id, updated, actor, recommendation["id"], recommendation["revision"], "status changed by response")
        return record

    def history(self, identifier):
        return [dict(row) | {"snapshot": json.loads(row["snapshot"])} for row in self.db.execute(
            "SELECT * FROM history WHERE record_id=? ORDER BY sequence DESC", (identifier,))]

    def snapshot(self, audit_id):
        audit = self.get(audit_id)
        if not audit or audit["kind"] != "audit":
            raise Invalid("Audit not found")
        if audit["data"].get("moderation") == "hidden":
            raise Invalid("Restore the audit's visibility before generating a report")
        return [r for r in self.records() if (r["id"] in {audit_id, audit["data"]["tool_id"]} or r["audit_id"] == audit_id) and r["kind"] != "flag" and r["data"].get("moderation") != "hidden"]

    def create_report(self, audit_id, actor):
        with self.lock, self.db:
            report = {"id": "report-" + uuid.uuid4().hex[:12], "audit_id": audit_id, "created_at": now(),
                      "created_by": actor, "snapshot": self.snapshot(audit_id)}
            self.db.execute("INSERT INTO reports VALUES (?, ?, ?, ?, ?)", (
                report["id"], audit_id, report["created_at"], actor, json.dumps(report["snapshot"])))
            return report

    def export(self):
        with self.lock:
            history = [dict(r) | {"snapshot": json.loads(r["snapshot"])} for r in self.db.execute("SELECT * FROM history ORDER BY sequence")]
            files = [dict(r) | {"content": base64.b64encode(r["content"]).decode()} for r in self.db.execute("SELECT * FROM files")]
            reports = [dict(r) | {"snapshot": json.loads(r["snapshot"])} for r in self.db.execute("SELECT * FROM reports")]
            return {"format": "phawm-community-local", "schema_version": 1, "exported_at": now(), "schema": SCHEMA,
                    "records": self.records(), "history": history, "files": files, "reports": reports}

    def seed_examples(self):
        if self.records():
            return
        self.seed()
        example = {r["kind"]: r for r in self.records()}
        workspace = example["audit"]["id"]
        actor = "Fictional example"

        def add(kind, title, description, **data):
            parent = None if kind in {"tool", "audit"} else workspace
            return self.save(kind, parent, dict(data, title=title, description=description, synthetic=True), actor)["id"]

        request = add("request", "Can reviewers interpret an uncertain result?",
                      "Review an example and explain what information a contributor would need.", status="Open")
        for kind in ("criterion", "evaluation", "finding", "recommendation"):
            record = example[kind]
            links = {"request_id": request} if kind in ("criterion", "evaluation") else {"evaluation_ids": [example["evaluation"]["id"]]}
            self.save(kind, workspace, dict(record["data"], **links), actor, record["id"], record["revision"], "edited")
        add("thread", "What would count as a clear explanation?", "Compare the reasons behind the assessment.",
            request_id=request, evaluation_ids=[example["evaluation"]["id"]])
        tool = add("tool", "Label Lens", "A fictional AI assistant suggesting labels for Wikidata items.", version="Demo 1")
        workspace = add("audit", "Label suggestions", "Explore how suggestions handle ambiguous names.",
                        tool_id=tool, status="Active", project="Wikidata", language="English")
        observation = add("observation", "A name could refer to two places", "The suggested label lacks geographic context.")
        add("evidence", "Example label", "Invented suggestion", observation_id=observation, evidence_type="Note", content="Springfield")
        request = add("request", "Do suggestions distinguish similar names?", "Review how the tool handles ambiguity.", status="Open")
        criterion = add("criterion", "Distinguishable labels", "Check the geographic context.", request_id=request,
                        metric_type="Qualitative", threshold="A reviewer can distinguish both places.")
        add("evaluation", "Location context missing", "The example supplies no distinguishing detail.",
            request_id=request, criterion_id=criterion, result="Does not meet")

    def seed(self):
        if self.db.execute("SELECT COUNT(*) FROM records").fetchone()[0]:
            return
        actor = "Fictional example"
        def add(kind, data, audit=None):
            return self.save(kind, audit, dict(data, synthetic=True), actor)["id"]
        tool = add("tool", {"title": "ProVe", "description": "Provenance verification for Wikidata claims. Pilot tracks the latest main commit inspected on 1 December 2026; no ProVe execution is performed here.", "version": SCHEMA["sources"]["prove_commit"], "url": SCHEMA["sources"]["prove_repository"]})
        audit = add("audit", {"title": "ProVe evaluation", "description": "An open space for Wikidata users to document experiences, interpret evidence and suggest improvements. Starts with one fictional case for testing.", "tool_id": tool, "status": "Active", "project": "Wikidata", "language": "English", "community": "Wikidata contributors", "policies": "Wikidata:Verifiability", "workflow": "Reviewing references"})
        observation = add("observation", {"title": "A result needs more context before a reviewer can act", "description": "FICTIONAL TEST CASE: Imagine ProVe returning NOT ENOUGH INFO for a reference. A reviewer cannot tell whether the source was inaccessible or the retrieved passage was inconclusive. This example asserts no actual ProVe behaviour or defect.", "project": "Wikidata", "language": "English", "community": "Wikidata contributors", "workflow": "Reviewing references", "affected_groups": "Editors; patrollers", "uncertainty": "No real output has been tested."}, audit)
        evidence = add("evidence", {"title": "Invented output for the local pilot", "observation_id": observation, "evidence_type": "Tool output", "content": '{"synthetic": true, "result": "NOT ENOUGH INFO", "note": "Invented for interface testing; never returned by a running ProVe instance."}', "source_version": "Fictional output; evaluation links to inspected source commit"}, audit)
        effect = add("effect", {"title": "Additional reference checking", "description": "In this hypothetical situation, unclear result context could add checking work.", "observation_id": observation, "occurrence": "Potential", "valence": "Harmful", "likelihood": 0.5, "magnitude": 0.3, "affected_groups": "Wikidata reference reviewers"}, audit)
        thread = add("thread", {"title": "What would a reviewer need to know?", "description": "Discuss alternative explanations, useful context and evidence needed to investigate the fictional case.", "observation_ids": [observation]}, audit)
        add("comment", {"title": "An alternative interpretation", "description": "An inconclusive result could be appropriate. We would need the original reference, selected passage and processing details before judging this.", "thread_id": thread, "stance": "Alternative interpretation"}, audit)
        criterion = add("criterion", {"title": "Reviewers can explain an inconclusive result", "description": "Ask a reviewer to explain what the result means and what they would check next.", "metric_type": "Qualitative", "threshold": "Reviewer can distinguish missing evidence from a contradicted claim.", "method": "Human review of a result with its source context"}, audit)
        add("evaluation", {"title": "Needs a real example", "description": "A fictional output cannot establish whether this criterion is met in ProVe.", "effect_id": effect, "criterion_id": criterion, "result": "Uncertain", "evidence_ids": [evidence]}, audit)
        finding = add("finding", {"title": "Context is a question to investigate", "description": "The fictional case suggests a useful pilot question about how people interpret inconclusive results. It is not a finding about actual ProVe performance.", "observation_ids": [observation], "evidence_ids": [evidence], "thread_ids": [thread], "uncertainty": "Entirely synthetic; requires real participant evidence.", "dissent": "NOT ENOUGH INFO may already communicate the appropriate limitation."}, audit)
        recommendation = add("recommendation", {"title": "Review one real result with contributors", "description": "Use a real reference and output to investigate this question before proposing a product change.", "finding_ids": [finding], "status": "Proposed", "target": "Pilot facilitators"}, audit)
        add("response", {"title": "Example facilitator response", "description": "FICTIONAL: We will collect a real example during the pilot. This is not a statement from a developer or project team.", "recommendation_id": recommendation, "resulting_status": "Under consideration"}, audit)


def report_html(report):
    esc = html.escape
    records = report["snapshot"]
    by_id = {r["id"]: r for r in records}
    audit = by_id[report["audit_id"]]
    sections = []
    for kind in SCHEMA["entities"]:
        if kind in {"tool", "audit", "flag"}:
            continue
        cards = []
        for r in records:
            if r["kind"] != kind:
                continue
            details = []
            for key, value in r["data"].items():
                if key in {"title", "description", "moderation"} or value in ("", [], None):
                    continue
                if isinstance(value, list):
                    value = "; ".join(f'{by_id.get(v, {}).get("data", {}).get("title", v)} [{v}]' for v in value)
                elif key in LINKS:
                    value = f'{by_id.get(value, {}).get("data", {}).get("title", value)} [{value}]'
                details.append(f"<dt>{esc(key.replace('_', ' '))}</dt><dd dir='auto'>{esc(str(value))}</dd>")
            cards.append(f"<article><h3 dir='auto'>{esc(r['data']['title'])}</h3><p dir='auto'>{esc(r['data'].get('description', ''))}</p><dl>{''.join(details)}</dl><small>{esc(r['id'])}, revision {r['revision']}; {esc(r['created_by'])} (unverified local attribution)</small></article>")
        if cards:
            sections.append(f"<section><h2>{esc(kind.capitalize())}</h2>{''.join(cards)}</section>")
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="/report.css"><title>{esc(audit['data']['title'])} — evaluation snapshot</title><body><main><img class="report-logo" src="/phawm-logo.png" alt="PHAWM" width="1000" height="231"><p>PHAWM AI EVALUATION WORKBENCH · LOCAL PILOT</p><h1>{esc(audit['data']['title'])}</h1><p>Dated snapshot: {esc(report['created_at'])} · Generated by {esc(report['created_by'])} (unverified local participant)</p><aside>This report records participant interpretations. It does not represent a community decision. Fictional records are marked synthetic. Hidden content is omitted; snapshots created before moderation may still contain it.</aside><p>{esc(audit['data'].get('description', ''))}</p>{''.join(sections)}<footer>Snapshot {esc(report['id'])}. Later contributions do not change this report. Use your browser’s Print command to save a PDF.</footer></main></body></html>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "CommunityWorkbench/0.1"

    def log_message(self, fmt, *args):
        # Avoid logging evidence text, identity labels, or session credentials.
        if args and str(args[1] if len(args) > 1 else "") != "200":
            super().log_message(fmt, *args)

    @property
    def store(self):
        return self.server.store

    def send(self, status, body, mime="application/json; charset=utf-8", headers=None):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode() if mime.startswith("application/json") else body.encode()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def actor(self):
        jar = cookies.SimpleCookie()
        jar.load(self.headers.get("Cookie", ""))
        token = jar.get("workbench_session")
        row = self.store.db.execute("SELECT name FROM sessions WHERE token=?", (token.value if token else "",)).fetchone()
        return row[0] if row else None

    def handle_request(self, write=False):
        try:
            host = self.headers.get("Host", "")
            port = self.server.server_port
            allowed = {f"localhost:{port}", f"127.0.0.1:{port}"}
            if host not in allowed:
                return self.send(403, {"error": "This pilot accepts loopback requests only"})
            if write:
                if self.headers.get("Origin", f"http://{host}") not in {f"http://{x}" for x in allowed} or self.headers.get("X-Workbench-Request") != "1":
                    return self.send(403, {"error": "Request must originate in the local workbench"})
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 <= size <= MAX_BODY:
                    return self.send(413, {"error": "Request is too large"})
                body = json.loads(self.rfile.read(size) or b"{}")
                if not isinstance(body, dict):
                    raise Invalid("Expected a JSON object")
            else:
                body = {}
            with self.store.lock:
                self.route(urlparse(self.path), body, write)
        except Conflict as error:
            self.send(409, {"error": str(error)})
        except WikibaseError as error:
            self.send(400, {"error": str(error)})
        except (Invalid, ValueError, KeyError, TypeError) as error:
            self.send(400, {"error": str(error)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            self.send(500, {"error": "The request failed. Your previous saved records are retained."})

    def do_GET(self):
        self.handle_request()

    def do_POST(self):
        self.handle_request(True)

    def do_PATCH(self):
        self.handle_request(True)

    def route(self, parsed, body, write):
        path = parsed.path
        actor = self.actor()
        if path == "/api/session":
            if not write:
                headers = None
                if actor:
                    jar = cookies.SimpleCookie(self.headers.get("Cookie", ""))
                    headers = {"Set-Cookie": f"workbench_session={jar['workbench_session'].value}; Max-Age=2592000; HttpOnly; SameSite=Strict; Path=/"}
                return self.send(200, {"name": actor, "verified": False}, headers=headers)
            name = body.get("name", "").strip()
            if not name or len(name) > 80:
                raise Invalid("Enter a participant name under 80 characters")
            token = secrets.token_urlsafe(32)
            with self.store.db:
                self.store.db.execute("INSERT INTO sessions VALUES (?, ?)", (token, name))
            return self.send(200, {"name": name, "verified": False}, headers={"Set-Cookie": f"workbench_session={token}; Max-Age=2592000; HttpOnly; SameSite=Strict; Path=/"})
        if write and not actor:
            return self.send(401, {"error": "Choose a local participant name before contributing"})
        if path.startswith("/api/wikibase/"):
            sync = getattr(self.server, "wikibase", None)
            if sync is None:
                raise Invalid("Wikibase adapter is not available on this server")
            operation = path.rsplit("/", 1)[-1]
            if not write and operation == "status":
                return self.send(200, sync.status())
            if not write and operation == "plan":
                return self.send(200, sync.plan())
            if self.command == "POST":
                if operation == "check":
                    return self.send(200, sync.probe())
                if operation == "connect":
                    return self.send(200, sync.connect(body.get("username", ""), body.get("password", ""), body.get("remember", False)))
                if operation == "disconnect":
                    return self.send(200, sync.disconnect())
                if operation == "pause":
                    return self.send(200, sync.pause())
                if operation in {"push", "pull"}:
                    return self.send(202, sync.start(operation, enable=operation == "push"))
            return self.send(404, {"error": "Unknown Wikibase operation"})
        if path == "/api/state" and not write:
            reports = [dict(r) for r in self.store.db.execute("SELECT id, audit_id, created_at, created_by FROM reports ORDER BY created_at DESC")]
            files = [dict(r) for r in self.store.db.execute("SELECT id, name, mime, sha256, created_by, created_at FROM files")]
            sync = getattr(self.server, "wikibase", None)
            return self.send(200, {"records": self.store.records(), "reports": reports, "files": files, "schema": SCHEMA,
                                   "wikibase": sync.status() if sync else None})
        if path == "/api/activity" and not write:
            audit_id = parse_qs(parsed.query).get("audit", [None])[0]
            rows = self.store.db.execute("SELECT h.* FROM history h JOIN records r ON r.id=h.record_id WHERE r.audit_id=? OR r.id=? ORDER BY h.sequence DESC LIMIT 200", (audit_id, audit_id))
            activity = [{"record_id": row["record_id"], "at": row["at"], "actor": row["actor"], "action": row["action"], "revision": json.loads(row["snapshot"])["revision"]} for row in rows]
            return self.send(200, activity)
        if path == "/api/records" and self.command == "POST":
            record = self.store.save(body["kind"], body.get("audit_id"), body["data"], actor)
            self.sync_after_save()
            return self.send(201, record)
        if path.startswith("/api/records/"):
            identifier = path.split("/")[-1]
            record = self.store.get(identifier)
            if not record:
                return self.send(404, {"error": "Record not found"})
            if self.command == "PATCH":
                saved = self.store.save(record["kind"], record["audit_id"], body["data"], actor, identifier, body.get("revision"), "edited")
                self.sync_after_save()
                return self.send(200, saved)
            if not write:
                return self.send(200, {"record": record, "history": self.store.history(identifier)})
        if path == "/api/moderate" and self.command == "POST":
            record = self.store.get(body["id"])
            reason = body.get("reason", "").strip()
            if not record or not reason or body.get("state") not in {"visible", "hidden"}:
                raise Invalid("A record, moderation state and explanation are required")
            data = dict(record["data"], moderation=body["state"])
            saved = self.store.save(record["kind"], record["audit_id"], data, actor, record["id"], body.get("revision"), "moderated")
            # Keep the explanation in the versioned moderation log rather than altering the contribution.
            with self.store.db:
                self.store.db.execute("UPDATE history SET action=? WHERE sequence=(SELECT MAX(sequence) FROM history)", (f"moderated ({body['state']}): {reason}",))
            self.sync_after_save()
            return self.send(200, saved)
        if path == "/api/reports" and self.command == "POST":
            return self.send(201, self.store.create_report(body["audit_id"], actor))
        if path.startswith("/reports/") and not write:
            report = self.store.db.execute("SELECT * FROM reports WHERE id=?", (path.split("/")[-1],)).fetchone()
            if not report:
                return self.send(404, {"error": "Report not found"})
            return self.send(200, report_html(dict(report) | {"snapshot": json.loads(report["snapshot"])}), "text/html; charset=utf-8")
        if path == "/api/files" and self.command == "POST":
            name = Path(body["name"]).name[:200]
            raw = base64.b64decode(body["content"], validate=True)
            ext = Path(name).suffix.lower()
            types = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".pdf": "application/pdf", ".txt": "text/plain", ".csv": "text/csv", ".json": "application/json"}
            if ext not in types or not raw or len(raw) > MAX_FILE:
                raise Invalid("Use a PNG, JPG, PDF, TXT, CSV or JSON file up to 5 MB")
            if (ext == ".png" and not raw.startswith(b"\x89PNG\r\n\x1a\n")) or (ext in {".jpg", ".jpeg"} and not raw.startswith(b"\xff\xd8\xff")) or (ext == ".pdf" and not raw.startswith(b"%PDF-")):
                raise Invalid("The file contents do not match its extension")
            identifier = "file-" + uuid.uuid4().hex[:12]
            with self.store.db:
                self.store.db.execute("INSERT INTO files VALUES (?, ?, ?, ?, ?, ?, ?)", (identifier, name, types[ext], raw, hashlib.sha256(raw).hexdigest(), actor, now()))
            return self.send(201, {"id": identifier, "name": name})
        if path.startswith("/files/") and not write:
            file = self.store.db.execute("SELECT * FROM files WHERE id=?", (path.split("/")[-1],)).fetchone()
            if not file:
                return self.send(404, {"error": "File not found"})
            return self.send(200, file["content"], file["mime"], {"Content-Disposition": "attachment; filename=evidence" + Path(file["name"]).suffix})
        if path == "/ontology.ttl" and not write:
            return self.send(200, turtle(ontology_graph()), "text/turtle; charset=utf-8")
        if path == "/api/export" and not write and parse_qs(parsed.query).get("format", [""])[0] in {"ttl", "jsonld"}:
            query = parse_qs(parsed.query)
            audit_id = query.get("audit", [""])[0]
            with self.store.lock:
                records = self.store.snapshot(audit_id)
                history = [entry for record in records for entry in self.store.history(record["id"])]
                files = [dict(row) for row in self.store.db.execute("SELECT id, name, mime, sha256, length(content) AS size FROM files")]
                sync = getattr(self.server, "wikibase", None)
                graph = audit_graph(records, audit_id, history, files, sync.links() if sync else {}, ORIGIN)
            fmt = query["format"][0]
            content = turtle(graph) if fmt == "ttl" else jsonld(graph)
            mime = "text/turtle" if fmt == "ttl" else "application/ld+json"
            extension = "ttl" if fmt == "ttl" else "jsonld"
            return self.send(200, content.encode(), mime + "; charset=utf-8",
                             {"Content-Disposition": f'attachment; filename="community-audit.{extension}"'})
        if path == "/api/export" and not write:
            export = self.store.export()
            if parse_qs(parsed.query).get("format") == ["csv"]:
                output = io.BytesIO()
                with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
                    for kind in SCHEMA["entities"]:
                        rows = [dict(r, **r["data"]) for r in export["records"] if r["kind"] == kind]
                        columns = sorted({k for row in rows for k in row if k != "data"}) or ["id", "kind"]
                        stream = io.StringIO()
                        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
                        writer.writeheader()
                        for row in rows:
                            # Prefix formula-like cells to keep spreadsheet applications from executing them.
                            safe = {}
                            for k, v in row.items():
                                value = json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else str(v if v is not None else "")
                                safe[k] = "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value
                            writer.writerow(safe)
                        archive.writestr(f"{kind}.csv", stream.getvalue())
                    archive.writestr("full-backup.json", json.dumps(export, ensure_ascii=False, indent=2))
                    archive.writestr("README.txt", "Each CSV contains one record type. Lists are JSON-encoded IDs. Full-backup.json preserves exact values, revision history, report snapshots and base64 attachments. Formula-like CSV cells are prefixed with an apostrophe. Identity labels are unverified.\n")
                return self.send(200, output.getvalue(), "application/zip", {"Content-Disposition": 'attachment; filename="community-audit-csv.zip"'})
            return self.send(200, json.dumps(export, ensure_ascii=False, indent=2).encode(), headers={"Content-Disposition": 'attachment; filename="community-audit-backup.json"'})
        if path == "/api/schema" and not write:
            return self.send(200, SCHEMA)
        if not write:
            static = {"/": "index.html", "/app.js": "app.js", "/styles.css": "styles.css", "/report.css": "report.css", "/favicon.svg": "favicon.svg", "/phawm-logo.png": "phawm-logo.png"}
            if path in static:
                file = ROOT / "static" / static[path]
                return self.send(200, file.read_bytes(), mimetypes.guess_type(file.name)[0] + ("" if file.suffix == ".png" else "; charset=utf-8"))
        return self.send(404, {"error": "Not found"})

    def sync_after_save(self):
        sync = getattr(self.server, "wikibase", None)
        if sync:
            sync.after_save()


def restore(store, path):
    """Restore an exact local backup into an empty database; never merge over existing records."""
    data = json.loads(Path(path).read_text())
    if data.get("format") != "phawm-community-local" or data.get("schema_version") != 1:
        raise Invalid("Unsupported backup format")
    if store.records():
        raise Invalid("Restore requires an empty data directory")
    with store.lock, store.db:
        for r in data["records"]:
            store.db.execute("INSERT INTO records VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (r["id"], r["kind"], r["audit_id"], json.dumps(r["data"]), r["revision"], r["created_at"], r["updated_at"], r["created_by"]))
        for h in data["history"]:
            store.db.execute("INSERT INTO history VALUES (?, ?, ?, ?, ?, ?)", (h["sequence"], h["record_id"], h["at"], h["actor"], h["action"], json.dumps(h["snapshot"])))
        for f in data["files"]:
            raw = base64.b64decode(f["content"], validate=True)
            if hashlib.sha256(raw).hexdigest() != f["sha256"]:
                raise Invalid("Backup attachment checksum mismatch")
            store.db.execute("INSERT INTO files VALUES (?, ?, ?, ?, ?, ?, ?)", (f["id"], f["name"], f["mime"], raw, f["sha256"], f["created_by"], f["created_at"]))
        for r in data["reports"]:
            store.db.execute("INSERT INTO reports VALUES (?, ?, ?, ?, ?)", (r["id"], r["audit_id"], r["created_at"], r["created_by"], json.dumps(r["snapshot"])))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--empty", action="store_true", help="Do not seed the fictional example")
    parser.add_argument("--restore", type=Path, help="Restore a JSON backup into an empty data directory")
    args = parser.parse_args()
    store = Store(args.data_dir)
    if args.restore:
        restore(store, args.restore)
    elif not args.empty:
        store.seed_examples()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.store = store
    server.wikibase = WikibaseSync(store, SCHEMA)
    print(f"AI Evaluation Workbench v2: http://127.0.0.1:{server.server_port}", flush=True)
    print(f"Local pilot data: {store.directory.resolve()}. Press Ctrl+C to stop.", flush=True)
    server.wikibase.restore_connection()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped. Saved records are retained.")
    finally:
        server.server_close()
        store.db.close()


if __name__ == "__main__":
    main()
