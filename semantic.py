"""Dependency-free RDF exports of current, visible audit records.

Stable workbench URNs identify records; Wikibase URLs are optional references.
Contributor nodes represent audit-scoped, unverified labels, never verified people.
"""

import json
import re
import uuid
from urllib.parse import quote

NS = "https://gerritq.github.io/phawm-workbench/v2/ontology.ttl#"
RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
RDFS = "http://www.w3.org/2000/01/rdf-schema#"
OWL = "http://www.w3.org/2002/07/owl#"
XSD = "http://www.w3.org/2001/XMLSchema#"
DCT = "http://purl.org/dc/terms/"
PROV = "http://www.w3.org/ns/prov#"
CLASSES = {
    "request": "EvaluationRequest",
    "tool": "Tool", "audit": "Audit", "observation": "Observation", "evidence": "Evidence",
    "effect": "Effect", "thread": "Discussion", "comment": "Comment", "criterion": "Criterion",
    "evaluation": "Evaluation", "finding": "Finding", "recommendation": "Recommendation", "response": "Response",
}
RELATIONS = {
    "request_id": ("forRequest", "EvaluationRequest"), "evaluation_ids": ("hasEvaluation", "Evaluation"),
    "tool_id": ("auditsTool", "Tool"), "observation_id": ("hasObservation", "Observation"),
    "observation_ids": ("hasObservation", "Observation"), "effect_id": ("hasEffect", "Effect"),
    "effect_ids": ("hasEffect", "Effect"), "evidence_ids": ("hasEvidence", "Evidence"),
    "thread_id": ("hasDiscussion", "Discussion"), "thread_ids": ("hasDiscussion", "Discussion"),
    "finding_ids": ("hasFinding", "Finding"), "criterion_id": ("hasCriterion", "Criterion"),
    "recommendation_id": ("hasRecommendation", "Recommendation"), "reply_to": ("replyTo", "Comment"),
}
TEXT_FIELDS = """version maintainer status project language community policies workflow topic affected_groups
    occurrence valence evidence_type content source_version captured_at claim_id stance metric_type threshold
    method result uncertainty dissent target resulting_status attachment_name attachment_mime attachment_sha256
    attachment_creator attachment_created_at attachment_note""".split()
SCALARS = {key: XSD + "string" for key in TEXT_FIELDS}
SCALARS.update({"synthetic": XSD + "boolean", "likelihood": XSD + "double", "magnitude": XSD + "double",
                "attachment_size": XSD + "integer", "url": XSD + "anyURI", "attachment_url": XSD + "anyURI",
                "attachment_page": XSD + "anyURI"})


def iri(value):
    return {"@id": value}


def literal(value, datatype=None):
    if datatype is None:
        datatype = XSD + ("boolean" if isinstance(value, bool) else "integer" if isinstance(value, int) else
                          "double" if isinstance(value, float) else "string")
    return {"@value": value, "@type": datatype}


def record_iri(identifier):
    return "urn:phawm:record:" + quote(identifier, safe="")


def auditor_iri(audit_id, label):
    # Same label is stable within an audit; never merge people across audits by name.
    return "urn:phawm:auditor:" + str(uuid.uuid5(uuid.NAMESPACE_URL, record_iri(audit_id) + "\n" + label))


def ontology_graph():
    triples = []
    def add(s, p, o):
        triples.append((s, p, o))
    ontology = NS[:-1]
    add(ontology, RDF + "type", iri(OWL + "Ontology"))
    add(ontology, OWL + "versionInfo", literal("0.1.0"))
    add(ontology, DCT + "title", literal("PHAWM Community Workbench audit ontology"))
    add(ontology, RDFS + "comment", literal("Pilot vocabulary for audit records, auditing activities and unverified auditor labels. This is a community extension, not an approved upstream PHAWM ontology."))
    classes = {"Record": "An identifiable current audit record.",
               "Auditing": "The ongoing activity of conducting a community audit.",
               "Auditor": "An audit-scoped contributor label; not a verified person or Wikimedia identity.",
               "Attachment": "File metadata, without embedded file bytes."}
    classes.update({name: "A " + name.lower() + " record in the community audit workflow." for name in CLASSES.values()})
    for name, description in classes.items():
        add(NS + name, RDF + "type", iri(OWL + "Class"))
        add(NS + name, RDFS + "label", literal(name))
        add(NS + name, RDFS + "comment", literal(description))
        parent = PROV + ("Activity" if name == "Auditing" else "Agent" if name == "Auditor" else "Entity") if name in {"Record", "Auditing", "Auditor", "Attachment"} else NS + "Record"
        add(NS + name, RDFS + "subClassOf", iri(parent))
    add(NS + "Audit", RDFS + "subClassOf", iri(PROV + "Collection"))
    properties = {name: (OWL + "ObjectProperty", NS + target) for name, target in RELATIONS.values()}
    properties.update({"inAudit": (OWL + "ObjectProperty", NS + "Audit"),
                       "hasRecord": (OWL + "ObjectProperty", NS + "Record"),
                       "hasAttachment": (OWL + "ObjectProperty", NS + "Attachment"),
                       "participatedIn": (OWL + "ObjectProperty", NS + "Auditing")})
    properties.update({key: (OWL + "DatatypeProperty", datatype) for key, datatype in SCALARS.items()})
    properties.update({"identityStatus": (OWL + "DatatypeProperty", XSD + "string"),
                       "revision": (OWL + "DatatypeProperty", XSD + "integer"),
                       "filename": (OWL + "DatatypeProperty", XSD + "string"),
                       "mimeType": (OWL + "DatatypeProperty", XSD + "string"),
                       "sha256": (OWL + "DatatypeProperty", XSD + "string"),
                       "byteSize": (OWL + "DatatypeProperty", XSD + "integer")})
    for name, (kind, target) in sorted(properties.items()):
        add(NS + name, RDF + "type", iri(kind))
        add(NS + name, RDFS + "label", literal(re.sub(r"([a-z])([A-Z])", r"\1 \2", name).replace("_", " ")))
        add(NS + name, RDFS + "range", iri(target))
    return triples


