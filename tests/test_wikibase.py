import copy
import hashlib
import io
import json
from pathlib import Path
import ssl
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import SCHEMA, Store
from credentials import CredentialStoreError, KeychainStore
from wikibase import (AuthenticationExpired, Client, FORMAT, MANIFEST_TITLE, PREFIX, PROPERTIES, RemoteConflict,
                      WikibaseError, WikibaseSync, decode_document, digest, encode_document, https_context)


class FakeWiki:
    """A revisioned API fixture, including claim removal and base-revision conflicts."""
    def __init__(self):
        self.entities = {}
        self.pages = {}
        self.next_item = 1
        self.next_property = 1
        self.revision = 0
        self.writes = 0
        self.files = {}
        self.uploads = 0
        self.allow_upload = True
        self.uploads_enabled = True

    def tick(self):
        self.revision += 1
        self.writes += 1
        return self.revision


class MemoryCredentials:
    available = True

    def __init__(self):
        self.saved = None
        self.fail = False

    def save(self, username, password):
        if self.fail:
            raise CredentialStoreError("Keychain is unavailable")
        self.saved = {"username": username, "password": password}

    def load(self):
        if self.fail:
            raise CredentialStoreError("Keychain is unavailable")
        return copy.deepcopy(self.saved)

    def delete(self):
        if self.fail:
            raise CredentialStoreError("Keychain is unavailable")
        self.saved = None

class FakeClient:
    file_info = Client.file_info
    upload_file = Client.upload_file

    def __init__(self, wiki):
        self.wiki = wiki
        self.account = "Admin1"

    def probe(self):
        return {"site": "sandbox", "generator": "MediaWiki fixture", "account": self.account,
                "uploads_enabled": self.wiki.uploads_enabled,
                "rights": ["edit", "createpage", "property-create"]}

    def login(self, username, password):
        if password != "fake-app-password":
            raise WikibaseError("The bot login failed")
        return self.probe()

    def page(self, title):
        value, revision = self.wiki.pages.get(title, (None, 0))
        return copy.deepcopy(value), revision

    def put_page(self, title, value, base_revision=0):
        old, revision = self.page(title)
        if base_revision != revision:
            raise RemoteConflict("page edit conflict")
        revision = self.wiki.tick()
        self.wiki.pages[title] = (copy.deepcopy(value), revision)
        return revision

    def entity(self, qid):
        if qid not in self.wiki.entities:
            raise RemoteConflict("Missing entity")
        return copy.deepcopy(self.wiki.entities[qid])

    def search(self, text, entity_type):
        results = []
        for qid, entity in self.wiki.entities.items():
            label = entity.get("labels", {}).get("en", {}).get("value", "")
            aliases = [v["value"] for v in entity.get("aliases", {}).get("en", [])]
            if entity["type"] == entity_type and (text == label or text in aliases):
                results.append({"id": qid, "label": label, "description": entity.get("descriptions", {}).get("en", {}).get("value", "")})
        return results

    def write(self, action, **params):
        if action == "upload":
            if not self.wiki.allow_upload:
                raise WikibaseError("Enable Upload new files and reconnect")
            if params["filename"] in self.wiki.files:
                raise AssertionError("Existing files must never be overwritten")
            file = params["file"]
            self.wiki.files[params["filename"]] = {"sha1": hashlib.sha1(file["content"]).hexdigest(),
                "size": len(file["content"]), "mime": file["mime"]}
            self.wiki.uploads += 1
            return {"upload": {"result": "Success"}}
        if action != "wbeditentity":
            raise AssertionError(action)
        data = json.loads(params["data"])
        kind = params.get("new")
        if kind:
            qid = ("P" + str(self.wiki.next_property)) if kind == "property" else ("Q" + str(self.wiki.next_item))
            if kind == "property":
                self.wiki.next_property += 1
            else:
                self.wiki.next_item += 1
            entity = {"id": qid, "type": kind, "claims": {}, **data}
        else:
            qid = params["id"]
            entity = self.entity(qid)
            if entity["lastrevid"] != params["baserevid"]:
                raise RemoteConflict("entity edit conflict")
            for key in ("labels", "descriptions", "aliases"):
                if key in data:
                    entity[key] = data[key]
            for claim in data.get("claims", []):
                if "remove" in claim:
                    for prop in entity["claims"]:
                        entity["claims"][prop] = [c for c in entity["claims"][prop] if c["id"] != claim["id"]]
                else:
                    prop = claim["mainsnak"]["property"]
                    if claim["mainsnak"]["datatype"] == "time":
                        value = claim["mainsnak"]["datavalue"]["value"]
                        if value["precision"] > 11 or value["time"][11:] != "T00:00:00Z":
                            raise WikibaseError("Wikibase rejects sub-day time values")
                    item = copy.deepcopy(claim)
                    item["id"] = qid + "$" + str(self.wiki.revision) + "-" + str(len(entity["claims"].get(prop, [])))
                    entity["claims"].setdefault(prop, []).append(item)
        entity["lastrevid"] = self.wiki.tick()
        self.wiki.entities[qid] = copy.deepcopy(entity)
        return {"entity": copy.deepcopy(entity)}

    def request(self, action, **params):
        if action != "query" or params.get("prop") != "imageinfo":
            raise AssertionError((action, params))
        info = self.wiki.files.get(params["titles"][5:])
        return {"query": {"pages": [{"imageinfo": [info]} if info else {"missing": True}]}}


class ConnectorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(self.temp.name)
        self.store.seed()
        self.wiki = FakeWiki()
        self.credentials = MemoryCredentials()
        self.sync = WikibaseSync(self.store, SCHEMA, lambda: FakeClient(self.wiki), self.credentials)

    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()

    def record(self, kind):
        return next(r for r in self.store.records() if r["kind"] == kind)

    def attach(self, raw=b"%PDF-1.4\n% fictional test attachment\n%%EOF", mime="application/pdf", name="example.pdf"):
        identifier = "file-" + hashlib.sha256(raw).hexdigest()[:12]
        with self.store.db:
            self.store.db.execute("INSERT OR IGNORE INTO files VALUES (?, ?, ?, ?, ?, ?, ?)",
                (identifier, name, mime, raw, hashlib.sha256(raw).hexdigest(), "Test contributor", "2026-12-01T12:00:00+00:00"))
        evidence = self.record("evidence")
        return self.store.save("evidence", evidence["audit_id"], dict(evidence["data"], file_id=identifier),
                               "Test contributor", evidence["id"], evidence["revision"])

    def test_document_codec_preserves_unicode_and_escaped_wiki_syntax(self):
        value = {"text": '[[Page]] {{template}} </pre><script>危険</script> &quot; مثال'}
        self.assertEqual(decode_document(encode_document(value)), value)
        with self.assertRaises(RemoteConflict):
            decode_document("Unrelated page")

    def test_direct_assessment_and_recommendation_links(self):
        workspace = self.record("audit")["id"]
        def add(kind, **fields):
            return self.store.save(kind, workspace, dict(title=kind, description="Test", **fields), "Reviewer")["id"]
        request = add("request", status="Open")
        assessment = add("evaluation", request_id=request, criterion_id=self.record("criterion")["id"], result="Uncertain")
        discussion = add("thread", evaluation_ids=[assessment])
        action = add("recommendation", evaluation_ids=[assessment], status="Proposed")
        self.sync.push()
        links = self.sync.links()
        for source, field, target in [(assessment, "request_id", request), (discussion, "evaluation_ids", assessment),
                                      (action, "evaluation_ids", assessment)]:
            prop = self.sync.manifest["properties"][field]
            entity = self.wiki.entities[links[source]["qid"]]
            self.assertEqual(entity["claims"][prop][0]["mainsnak"]["datavalue"]["value"]["id"], links[target]["qid"])

    def test_push_creates_graph_and_reuses_every_entity_on_retry(self):
        self.sync.push()
        links = self.sync.links()
        self.assertEqual(len(links), len(self.store.records()))
        self.assertEqual(self.sync.status()["pending"], 0)
        observation = self.record("observation")
        effect = self.record("effect")
        prop = self.sync.manifest["properties"]["observation_id"]
        entity = self.wiki.entities[links[effect["id"]]["qid"]]
        self.assertEqual(entity["claims"][prop][0]["mainsnak"]["datavalue"]["value"]["id"], links[observation["id"]]["qid"])
        count, writes = len(self.wiki.entities), self.wiki.writes
        self.sync.push()
        self.assertEqual(len(self.wiki.entities), count)
        self.assertEqual(self.wiki.writes, writes)

    def test_creation_date_uses_day_precision_and_preserves_original_timestamp(self):
        self.sync.push()
        record = self.record("tool")
        qid = self.sync.links()[record["id"]]["qid"]
        prop = self.sync.manifest["properties"]["created_at"]
        value = self.wiki.entities[qid]["claims"][prop][0]["mainsnak"]["datavalue"]["value"]
        self.assertEqual(value["precision"], 11)
        self.assertEqual(value["time"], "+" + record["created_at"][:10] + "T00:00:00Z")
        remote, _ = self.wiki.pages[PREFIX + "/records/" + record["id"]]
        self.assertEqual(remote["record"]["created_at"], record["created_at"])
        self.assertEqual(self.sync.status()["links"][record["id"]]["url"],
                         "https://phawm-sandbox.wikibase.cloud/wiki/Item:" + qid)

    def test_local_change_updates_remote_history_without_duplicate_statements(self):
        self.sync.push()
        original = self.record("observation")
        updated = self.store.save("observation", original["audit_id"], dict(original["data"], description="More context"), "Second local participant", original["id"], original["revision"], "edited")
        self.assertEqual(self.sync.status()["pending"], 1)
        self.sync.push()
        doc = self.wiki.pages[PREFIX + "/records/" + updated["id"]][0]
        self.assertEqual(doc["history"][0]["actor"], "Second local participant")
        self.assertEqual(len(doc["history"]), 2)
        self.assertEqual(self.sync.status()["pending"], 0)
        qid = self.sync.links()[updated["id"]]["qid"]
        for claims in self.wiki.entities[qid]["claims"].values():
            self.assertLessEqual(len(claims), 1)

    def test_partial_write_is_recoverable_without_new_items(self):
        self.sync.push()
        original = self.record("observation")
        updated = self.store.save("observation", original["audit_id"], dict(original["data"], description="Pending change"), "A", original["id"], original["revision"])
        doc = self.sync.document(updated)
        title = PREFIX + "/records/" + updated["id"]
        _, revision = self.sync.client.page(title)
        page_revision = self.sync.client.put_page(title, doc, revision)
        self.sync.remember(updated["id"], page_revision=page_revision)
        count = len(self.wiki.entities)
        self.sync.push()
        self.assertEqual(len(self.wiki.entities), count)
        self.assertEqual(self.sync.status()["pending"], 0)

    def test_recover_mapping_after_local_receipts_are_lost(self):
        self.sync.push()
        count = len(self.wiki.entities)
        with self.store.db:
            self.store.db.execute("DELETE FROM wikibase_links")
        self.sync.push()
        self.assertEqual(len(self.wiki.entities), count)
        self.assertEqual(self.sync.status()["pending"], 0)

    def test_remote_structured_edits_are_never_silently_overwritten(self):
        self.sync.push()
        original = self.record("effect")
        qid = self.sync.links()[original["id"]]["qid"]
        entity = self.wiki.entities[qid]
        prop = self.sync.manifest["properties"]["likelihood"]
        entity["claims"][prop][0]["mainsnak"]["datavalue"]["value"]["amount"] = "+0.9"
        entity["lastrevid"] = self.wiki.tick()
        before = copy.deepcopy(entity)
        with self.assertRaises(RemoteConflict):
            self.sync.push()
        self.assertEqual(self.wiki.entities[qid], before)

    def test_remote_page_edits_are_never_silently_overwritten(self):
        self.sync.push()
        original = self.record("observation")
        title = PREFIX + "/records/" + original["id"]
        document, revision = self.sync.client.page(title)
        document["record"]["data"]["description"] = "Remote interpretation"
        self.sync.client.put_page(title, document, revision)
        with self.assertRaises(RemoteConflict):
            self.sync.push()
        self.assertEqual(self.sync.client.page(title)[0]["record"]["data"]["description"], "Remote interpretation")

    def test_pull_populates_empty_cache_and_has_stable_history_hashes(self):
        self.sync.push()
        other = Store(Path(self.temp.name) / "other")
        try:
            second = WikibaseSync(other, SCHEMA, lambda: FakeClient(self.wiki))
            second.pull()
            self.assertEqual(other.records(), self.store.records())
            self.assertEqual(second.status()["pending"], 0)
            writes = self.wiki.writes
            second.push()
            self.assertEqual(self.wiki.writes, writes)
        finally:
            other.db.close()

    def test_conflicting_local_and_remote_edits_block_pull(self):
        self.sync.push()
        original = self.record("observation")
        self.store.save("observation", original["audit_id"], dict(original["data"], description="Local change"), "A", original["id"], original["revision"])
        title = PREFIX + "/records/" + original["id"]
        document, revision = self.sync.client.page(title)
        document["record"]["data"]["description"] = "Remote change"
        document["history"][0]["snapshot"] = document["record"]
        self.sync.client.put_page(title, document, revision)
        with self.assertRaises(RemoteConflict):
            self.sync.pull()
        self.assertEqual(self.store.get(original["id"])["data"]["description"], "Local change")

    def test_invalid_remote_graph_rolls_back_entire_import(self):
        self.sync.push()
        evidence = self.record("evidence")
        title = PREFIX + "/records/" + evidence["id"]
        document, revision = self.sync.client.page(title)
        document["record"]["data"]["evidence_type"] = "Invalid type"
        document["history"][0]["snapshot"] = copy.deepcopy(document["record"])
        self.sync.client.put_page(title, document, revision)
        qid = self.sync.links()[evidence["id"]]["qid"]
        self.wiki.entities[qid]["claims"] = self.sync.claims(document["record"], self.sync.links())
        other = Store(Path(self.temp.name) / "invalid-pull")
        try:
            second = WikibaseSync(other, SCHEMA, lambda: FakeClient(self.wiki))
            with self.assertRaises(ValueError):
                second.pull()
            self.assertEqual(other.records(), [])
        finally:
            other.db.close()

    def test_files_block_publication_before_remote_writes(self):
        evidence = self.record("evidence")
        with self.store.db:
            payload = dict(evidence["data"], file_id="local-file")
            self.store.db.execute("UPDATE records SET payload=? WHERE id=?", (json.dumps(payload), evidence["id"]))
        with self.assertRaises(WikibaseError):
            self.sync.push()
        self.assertEqual(self.wiki.writes, 0)

    def test_attachment_upload_and_portable_history_survive_pull_and_retry(self):
        evidence = self.attach()
        self.sync.push()
        self.assertEqual(self.wiki.uploads, 1)
        document = self.sync.document(evidence)
        self.assertNotIn("file_id", document["record"]["data"])
        self.assertEqual(document["record"]["data"]["attachment_creator"], "Test contributor")
        self.assertEqual(document["history"][0]["snapshot"], document["record"])
        qid = self.sync.links()[evidence["id"]]["qid"]
        prop = self.sync.manifest["properties"]["attachment_url"]
        self.assertIn(prop, self.wiki.entities[qid]["claims"])
        self.assertEqual(self.sync.status()["attachments"][evidence["data"]["file_id"]]["status"], "published")
        # Losing local receipts after a completed remote upload must not duplicate the file.
        with self.store.db:
            self.store.db.execute("DELETE FROM wikibase_uploads")
        self.sync.push()
        self.assertEqual(self.wiki.uploads, 1)
        other = Store(Path(self.temp.name) / "attachment-pull")
        try:
            second = WikibaseSync(other, SCHEMA, lambda: FakeClient(self.wiki))
            second.pull()
            remote = other.get(evidence["id"])
            self.assertEqual(remote["data"]["attachment_url"], document["record"]["data"]["attachment_url"])
            self.assertEqual(other.db.execute("SELECT COUNT(*) FROM files").fetchone()[0], 0)
            self.assertEqual(second.status()["pending"], 0)
            second.push()
            self.assertEqual(self.wiki.uploads, 1)
        finally:
            other.db.close()

    def test_replaced_attachments_remain_available_in_remote_history(self):
        self.attach()
        evidence = self.attach(b"%PDF-1.4\n% replacement\n%%EOF", name="replacement.pdf")
        self.sync.push()
        self.assertEqual(self.wiki.uploads, 2)
        document = self.sync.document(evidence)
        urls = {entry["snapshot"]["data"].get("attachment_url") for entry in document["history"]}
        self.assertEqual(len(urls - {None}), 2)
        self.assertNotIn('"file_id"', json.dumps(document))

    def test_in_flight_record_snapshot_does_not_include_newer_attachment_revisions(self):
        original = self.record("evidence")
        self.attach()
        document = self.sync.document(original)
        self.assertEqual(document["history"][0]["snapshot"], document["record"])
        self.assertNotIn("attachment_url", document["history"][0]["snapshot"]["data"])
        self.assertEqual(self.sync.files_for([original]), [])

    def test_upload_permission_failure_keeps_local_file_and_blocks_record_publication(self):
        evidence = self.attach()
        self.wiki.allow_upload = False
        with self.assertRaisesRegex(WikibaseError, "Upload new files"):
            self.sync.push()
        self.assertEqual(self.wiki.writes, 0)
        self.assertIsNotNone(self.store.get(evidence["id"])["data"]["file_id"])
        self.assertEqual(self.sync.status()["attachments"][evidence["data"]["file_id"]]["status"], "error")
        self.wiki.allow_upload = True
        self.sync.push()
        self.assertEqual(self.sync.status()["pending"], 0)

    def test_site_disabled_uploads_stop_before_any_remote_write(self):
        self.attach()
        self.wiki.uploads_enabled = False
        with self.assertRaisesRegex(WikibaseError, "site level"):
            self.sync.push()
        self.assertEqual(self.wiki.uploads, 0)
        self.assertEqual(self.wiki.writes, 0)
        self.assertFalse(self.sync.plan()["uploads_enabled"])

    def test_api_upload_disabled_error_distinguishes_host_configuration_from_bot_grants(self):
        client = Client()
        response = io.BytesIO(b'{"error":{"code":"uploaddisabled"}}')
        with patch.object(client.opener, "open", return_value=response):
            with self.assertRaisesRegex(WikibaseError, "Changing bot permissions cannot enable"):
                client.request("upload", post=True)

    def test_probe_checks_upload_enabled_flag_not_advertised_size_limit(self):
        client = Client()
        query = {"query": {"general": {"sitename":"sandbox", "generator":"MediaWiki", "wikibase-propertytypes":{}, "maxuploadsize":104857600},
                           "userinfo": {"id":1, "name":"Admin1", "rights":[]}}}
        with patch.object(client, "request", return_value=query):
            self.assertFalse(client.probe()["uploads_enabled"])
            query["query"]["general"]["uploadsenabled"] = True
            self.assertTrue(client.probe()["uploads_enabled"])

    def test_lost_upload_response_recovers_without_duplicate_file(self):
        self.attach()
        write = self.sync.client.write
        def interrupted(action, **params):
            result = write(action, **params)
            if action == "upload":
                raise WikibaseError("Response lost after upload")
            return result
        with patch.object(self.sync.client, "write", side_effect=interrupted):
            with self.assertRaisesRegex(WikibaseError, "Response lost"):
                self.sync.push()
        self.sync.push()
        self.assertEqual(self.wiki.uploads, 1)
        self.assertEqual(self.sync.status()["pending"], 0)

    def test_different_remote_file_is_never_overwritten(self):
        evidence = self.attach()
        file = self.sync.local_file(evidence["data"]["file_id"])
        filename = "PHAWM-" + file["sha256"] + ".pdf"
        self.wiki.files[filename] = {"sha1": "0" * 40, "size": 1, "mime": "application/pdf"}
        with self.assertRaises(RemoteConflict):
            self.sync.push()
        self.assertEqual(self.wiki.uploads, 0)
        self.assertEqual(self.wiki.writes, 0)

    def test_unsupported_current_file_blocks_but_removal_preserves_historical_metadata(self):
        evidence = self.attach(b"example,data", mime="text/csv", name="example.csv")
        with self.assertRaisesRegex(WikibaseError, "TXT/CSV/JSON"):
            self.sync.push()
        self.assertEqual(self.wiki.writes, 0)
        data = dict(evidence["data"], content="example,data")
        del data["file_id"]
        evidence = self.store.save("evidence", evidence["audit_id"], data, "A", evidence["id"], evidence["revision"])
        self.sync.push()
        document = self.sync.document(evidence)
        self.assertIn("attachment_note", document["history"][1]["snapshot"]["data"])
        self.assertNotIn('"file_id"', json.dumps(document))

    def test_upload_validates_bytes_and_immutable_checksum(self):
        evidence = self.attach()
        file = self.sync.local_file(evidence["data"]["file_id"])
        file["content"] = b"changed file"
        with self.assertRaisesRegex(WikibaseError, "contents or checksum"):
            self.sync.client.upload_file(file)
        self.assertEqual(self.wiki.uploads, 0)

    def test_attachment_urls_cannot_point_to_another_host(self):
        evidence = self.attach()
        data = self.sync.portable_record(evidence)["data"]
        data["attachment_url"] = "https://example.com/unsafe"
        with self.assertRaisesRegex(WikibaseError, "this sandbox"):
            self.store.save("evidence", evidence["audit_id"], data, "A", evidence["id"], evidence["revision"])

    def test_moderation_reports_stay_local(self):
        observation = self.record("observation")
        self.store.save("flag", observation["audit_id"], {"title": "Private report", "description": "For local review", "target_id": observation["id"], "status": "Open"}, "A")
        self.sync.push()
        self.assertEqual(len(self.sync.links()), len(self.store.records()) - 1)
        self.assertNotIn("flag", self.sync.manifest["types"])

    def test_long_context_is_preserved_without_truncation(self):
        original = self.record("observation")
        long_context = "More context. " * 100
        self.store.save("observation", original["audit_id"], dict(original["data"], workflow=long_context), "A", original["id"], original["revision"])
        self.sync.push()
        document = self.sync.client.page(PREFIX + "/records/" + original["id"])[0]
        self.assertEqual(document["record"]["data"]["workflow"], long_context)

    def test_registry_cannot_redirect_writes_to_an_unrelated_item(self):
        self.sync.push()
        observation = self.record("observation")
        qid = self.sync.links()[observation["id"]]["qid"]
        self.wiki.entities[qid]["descriptions"]["en"]["value"] = "Unrelated item"
        with self.assertRaises(RemoteConflict):
            self.sync.push()

    def test_main_account_password_is_not_accepted(self):
        with self.assertRaises(WikibaseError):
            Client().login("Admin1", "not-used")

    def test_remembered_login_restores_after_restart_without_publishing_or_exporting_secret(self):
        self.sync.connect("Admin1@CommunityWorkbench", "fake-app-password", remember=True)
        self.assertTrue(self.sync.status()["remembered"])
        restarted = WikibaseSync(self.store, SCHEMA, lambda: FakeClient(self.wiki), self.credentials)
        restarted.client.account = None
        restarted.restore_connection()
        restarted.connection_thread.join(timeout=5)
        self.assertFalse(restarted.status()["restoring"])
        self.assertEqual(restarted.status()["account"], "Admin1")
        self.assertEqual(self.wiki.writes, 0)
        self.assertNotIn("fake-app-password", json.dumps(restarted.status()))
        self.assertNotIn("fake-app-password", json.dumps(self.store.export()))
        rows = self.store.db.execute("SELECT * FROM wikibase_settings").fetchall()
        self.assertNotIn("fake-app-password", repr([tuple(row) for row in rows]))

    def test_sign_out_forgets_credential_and_prevents_next_restore(self):
        self.sync.connect("Admin1@CommunityWorkbench", "fake-app-password", remember=True)
        self.sync.disconnect()
        self.assertIsNone(self.credentials.saved)
        self.assertFalse(self.sync.status()["remembered"])
        restarted = WikibaseSync(self.store, SCHEMA, lambda: FakeClient(self.wiki), self.credentials)
        restarted.client.account = None
        restarted.restore_connection()
        self.assertFalse(restarted.status()["connected"])
        self.assertFalse(restarted.status()["restoring"])

    def test_unchecking_remember_removes_saved_credential(self):
        self.sync.connect("Admin1@CommunityWorkbench", "fake-app-password", remember=True)
        self.sync.connect("Admin1@CommunityWorkbench", "fake-app-password", remember=False)
        self.assertIsNone(self.credentials.saved)
        self.assertTrue(self.sync.status()["connected"])
        self.assertFalse(self.sync.status()["remembered"])

    def test_keychain_failure_retains_session_and_reports_it_was_not_remembered(self):
        self.credentials.fail = True
        status = self.sync.connect("Admin1@CommunityWorkbench", "fake-app-password", remember=True)
        self.assertTrue(status["connected"])
        self.assertFalse(status["remembered"])
        self.assertIn("session only", status["credential_error"])
        self.assertIsNone(self.credentials.saved)

    def test_revoked_saved_credential_does_not_connect_or_publish(self):
        self.sync.connect("Admin1@CommunityWorkbench", "fake-app-password", remember=True)
        self.credentials.saved["password"] = "revoked"
        restarted = WikibaseSync(self.store, SCHEMA, lambda: FakeClient(self.wiki), self.credentials)
        restarted.client.account = None
        restarted.restore_connection()
        restarted.connection_thread.join(timeout=5)
        self.assertFalse(restarted.status()["connected"])
        self.assertIn("could not be restored", restarted.status()["credential_error"])
        self.assertEqual(self.wiki.writes, 0)

    def test_sign_out_during_restore_cannot_resurrect_connection(self):
        self.sync.connect("Admin1@CommunityWorkbench", "fake-app-password", remember=True)
        started, release = threading.Event(), threading.Event()
        login = FakeClient.login
        def slow_login(client, username, password):
            started.set()
            release.wait(timeout=5)
            return login(client, username, password)
        with patch.object(FakeClient, "login", slow_login):
            self.sync.restore_connection()
            self.assertTrue(started.wait(timeout=5))
            self.sync.disconnect()
            release.set()
            self.sync.connection_thread.join(timeout=5)
        self.assertFalse(self.sync.status()["connected"])
        self.assertFalse(self.sync.status()["remembered"])

    def test_expired_session_is_renewed_once_from_keychain(self):
        self.sync.connect("Admin1@CommunityWorkbench", "fake-app-password", remember=True)
        with patch.object(self.sync, "push", side_effect=[AuthenticationExpired("expired"), None]) as push:
            self.sync.run("push")
        self.assertEqual(push.call_count, 2)
        self.assertIsNone(self.sync.error)
        with patch.object(self.sync, "push", side_effect=AuthenticationExpired("expired")) as push:
            self.sync.run("push")
        self.assertEqual(push.call_count, 2)
        self.assertIsNotNone(self.sync.error)

    def test_keychain_entries_are_scoped_to_data_directory_and_origin(self):
        first = KeychainStore(self.temp.name, "https://one.example")
        second = KeychainStore(self.temp.name, "https://two.example")
        third = KeychainStore(Path(self.temp.name)/"other", "https://one.example")
        self.assertNotEqual(first.service, second.service)
        self.assertNotEqual(first.service, third.service)

    def test_moving_database_preserves_existing_keychain_identifier(self):
        original = WikibaseSync(self.store, SCHEMA, lambda: FakeClient(self.wiki))
        self.assertEqual(original.credential_store.service,
                         KeychainStore(self.store.directory, "https://phawm-sandbox.wikibase.cloud").service)
        with tempfile.TemporaryDirectory() as directory:
            moved_store = Store(directory)
            try:
                self.store.db.backup(moved_store.db)
                moved = WikibaseSync(moved_store, SCHEMA, lambda: FakeClient(self.wiki))
                self.assertEqual(moved.credential_store.service, original.credential_store.service)
                self.assertNotEqual(moved.credential_store.service,
                                    KeychainStore(directory, "https://phawm-sandbox.wikibase.cloud").service)
            finally:
                moved_store.db.close()

    def test_client_login_checks_account_and_retains_no_password(self):
        client = Client()
        responses = [
            {"query": {"tokens": {"logintoken": "LOGIN"}}},
            {"login": {"result": "Success"}},
            {"site": "sandbox", "generator": "MediaWiki", "account": "Admin1", "rights": ["edit", "createpage", "property-create"]},
            {"query": {"tokens": {"csrftoken": "CSRF"}}},
        ]
        with patch.object(client, "request", side_effect=[responses[0], responses[1], responses[3]]) as request:
            with patch.object(client, "probe", return_value=responses[2]):
                result = client.login("Admin1@CommunityWorkbench", "test-secret")
            self.assertEqual(request.call_args_list[1].kwargs["lgpassword"], "test-secret")
        self.assertEqual(result["account"], "Admin1")
        self.assertNotIn("test-secret", repr(client.__dict__))
        with patch.object(client, "request", return_value={}) as request:
            client.write("edit", title="Test", text="Text")
            self.assertEqual(request.call_args.kwargs["assert"], "user")
            self.assertEqual(request.call_args.kwargs["token"], "CSRF")

    def test_upload_sends_binary_multipart_with_session_assertion_and_csrf(self):
        client = Client()
        client.account, client.csrf = "Admin1", "test-csrf-token"
        raw = b"%PDF-1.4\n\x00\xff\n%%EOF"
        response = io.BytesIO(b'{"upload":{"result":"Success"}}')
        with patch.object(client.opener, "open", return_value=response) as opened:
            client.write("upload", filename="PHAWM-test.pdf", file={"mime": "application/pdf", "content": raw})
        request = opened.call_args.args[0]
        self.assertEqual(request.full_url, "https://phawm-sandbox.wikibase.cloud/w/api.php")
        self.assertTrue(request.get_header("Content-type").startswith("multipart/form-data; boundary="))
        self.assertIn(raw, request.data)
        self.assertIn(b'name="token"\r\n\r\ntest-csrf-token', request.data)
        self.assertIn(b'name="assert"\r\n\r\nuser', request.data)
        self.assertNotIn(b'ignorewarnings', request.data)


