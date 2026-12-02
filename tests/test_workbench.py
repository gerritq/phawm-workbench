import base64
import http.client
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import Conflict, Handler, Invalid, Store, ThreadingHTTPServer, report_html, restore


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(self.temp.name)
        self.store.seed()
        self.audit = self.kind("audit")

    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()

    def kind(self, kind):
        return next(r for r in self.store.records() if r["kind"] == kind)

    def test_one_fictional_case_and_idempotent_seed(self):
        count = len(self.store.records())
        self.store.seed()
        self.assertEqual(len(self.store.records()), count)
        self.assertEqual(sum(r["kind"] == "observation" for r in self.store.records()), 1)
        self.assertTrue(all(r["data"]["synthetic"] for r in self.store.records()))

    def test_neutral_observation_without_evidence_or_effect(self):
        result = self.store.save("observation", self.audit["id"], {"title": "A question", "description": "Uncertain at this stage"}, "A")
        self.assertEqual(result["created_by"], "A")

    def test_edits_retain_attribution_and_reject_stale_revision(self):
        original = self.kind("observation")
        changed = dict(original["data"], description="Another perspective — مثال")
        result = self.store.save("observation", self.audit["id"], changed, "B", original["id"], original["revision"], "edited")
        self.assertEqual(result["revision"], 2)
        self.assertEqual(result["created_by"], "Fictional example")
        self.assertEqual(self.store.history(result["id"])[0]["actor"], "B")
        with self.assertRaises(Conflict):
            self.store.save("observation", self.audit["id"], changed, "A", original["id"], 1)

    def test_cross_audit_links_and_missing_evidence_are_rejected(self):
        tool = self.store.save("tool", None, {"title": "Another version", "description": "Tool", "version": "2"}, "A")
        other = self.store.save("audit", None, {"title": "Other audit", "description": "Scope", "tool_id": tool["id"], "status": "Active"}, "A")
        observation = self.kind("observation")
        with self.assertRaises(Invalid):
            self.store.save("evidence", other["id"], {"title": "Wrong audit", "observation_id": observation["id"], "evidence_type": "Note", "content": "text"}, "A")
        with self.assertRaises(Invalid):
            self.store.save("finding", self.audit["id"], {"title": "Unsupported", "description": "Needs evidence", "observation_ids": [observation["id"]], "evidence_ids": []}, "A")

    def test_finding_requires_evidence_from_its_observations(self):
        observation = self.store.save("observation", self.audit["id"], {"title": "Other", "description": "Other observation"}, "A")
        with self.assertRaises(Invalid):
            self.store.save("finding", self.audit["id"], {"title": "Wrong support", "description": "Test", "observation_ids": [observation["id"]], "evidence_ids": [self.kind("evidence")["id"]]}, "A")

    def test_evidence_cannot_be_moved_out_of_its_finding_context(self):
        observation = self.store.save("observation", self.audit["id"], {"title": "Other", "description": "Other observation"}, "A")
        evidence = self.kind("evidence")
        with self.assertRaises(Invalid):
            self.store.save("evidence", self.audit["id"], dict(evidence["data"], observation_id=observation["id"]), "A", evidence["id"], evidence["revision"])

    def test_child_content_can_be_moderated_after_its_parent_is_hidden(self):
        observation = self.kind("observation")
        self.store.save("observation", self.audit["id"], dict(observation["data"], moderation="hidden"), "A", observation["id"], observation["revision"], "moderated")
        evidence = self.kind("evidence")
        result = self.store.save("evidence", self.audit["id"], dict(evidence["data"], moderation="hidden"), "A", evidence["id"], evidence["revision"], "moderated")
        self.assertEqual(result["data"]["moderation"], "hidden")

    def test_response_and_status_are_versioned_together(self):
        rec = self.kind("recommendation")
        response = self.store.save("response", self.audit["id"], {"title": "Accepted", "description": "We can investigate", "recommendation_id": rec["id"], "resulting_status": "Accepted"}, "Maintainer")
        changed = self.store.get(rec["id"])
        self.assertEqual(changed["data"]["status"], "Accepted")
        self.assertEqual(changed["revision"], rec["revision"] + 1)
        self.assertEqual(self.store.history(rec["id"])[0]["actor"], "Maintainer")
        with self.assertRaises(Invalid):
            self.store.save("response", self.audit["id"], dict(response["data"], resulting_status="Rejected"), "A", response["id"], response["revision"])

    def test_response_failure_does_not_change_status(self):
        rec = self.kind("recommendation")
        before = self.store.export()
        with self.assertRaises(Invalid):
            self.store.save("response", self.audit["id"], {"title": "Invalid", "description": "Bad status", "recommendation_id": rec["id"], "resulting_status": "Pass"}, "A")
        self.assertEqual(self.store.export()["records"], before["records"])
        self.assertEqual(self.store.export()["history"], before["history"])

    def test_archive_preserves_history_and_blocks_contributions(self):
        self.store.save("audit", None, dict(self.audit["data"], status="Archived"), "A", self.audit["id"], self.audit["revision"])
        with self.assertRaises(Invalid):
            self.store.save("observation", self.audit["id"], {"title": "New", "description": "Archived"}, "A")
        self.assertTrue(self.store.snapshot(self.audit["id"]))
        original = self.kind("observation")
        self.store.save("observation", self.audit["id"], dict(original["data"], moderation="hidden"), "A", original["id"], original["revision"], "moderated")
        self.assertTrue(self.store.history(original["id"]))

    def test_reports_are_frozen_and_html_escaped(self):
        original = self.kind("observation")
        changed = dict(original["data"], title="<script>alert(1)</script>")
        original = self.store.save("observation", self.audit["id"], changed, "A", original["id"], original["revision"])
        report = self.store.create_report(self.audit["id"], "A")
        self.store.save("observation", self.audit["id"], dict(original["data"], description="Changed after report"), "B", original["id"], original["revision"])
        document = report_html(report)
        self.assertIn("&lt;script&gt;", document)
        self.assertNotIn("<script>", document)
        self.assertNotIn("Changed after report", document)
        self.assertIn("snapshot", document.lower())

    def test_hidden_records_omitted_from_new_reports_but_retained_in_history(self):
        original = self.kind("evidence")
        self.store.save("evidence", self.audit["id"], dict(original["data"], moderation="hidden"), "Moderator", original["id"], original["revision"], "moderated")
        self.assertNotIn(original["id"], [r["id"] for r in self.store.snapshot(self.audit["id"])])
        self.assertTrue(self.store.history(original["id"]))

    def test_complete_backup_roundtrip_and_restart(self):
        self.store.create_report(self.audit["id"], "A")
        backup = self.store.export()
        path = Path(self.temp.name) / "backup.json"
        path.write_text(json.dumps(backup))
        other = Store(Path(self.temp.name) / "restored")
        try:
            restore(other, path)
            for key in ["records", "history", "files", "reports"]:
                self.assertEqual(other.export()[key], backup[key])
            with self.assertRaises(Invalid):
                restore(other, path)
        finally:
            other.db.close()
        self.store.db.close()
        self.store = Store(self.temp.name)
        self.assertEqual(self.store.export()["records"], backup["records"])

    def test_effect_scales_and_evidence_urls_are_checked(self):
        effect = self.kind("effect")
        for value in [-1, 2, float("nan"), True]:
            with self.assertRaises(Invalid):
                self.store.save("effect", self.audit["id"], dict(effect["data"], likelihood=value), "A", effect["id"], effect["revision"])
        evidence = self.kind("evidence")
        with self.assertRaises(Invalid):
            self.store.save("evidence", self.audit["id"], dict(evidence["data"], url="javascript:alert(1)"), "A", evidence["id"], evidence["revision"])


class HTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.store = Store(cls.temp.name)
        cls.store.seed()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.server.store = cls.store
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.store.db.close()
        cls.temp.cleanup()

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port)
        connection.request(method, path, json.dumps(body) if body is not None else None, headers or {})
        response = connection.getresponse()
        result = (response.status, dict(response.getheaders()), response.read())
        connection.close()
        return result

    def session(self):
        status, headers, _ = self.request("POST", "/api/session", {"name": "HTTP tester"}, {"X-Workbench-Request": "1"})
        self.assertEqual(status, 200)
        return {"Cookie": headers["Set-Cookie"].split(";")[0], "X-Workbench-Request": "1"}

    def test_cross_origin_and_bad_host_writes_blocked(self):
        self.assertEqual(self.request("POST", "/api/session", {"name": "A"})[0], 403)
        self.assertEqual(self.request("POST", "/api/session", {"name": "A"}, {"Origin": "https://evil.example", "X-Workbench-Request": "1"})[0], 403)
        self.assertEqual(self.request("GET", "/api/state", headers={"Host": "evil.example"})[0], 403)

    def test_session_required_and_csv_export(self):
        self.assertEqual(self.request("POST", "/api/reports", {}, {"X-Workbench-Request": "1"})[0], 401)
        status, _, raw = self.request("GET", "/api/export?format=csv")
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            self.assertIn("observation.csv", archive.namelist())
            self.assertTrue(json.loads(archive.read("full-backup.json"))["history"])

    def test_local_participant_cookie_survives_browser_restart_and_refreshes(self):
        status, headers, _ = self.request("POST", "/api/session", {"name": "Returning participant"}, {"X-Workbench-Request": "1"})
        self.assertEqual(status, 200)
        self.assertIn("Max-Age=2592000", headers["Set-Cookie"])
        cookie = headers["Set-Cookie"].split(";")[0]
        status, headers, raw = self.request("GET", "/api/session", headers={"Cookie": cookie})
        self.assertEqual(json.loads(raw)["name"], "Returning participant")
        self.assertFalse(json.loads(raw)["verified"])
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertIn("Max-Age=2592000", headers["Set-Cookie"])

    def test_file_upload_download_and_restore(self):
        headers = self.session()
        data = b"A test evidence note."
        status, _, raw = self.request("POST", "/api/files", {"name": "note.txt", "content": base64.b64encode(data).decode()}, headers)
        self.assertEqual(status, 201)
        file_id = json.loads(raw)["id"]
        self.assertEqual(self.request("GET", "/files/" + file_id)[2], data)
        invalid_status = self.request("POST", "/api/files", {"name": "fake.png", "content": base64.b64encode(b"not an image").decode()}, headers)[0]
        self.assertEqual(invalid_status, 400)
        backup = self.store.export()
        backup_path = Path(self.temp.name) / "files-backup.json"
        backup_path.write_text(json.dumps(backup))
        target = Store(Path(self.temp.name) / "files-restored")
        try:
            restore(target, backup_path)
            self.assertEqual(target.export()["files"], backup["files"])
        finally:
            target.db.close()

    def test_activity_and_frozen_report_http(self):
        headers = self.session()
        audit = next(r for r in self.store.records() if r["kind"] == "audit")
        status, _, raw = self.request("POST", "/api/reports", {"audit_id": audit["id"]}, headers)
        self.assertEqual(status, 201)
        report = json.loads(raw)
        self.assertIn(b"Fictional", self.request("GET", "/reports/" + report["id"])[2])
        status, _, raw = self.request("GET", "/api/activity?audit=" + audit["id"])
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(raw))


if __name__ == "__main__":
    unittest.main()