def audit_graph(records, audit_id, history=(), files=(), wikibase_links=None, wikibase_origin=None):
    audit = next((r for r in records if r["id"] == audit_id and r["kind"] == "audit"), None)
    if not audit or audit["data"].get("moderation") == "hidden":
        raise ValueError("Select a visible audit for semantic export")
    selected = [r for r in records if (r["id"] in {audit_id, audit["data"]["tool_id"]} or r.get("audit_id") == audit_id)
                and r["kind"] in CLASSES and r["data"].get("moderation") != "hidden"]
    ids = {r["id"] for r in selected}
    triples = []
    def add(s, p, o):
        triple = (s, p, o)
        if triple not in triples:
            triples.append(triple)
    activity = "urn:phawm:auditing:" + quote(audit_id, safe="")
    add(activity, RDF + "type", iri(NS + "Auditing"))
    add(activity, PROV + "generated", iri(record_iri(audit_id)))
    add(record_iri(audit_id), DCT + "conformsTo", iri(NS[:-1]))
    latest = {}
    for entry in history:
        key = entry["record_id"]
        if key in ids and entry["snapshot"]["revision"] >= latest.get(key, {}).get("snapshot", {}).get("revision", 0):
            latest[key] = entry
    def contributor(label):
        identifier = auditor_iri(audit_id, label)
        add(identifier, RDF + "type", iri(NS + "Auditor"))
        add(identifier, RDFS + "label", literal(label))
        add(identifier, NS + "identityStatus", literal("Unverified local label"))
        add(identifier, NS + "participatedIn", iri(activity))
        add(activity, PROV + "wasAssociatedWith", iri(identifier))
        return identifier
    for record in selected:
        subject = record_iri(record["id"])
        data = record["data"]
        add(subject, RDF + "type", iri(NS + CLASSES[record["kind"]]))
        add(subject, DCT + "identifier", literal(record["id"]))
        add(subject, DCT + "title", literal(data["title"]))
        if data.get("description"):
            add(subject, DCT + "description", literal(data["description"]))
        add(subject, DCT + "creator", iri(contributor(record["created_by"])))
        add(subject, DCT + "created", literal(record["created_at"], XSD + "dateTime"))
        add(subject, DCT + "modified", literal(record["updated_at"], XSD + "dateTime"))
        add(subject, NS + "revision", literal(record["revision"]))
        if record["id"] in latest:
            add(subject, DCT + "contributor", iri(contributor(latest[record["id"]]["actor"])))
        if record.get("audit_id") == audit_id:
            add(subject, NS + "inAudit", iri(record_iri(audit_id)))
            add(record_iri(audit_id), NS + "hasRecord", iri(subject))
            add(record_iri(audit_id), PROV + "hadMember", iri(subject))
        for field, (predicate, _) in RELATIONS.items():
            values = data.get(field, [])
            for value in values if isinstance(values, list) else [values]:
                if value in ids:
                    add(subject, NS + predicate, iri(record_iri(value)))
        for field, datatype in SCALARS.items():
            if data.get(field) is not None:
                add(subject, NS + field, literal(data[field], datatype))
        file = next((f for f in files if f["id"] == data.get("file_id")), None)
        checksum = file["sha256"] if file else data.get("attachment_sha256")
        if checksum:
            attachment = "urn:phawm:attachment:" + quote(checksum, safe="")
            add(subject, NS + "hasAttachment", iri(attachment))
            add(attachment, RDF + "type", iri(NS + "Attachment"))
            add(attachment, NS + "sha256", literal(checksum))
            metadata = {"filename": file["name"] if file else data.get("attachment_name"),
                        "mimeType": file["mime"] if file else data.get("attachment_mime"),
                        "byteSize": file.get("size") if file else data.get("attachment_size")}
            for key, value in metadata.items():
                if value is not None:
                    add(attachment, NS + key, literal(value))
        mapping = (wikibase_links or {}).get(record["id"], {})
        if wikibase_origin and re.fullmatch(r"Q[1-9][0-9]*", mapping.get("qid", "")):
            add(subject, RDFS + "seeAlso", iri(wikibase_origin.rstrip("/") + "/entity/" + mapping["qid"]))
    return triples


def turtle(triples):
    def term(node):
        if "@id" in node:
            # Escape forbidden IRIREF characters, including an attempted closing bracket.
            return "<" + "".join(f"\\u{ord(c):04X}" if ord(c) <= 32 or c in '<>"{}|^`\\' else c for c in node["@id"]) + ">"
        value = node["@value"]
        if isinstance(value, bool):
            value = "true" if value else "false"
        return json.dumps(str(value), ensure_ascii=False) + "^^" + term(iri(node["@type"]))
    return "# PHAWM Community Workbench RDF; current visible records, unverified identities.\n" + "\n".join(
        f"{term(iri(s))} {term(iri(p))} {term(o)} ." for s, p, o in triples) + "\n"


def jsonld(triples):
    nodes = {}
    for s, p, o in triples:
        node = nodes.setdefault(s, {"@id": s})
        key, value = ("@type", o["@id"]) if p == RDF + "type" else (p, o)
        values = node.setdefault(key, [])
        if value not in values:
            values.append(value)
    # Expanded JSON-LD needs no remote context or network access to parse.
    return json.dumps(list(nodes.values()), ensure_ascii=False, indent=2) + "\n"