class TransportTests(unittest.TestCase):
    def test_missing_mac_certificate_bundle_uses_system_roots_with_verification(self):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with patch("wikibase.ssl.create_default_context", return_value=context), \
             patch("wikibase.ssl.get_default_verify_paths", return_value=SimpleNamespace(cafile=None, capath=None)), \
             patch("wikibase.sys.platform", "darwin"), patch("wikibase.Path.is_file", return_value=True), \
             patch.object(ssl.SSLContext, "load_verify_locations") as load:
            self.assertIs(https_context(), context)
        load.assert_called_once_with(cafile="/etc/ssl/cert.pem")
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)

    def test_configured_certificate_bundle_is_preserved(self):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with patch("wikibase.ssl.create_default_context", return_value=context), \
             patch("wikibase.ssl.get_default_verify_paths", return_value=SimpleNamespace(cafile="configured.pem", capath=None)), \
             patch("wikibase.sys.platform", "darwin"), \
             patch.object(ssl.SSLContext, "load_verify_locations") as load:
            self.assertIs(https_context(), context)
        load.assert_not_called()

    def test_transport_errors_distinguish_login_from_uncertain_writes_without_leaking_secrets(self):
        client = Client.__new__(Client)
        client.opener = Mock()
        for action, post, error, expected in [
            ("login", True, urllib.error.URLError(ssl.SSLCertVerificationError("private detail")), "HTTPS certificate"),
            ("query", False, urllib.error.URLError("private detail"), "could not be reached"),
            ("edit", True, TimeoutError("private detail"), "A write may have succeeded"),
            ("login", True, urllib.error.HTTPError("private detail", 503, "private detail", {}, None), "HTTP 503"),
        ]:
            with self.subTest(action=action, error=type(error).__name__):
                client.opener.open.side_effect = error
                with self.assertRaises(WikibaseError) as raised:
                    client.request(action, post=post, lgpassword="test-secret")
                message = str(raised.exception)
                self.assertIn(expected, message)
                self.assertNotIn("private detail", message)
                self.assertNotIn("test-secret", message)
                self.assertEqual("A write may have succeeded" in message, action == "edit")

    def test_non_object_or_invalid_json_response_is_actionable(self):
        client = Client.__new__(Client)
        client.opener = Mock()
        for raw in (b"[]", b"<html>unavailable</html>"):
            client.opener.open.return_value = io.BytesIO(raw)
            with self.assertRaisesRegex(WikibaseError, "invalid JSON response"):
                client.request("query")


if __name__ == "__main__":
    unittest.main()
