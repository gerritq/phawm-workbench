# Core objectives and remaining work

Reviewed on 1 December 2026 against [Community Workbench Spec.docx](docs/Community%20Workbench%20Spec.docx), especially Purpose and scope, Functional requirements, Non-functional requirements, and Wikibase integration specification. Implementation evidence is in [server.py](server.py), [static/app.js](static/app.js), [wikibase.py](wikibase.py), [schema.json](schema.json), and [tests](tests/).

The main audit workflow is supported in the local pilot. Shared binary evidence is blocked on the current sandbox. Verified contributor identities and a shared community-facing deployment are not implemented. Several full-specification requirements remain beyond the agreed English-language, local pilot.

“Supported locally” below means there is an implementation, not that the requirement has passed a real community acceptance study. The 62 automated tests are useful checks of the application and connector; they do not establish full specification compliance, accessibility conformance, or real ProVe performance.

A separate browse-only static demo was added on 3 December 2026, using a fresh fictional seed and no live API. It can be published independently of the local pilot. This provides an interface demonstration, while shared editing, verified identities, and reviewing real audit contributions remain separate work. See [the demo instructions](README.md#browse-only-colleague-demo).

## The ten core objectives

These objectives come from the spec's Purpose and scope. Its separate Core/Desirable labels apply to the functional requirements listed later.

| Objective | Current position | Remaining work |
| --- | --- | --- |
| Record observations about an AI tool | Supported locally. Observations can start without evidence or effects and retain edit history. | Validate the short contribution flow with actual Wikidata participants. |
| Attach or link supporting evidence | URLs, text, references, and local files are supported; evidence belongs to one observation, which can have several evidence records. | **Blocked for shared files:** connect an approved file host or use an upload-enabled Wikibase deployment. See the explanation below. |
| Describe project, language, policy, and workflow context | Supported through audit and observation fields, including community and affected groups. | No identified missing basic field for this objective. |
| Identify benefits, harms, trade-offs, and affected groups | Helpful/harmful and actual/potential effects, likelihood, magnitude, and affected groups are supported. Trade-offs can be explained in descriptions, discussions, and findings alongside linked benefits and harms. | There is no dedicated trade-off comparison view. The spec does not require a separate trade-off entity; this is a possible usability improvement, not automatically a missing Core feature. |
| Discuss interpretations and implications | Native observation-linked threads, replies, support, disagreement, uncertainty, and alternative interpretations are supported. | Validate the discussion workflow with participants; evidence uses its observation's discussions. |
| Combine different people's contributions over time | Linked records, continuous audits, edit history, Wikibase publishing, and explicit pull/conflict handling exist. | **Partial:** local participant names are unverified; there is no Wikimedia OAuth or shared web deployment for independent contributors. |
| Define and apply evaluation criteria | Qualitative/quantitative criteria, thresholds, methods, and human assessment results are supported. | Confirm the provisional magnitude scale and exchange mapping with PHAWM before claiming interoperable assessments. Automated assessment is not required by this objective. |
| Develop findings and recommendations | Findings require supporting observations and evidence; uncertainty, dissent, recommendations, responses, and status changes are supported. | No identified missing basic local workflow. |
| Communicate findings to communities, developers, and decision-makers | Dated local reports, print-to-PDF, JSON/CSV exports, and public Wikibase contribution links are available. | **Partial:** reports and the workbench interface are local. Agree how findings enter existing community processes and provide a stable, accessible way for intended recipients to review them. There is no notification or community-posting integration. |
| Retain a transparent record of evidence, discussion, and responses | Local revision history, audit activity, response/status history, and synced contribution/history pages exist. | **Partial for community use:** contributor attribution is not verified; file evidence is not shared; suppression and long-term operational stewardship remain unresolved. |

## Functional requirements marked Core

The document labels 32 functional requirements Core. The following is a code review of their basic workflow coverage, not a count of acceptance-tested requirements.

| Requirement IDs | Coverage |
| --- | --- |
| FR-1.1–FR-1.4 | Audit creation, scope, continuous participation, and multiple audits are supported locally. |
| FR-2.1–FR-2.2 | Observation creation/editing and history are supported. |
| FR-2.3–FR-2.4 | **Partial:** multiple evidence records, evidence types, links/text, and local attachments work. Publishing binary evidence to this sandbox is blocked. |
| FR-2.5–FR-2.6 | Evidence-to-observation relationships and contextual information are supported. |
| FR-3.1–FR-3.5 | Discussion, evidence discussion through observations, disagreement, alternative interpretations, and history are supported. |
| FR-4.1–FR-4.7 | Effects, benefits, harms, narrative trade-offs, affected groups, criteria, and human results are supported at pilot level. |
| FR-5.1–FR-5.6 | Findings, supporting evidence, uncertainty, dissent, and linked recommendations are supported. |
| FR-6.1–FR-6.2; FR-6.4–FR-6.5 | Responses, recommendation status, audit history, and revision history are supported. Attribution remains subject to the identity gap below. |

Search (FR-2.7), report generation (FR-6.3), and machine-readable export (FR-6.7) are labelled **Desirable** in the spec and already have local implementations. They should not be listed as missing Core functions.

## Why shared file uploads are unavailable

**Status: blocked by the sandbox's site configuration, not by a missing attachment form or an incorrect bot-password grant.**

The configured instance is [phawm-sandbox.wikibase.cloud](https://phawm-sandbox.wikibase.cloud/wiki/Main_Page). A read-only [site-info API check](https://phawm-sandbox.wikibase.cloud/w/api.php?action=query&meta=siteinfo&siprop=general&format=json&formatversion=2) on 1 December 2026 returned `uploadsenabled: false`. Earlier live upload verification returned `uploaddisabled`; [Special:Upload](https://phawm-sandbox.wikibase.cloud/wiki/Special:Upload) also reported uploads disabled.

The bot credential has the upload grant, but an account grant cannot override a site-wide disablement. The instance can still create/edit Items and Properties. Advertised file extensions or maximum upload sizes do not demonstrate that uploads are enabled. This finding concerns this sandbox, not every Wikibase installation.

- **Works now:** attaching files locally, retaining their bytes in SQLite/backups, and adding evidence as text or external URLs.
- **Implemented but not live-verified on this sandbox:** native publishing of PNG/JPG/PDF files up to 5 MB, with checksum checks, provenance, revision handling, and retries. Connector fixtures cover this path; no binary file has been successfully published here.
- **Not implemented:** an institutional or other external storage adapter. The storage choice is awaiting clarification. University-managed storage is one possible option if it offers suitable links and access for the intended audience.
- **To unblock:** choose an approved shared storage service and integrate it, or obtain an upload-enabled deployment/provider configuration. Then test upload, access from another client, provenance, retry, and history end to end.

Until then, FR-2.3 / FR-2.4 are complete only for the supported local/link/text paths, and remain partial for shared binary evidence. Files are retained locally when remote publishing fails. Some attachment-related sync plans are blocked before contribution writes; a failed sync must not be described as successful file publication.

## Other full-specification gaps

These include non-functional requirements and deployment expectations, rather than additional missing Core-labelled forms.

| Gap | Spec reference | What remains |
| --- | --- | --- |
| Verified contributor identity | NFR-5; Authentication; objectives on collaboration and traceability | Implement Wikimedia OAuth and verified attribution. Admin1's saved bot login authenticates the connector; typed local participant labels are still unverified, and remote edits use the bot account. |
| Shared participation and communication | Purpose and scope; DP-1, DP-7, DP-9; NFR-2, NFR-12 | A shared deployment and an agreed route into community review processes. **Deferred by the current local-only pilot choice.** Public Wikibase Items do not make the local interface or reports remotely accessible. |
| Accessibility and mobile acceptance | NFR-1, NFR-2 | Responsive layouts, labelled controls, visible focus, and native dialogs exist. Complete keyboard, screen-reader, contrast, zoom, and real-device task checks. WCAG 2.2 AA conformance has not been established. A phone cannot use this computer's loopback-only server directly. |
| Multilingual participation | NFR-3; DP-9 | Interface translation, complete right-to-left layouts, and language-specific testing. Unicode content and automatic text direction exist. **English-only UI is the agreed pilot scope.** |
| Moderation and suppression | NFR-7 | Local reporting and hiding exist. Implement appropriate moderator permissions and procedures for confidential removal/suppression across published data, history, files, and copies. Hiding locally does not remove old exports or Wikibase revisions. |
| PHAWM exchange compatibility | NFR-8; Interoperability with PHAWM | Agree the exchange format, community extensions, recommendation semantics, and magnitude scale, then demonstrate a round trip with the upstream platform. Current JSON/CSV exports are documented local formats, not an implemented upstream importer. |
| Long-term operation and primary-store acceptance | NFR-6, NFR-9–NFR-11; Wikibase integration; Sustainability | Wikibase contribution sync and history are implemented, while files, reports, and moderation have local limitations. Verify the intended Wikibase system-of-record workflow across clients and recovery, and document privacy, backup, deployment, administration, release/licensing, and stewardship arrangements before wider use. |

## Suggested next steps

1. Resolve the shared-file storage decision and finish the live FR-2.3 / FR-2.4 verification.
2. Run one real, non-sensitive ProVe example through observation → evidence → discussion/effects → assessment → finding → recommendation → response/history. The existing examples are fictional; they do not establish actual ProVe behaviour.
3. Check the local workflows with Wikidata participants, including keyboard/screen-reader and mobile-layout review.
4. Before expanding beyond the agreed local pilot, implement verified identity and the required moderation controls, agree community review/communication practices, and prepare shared access.
5. Complete the PHAWM exchange agreement and wider language/operational requirements as that scope is adopted.

This review does not require notifications, automatic ProVe ingestion, automated scoring, or automated community decisions as missing Core features. The spec expressly leaves interpretation and decisions with participants.

## Semantic web feedback (4 December 2026)

Implemented: a pilot RDFS/OWL audit vocabulary and per-audit Turtle/JSON-LD export of visible current records, linked evidence, metadata and audit-scoped unverified auditor nodes. Available locally and for the fictional static demo; see [model and export scope](docs/SEMANTIC_EXPORT.md). Remaining: agreement with PHAWM maintainers on the vocabulary, verified contributor identity, full revision-provenance RDF, and any SHACL/inference or RDF import requirements. Auditor nodes are derived exports; separate auditor Items have not been created in the sandbox. Shared file hosting remains blocked by the sandbox upload configuration described above.
