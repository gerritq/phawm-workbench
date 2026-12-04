import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from semantic import NS, DCT, PROV, RDF, RDFS, XSD, audit_graph, auditor_iri, iri, jsonld, ontology_graph, record_iri, turtle
from server import Handler, Store, ThreadingHTTPServer

try:
    import rdflib
    from rdflib.compare import isomorphic
except ImportError:
    rdflib = None


class SemanticTests(unittest.TestCase):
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

    def graph(self, **kwargs):
        records = self.store.records()
        history = [h for r in records for h in self.store.history(r["id"])]
        return audit_graph(records, self.audit["id"], history, **kwargs)

    def test_relationships_numeric_types_and_unverified_auditors(self):
        graph = self.graph()
        finding = record_iri(self.kind("finding")["id"])
        evidence = record_iri(self.kind("evidence")["id"])
        self.assertIn((finding, NS + "hasEvidence", iri(evidence)), graph)
        self.assertIn((record_iri(self.audit["id"]), NS + "hasRecord", iri(finding)), graph)
        self.assertTrue(any(p == NS + "likelihood" and o["@type"] == XSD + "double" for _, p, o in graph))
        agent = auditor_iri(self.audit["id"], "Fictional example")
        self.assertIn((agent, RDF + "type", iri(NS + "Auditor")), graph)
        self.assertIn((agent, NS + "identityStatus", {"@value": "Unverified local label", "@type": XSD + "string"}), graph)
        self.assertTrue(any(s == agent and p == NS + "participatedIn" for s, p, _ in graph))

    def test_creator_and_latest_editor_are_distinct(self):
        observation = self.kind("observation")
        self.store.save("observation", self.audit["id"], dict(observation["data"], description="Edited"), "New contributor", observation["id"], 1)
        graph = self.graph()
        subject = record_iri(observation["id"])
        self.assertIn((subject, DCT + "creator", iri(auditor_iri(self.audit["id"], "Fictional example"))), graph)
        self.assertIn((subject, DCT + "contributor", iri(auditor_iri(self.audit["id"], "New contributor"))), graph)

    def test_no_hidden_flags_other_audits_or_dangling_record_links(self):
        evidence = self.kind("evidence")
        self.store.save("evidence", self.audit["id"], dict(evidence["data"], moderation="hidden", content="HIDDEN-CANARY"), "PRIVATE-EDITOR", evidence["id"], 1, "moderated")
        self.store.save("flag", self.audit["id"], {"title": "FLAG-CANARY", "description": "Private moderation", "target_id": evidence["id"], "status": "Open"}, "MODERATOR-CANARY")
        tool = self.store.save("tool", None, {"title": "OTHER-TOOL", "description": "Other version", "version": "2"}, "OTHER-CREATOR")
        other = self.store.save("audit", None, {"title": "OTHER-AUDIT-CANARY", "description": "Other scope", "tool_id": tool["id"], "status": "Active"}, "OTHER-CREATOR")
        self.store.save("observation", other["id"], {"title": "OTHER-OBSERVATION", "description": "Other"}, "OTHER-CREATOR")
        exported = turtle(self.graph())
        for value in (evidence["id"], "HIDDEN-CANARY", "PRIVATE-EDITOR", "FLAG-CANARY", "MODERATOR-CANARY", "OTHER-AUDIT-CANARY", "OTHER-CREATOR", "OTHER-OBSERVATION"):
            self.assertNotIn(value, exported)
        graph = self.graph()
        subjects = {s for s, _, _ in graph}
        for _, _, obj in graph:
            if obj.get("@id", "").startswith("urn:phawm:record:"):
                self.assertIn(obj["@id"], subjects)

    def test_hidden_or_missing_audit_is_refused(self):
        with self.assertRaises(ValueError):
            audit_graph(self.store.records(), "missing")
        self.store.save("audit", None, dict(self.audit["data"], moderation="hidden"), "A", self.audit["id"], 1, "moderated")
        with self.assertRaises(ValueError):
            self.graph()

    def test_stable_ids_survive_wikibase_migration_and_names_do_not_merge_across_audits(self):
        links = {self.audit["id"]: {"qid": "Q42"}}
        first = self.graph(wikibase_links=links, wikibase_origin="https://old.example")
        second = self.graph(wikibase_links=links, wikibase_origin="https://new.example")
        self.assertEqual([(s, p, o) for s, p, o in first if p != RDFS + "seeAlso"],
                         [(s, p, o) for s, p, o in second if p != RDFS + "seeAlso"])
        self.assertNotEqual(auditor_iri("audit-a", "Sam"), auditor_iri("audit-b", "Sam"))
        self.assertFalse(any(p.endswith("sameAs") for _, p, _ in first))

    def test_local_attachment_exports_metadata_without_file_bytes_or_fake_url(self):
        evidence = self.kind("evidence")
        with self.store.db:
            self.store.db.execute("INSERT INTO files VALUES (?, ?, ?, ?, ?, ?, ?)", ("file-test", "test.png", "image/png", b"BINARY-CANARY", "a" * 64, "A", evidence["created_at"]))
        self.store.save("evidence", self.audit["id"], dict(evidence["data"], file_id="file-test"), "A", evidence["id"], 1)
        files = [{"id": "file-test", "name": "test.png", "mime": "image/png", "sha256": "a" * 64, "size": 42, "content": b"BINARY-CANARY"}]
        exported = turtle(self.graph(files=files))
        self.assertIn("test.png", exported)
        self.assertIn("urn:phawm:attachment:" + "a" * 64, exported)
        self.assertNotIn("BINARY-CANARY", exported)
        self.assertNotIn("127.0.0.1", exported)

    @unittest.skipIf(rdflib is None, "Install requirements-dev.txt for independent RDF parsing")
    def test_real_parsers_agree_on_turtle_jsonld_and_sparql_audit_paths(self):
        observation = self.kind("observation")
        tricky = 'Unicode مثال 🙂; "quoted" \\ newline\n tab\t <tag>\r\b\f'
        self.store.save("observation", self.audit["id"], dict(observation["data"], description=tricky), "A", observation["id"], 1)
        triples = self.graph()
        ttl = rdflib.Graph().parse(data=turtle(triples), format="turtle")
        ld = rdflib.Graph().parse(data=jsonld(triples), format="json-ld")
        self.assertTrue(isomorphic(ttl, ld))
        self.assertEqual(str(ttl.value(rdflib.URIRef(record_iri(observation["id"])), rdflib.URIRef(DCT + "description"))), tricky)
        query = f'SELECT ?e WHERE {{ <{record_iri(self.audit["id"])}> <{NS}hasRecord> ?f . ?f a <{NS}Finding> ; <{NS}hasEvidence> ?e . }}'
        self.assertEqual(len(list(ttl.query(query))), 1)
        ontology = rdflib.Graph().parse(data=turtle(ontology_graph()), format="turtle")
        self.assertTrue((rdflib.URIRef(NS + "Auditing"), rdflib.URIRef(RDFS + "subClassOf"), rdflib.URIRef(PROV + "Activity")) in ontology)
        defined = {s for s, _, _ in ontology}
        for s, p, o in ttl:
            for term in (p, o if p == rdflib.RDF.type else p):
                if str(term).startswith(NS):
                    self.assertIn(term, defined)

    def test_http_exports_content_types_scope_and_ontology(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.store = self.store
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for path, expected, mime in [
                ("/api/export?format=ttl&audit=" + self.audit["id"], 200, "text/turtle"),
                ("/api/export?format=jsonld&audit=" + self.audit["id"], 200, "application/ld+json"),
                ("/ontology.ttl", 200, "text/turtle"),
                ("/api/export?format=ttl&audit=missing", 400, "application/json"),
                ("/api/export?format=jsonld", 400, "application/json"),
            ]:
                connection = http.client.HTTPConnection("127.0.0.1", server.server_port)
                connection.request("GET", path)
                response = connection.getresponse()
                body = response.read().decode()
                self.assertEqual(response.status, expected)
                self.assertTrue(response.getheader("Content-Type").startswith(mime))
                if mime == "application/ld+json":
                    self.assertIsInstance(json.loads(body), list)
                connection.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    unittest.main()
