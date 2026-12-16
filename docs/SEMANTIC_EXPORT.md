# Audit ontology and semantic exports

The workbench exports **current visible records for one selected audit** as RDF
Turtle (`.ttl`) and expanded JSON-LD (`.jsonld`). Both formats describe the same
graph. Download them under **Reports & export → Semantic web data**. The public
read-only demo offers the same formats for its fictional example.

## Vocabulary, version 0.1.0

Namespace: `https://gerritq.github.io/phawm-workbench/v2/ontology.ttl#`

The downloadable [ontology](ontology.ttl) defines OWL classes and properties with
RDFS labels, comments and ranges. This is a pilot community vocabulary, **not an
approved upstream PHAWM ontology**. Standard terms reuse
[Dublin Core](https://www.dublincore.org/specifications/dublin-core/dcmi-terms/)
and [W3C PROV-O](https://www.w3.org/TR/prov-o/).

- **Audit** is the audit record and a PROV collection of contributions.
- **Auditing** is the ongoing PROV activity that produces the audit.
- **Auditor** is an audit-scoped, **unverified contributor label**, modelled as a
  PROV Agent. It does not assert a verified person, Wikimedia account or formal
  auditor qualification. These nodes are derived from existing attribution;
  they are not new Wikibase user accounts or separately published auditor Items.
- **Tool, Observation, Evidence, Effect, Discussion, Comment, Criterion,
  Evaluation, Finding, Recommendation and Response** are linked record classes.
- **Attachment** describes a file's checksum, name, MIME type and byte size when
  available. Exports never embed file bytes or invent a public URL for local files.

`Audit → hasRecord → Finding → hasEvidence → Evidence` is an example query path.
Records also link through `inAudit`, `auditsTool`, `hasObservation`, `hasEffect`,
`hasDiscussion`, `hasCriterion`, `hasFinding`, `hasRecommendation` and `replyTo`.
Current scalar fields have declared datatype properties. Likelihood/magnitude
are numbers, not inferred scores. Descriptive disagreements and uncertainty
remain text. `synthetic=true` identifies the fictional seed records.

`dcterms:creator` retains the original label; `dcterms:contributor` identifies the
latest revision's actor when history is available. Creation/modification dates
and current revision numbers are included. This is a current-state export,
**not a complete provenance or revision-history archive**. JSON backups retain
full history and file bytes.

V2 adds EvaluationRequest, forRequest and hasEvaluation. An assessment requires a criterion and may refer directly to the selected tool workspace without an effect.

## Identifiers and a future Wikibase server

Record IDs use `urn:phawm:record:<existing-workbench-id>`. Auditing IDs derive
from the audit ID. Auditor IDs use UUIDv5 over the audit ID and exact local label;
labels are not merged across audits. Identical labels within one audit represent
one unverified label, not proof of one person. Attachment IDs use SHA-256.

These identifiers do not depend on a Wikibase hostname or its Q/P IDs. Preserve
the existing workbench records and IDs during migration. The converter accepts
Wikibase mappings and an origin separately. Published records carry
`rdfs:seeAlso` links to their mapped Wikibase Items; **no `owl:sameAs` identity or
synchronisation equivalence is asserted**. An Item may lag behind pending local
edits. After migration, update the connector's server configuration and mapping
receipts; the workbench URNs remain unchanged. This feature does not migrate a
Wikibase server or make the existing sandbox connector a generic server setup.

The vocabulary is hosted with the demo, separately from the database server.
Keep that namespace stable if the Wikibase address changes. A future
project-owned namespace requires an explicit vocabulary migration/version plan.

## Scope and HTTP access

- `GET /ontology.ttl`: ontology definition, without audit data.
- `GET /api/export?format=ttl&audit=<audit-id>`: selected audit as Turtle.
- `GET /api/export?format=jsonld&audit=<audit-id>`: same graph as JSON-LD.

No login or Wikibase connection is needed for these local read-only downloads.
The normal loopback-only host checks still apply. Missing or hidden audits are
refused. Hidden records, moderation flags and other audits are excluded; links
to excluded records are omitted. Review visible free text before sharing: it
may itself quote other records. Downloads cannot retract previously shared data.
No credential, session, database dump or file byte is included.

The ontology is an RDFS/OWL vocabulary, not a SHACL validation ruleset or an
OWL inference service. Native Wikibase RDF is a separate representation; this
export gives the workbench a consistent domain vocabulary over its current data.

## Independent validation

Runtime code has no new dependencies. Optional parser checks use RDFLib:

```sh
python3 -m venv /tmp/phawm-rdf-tests
/tmp/phawm-rdf-tests/bin/pip install -r requirements-dev.txt
/tmp/phawm-rdf-tests/bin/python -m unittest discover -s tests -v
node tests/test_preview.js
```

Tests parse Turtle and JSON-LD independently, compare their RDF graphs, query a
finding/evidence path with SPARQL, and check typing, attribution, hidden-content
exclusion, audit isolation, attachments, HTTP downloads and stable IDs across
server changes. Without RDFLib only the independent parser test is skipped.
