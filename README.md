# PHAWM AI Evaluation Workbench · V2

A runnable English-language pilot for Wikidata contributors evaluating AI tools. Python's standard library serves the application and stores records in SQLite. No package installation, database service, cloud account or ProVe model installation is required.

See [Core objectives and remaining work](README_CORE_GAPS.md) for the specification review, requirement coverage, pilot scope, and the shared-file upload blocker.

The interface and reports use PHAWM's official logo and violet, lilac, and cyan palette. See [Branding](docs/BRANDING.md) for the source assets and colour references.

## December 16 feedback

See [Elena’s notes](docs/PHAWM_Workbench_Feedback%20Elena%20December%2016.docx). In the selected tool workspace, open Evaluations → Requests, then define a criterion and contribute a human assessment. Effects and evidence are optional. A request can receive multiple assessments. Discussions and recommendations can cite assessments directly. The activity tab includes all work in the selected workspace. Requests are recorded locally without notifications.

V2 has its own data directory and Wikibase registry. Keep V1 and V2 databases separate. The underlying audit identifier is retained for data compatibility. Only the local application supports writes. The public demo uses generated examples, so individual example links may change on rebuild.

## Repository contents

The repository contains the application, tests, specification, and preview images. Local databases and their attachments, session state, generated working files, and archived ZIP copies are excluded by `.gitignore`. Saved bot credentials remain in the local macOS Keychain. A fresh checkout starts with the fictional example and requires its own Wikibase connection.

Before committing additional files, check their sizes. GitHub rejects ordinary Git files larger than 100 MiB and warns above 50 MiB; see [GitHub's file-size limits](https://docs.github.com/en/repositories/working-with-files/managing-large-files/about-large-files-on-github). Use separate storage for large evidence files and retain a link in the audit.

## Run

Use Python 3.9 or newer:

```sh
python3 server.py
```

Then open <http://127.0.0.1:8766>. On this Mac you can also double-click `start.command`. Keep its terminal open; Ctrl+C stops the server. Restarting retains saved records. If the port is already in use, use `python3 server.py --port 8766` and open the printed address.

The Wikibase connector verifies HTTPS certificates. On macOS, if Python has no configured certificate bundle or directory, it uses the system bundle at `/etc/ssl/cert.pem`. Certificate and hostname checks remain enabled. If that bundle is unavailable, complete the Python installation using its `Install Certificates.command`, then restart the workbench. A connection error before login is separate from a Keychain save error.

The server binds only to `127.0.0.1`. This pilot is for trusted participants taking turns on one computer, or using separate browser profiles on that computer. Other computers cannot connect. Simultaneous edits are checked against the record revision; stale saves return a conflict rather than overwriting newer content.

Click **Choose participant**, enter `Admin1` or another local name, and select **Use this local name**. This is a display label, not Wikimedia or Wikibase authentication. Changing the name does not change earlier attribution. Anyone able to use the server can edit, moderate, read history and export the database.

## Browse-only colleague demo

A separate static demo can be hosted on GitHub Pages. It contains two fictional examples with separate reports. Visitors can browse, search, follow links, and inspect history; they cannot sign in, edit, upload, moderate, connect to Wikibase, or publish. The demo has no Python API server and never reads the live `data/` directory or macOS Keychain.

Build and check it locally:

```sh
python3 scripts/build_preview.py
python3 -m http.server 8877 --bind 127.0.0.1 --directory preview
```

Open <http://127.0.0.1:8877>. The generated `preview/` folder is ignored by Git on the source branch. Publish only its contents under `v2/` on the `gh-pages` branch, then select that branch and `/ (root)` in the repository's **Settings → Pages**. The published demo is public and contains fictional examples only. It is separate from the local pilot and does not display later local edits automatically. Relative asset paths support the GitHub Pages project URL.

Preview-specific checks:

```sh
python3 -m unittest discover -s tests -p test_preview.py
node tests/test_preview.js
```

## The initial example

The first run adds two **fictional examples** (ProVe and Label Lens) and its linked evidence, effect, discussion/comment, criterion/evaluation, finding, recommendation and response. Every seeded record is marked synthetic. Nothing in that case is an assertion about real ProVe performance or a statement by an actual developer. New contributions are real local pilot records unless you check the fictional/test checkbox.

The ProVe tool record pins the latest `main` commit verified on 1 December 2026:

- ProVe: `a22ce2e382fdf9420edff5cb95696544a3075ca3`
- PHAWM schema reference: `f5c8c223326456c716efb797737c82e78375b9c6`

These are source snapshots, not a claim about the version of a running deployment. When real outputs are available, record the actual processing version, task identifier and capture date in the evidence. No live ProVe requests are made.

## Try the workflow

1. Record an observation. Title and description are sufficient; optional context is expandable. Evidence and effects can be added later by another participant.
2. Open it to add evidence (URL, text or file), an actual/potential benefit or harm, and a discussion. Discussion threads can link multiple observations; comments support replies and different interpretations.
3. Define evaluation criteria and record human assessments against effects. Enter likelihood and magnitude explicitly on the provisional 0–1 scales. No combined risk score or automated conclusion is produced.
4. Create a finding linked to supporting observations and their evidence. Record uncertainty, dissent and contributing discussions.
5. Add recommendations linked to one or more findings. A new response records its author/date and updates the recommendation's current status atomically, retaining both revisions. To record a subsequent status, add another response. Earlier response status fields cannot be rewritten.
6. Inspect revision history or audit activity. Search/filter each contribution list.
7. Create a dated report in **Reports & export**. Reports are frozen snapshots; audits stay open. Open a report and use the browser's Print command to save a PDF.
8. Report problematic content from a record. In **Pilot settings**, inspect reports and hide/restore contributions with an explanation.

All core entities can be created and edited. Audits may be Active, Dormant or Archived. Archived audits remain readable; reopen them before contributing. Only one Active audit is allowed for each tool record; create a new tool/version record for a substantially changed version.

## Data and backups

The default database is `data/workbench.sqlite3`, with uploads stored as blobs in that same database. Sessions, sync receipts and the automatic-sync preference are also stored locally. After you connect and publish, contribution text, graph relationships and original local history are sent to the configured Wikibase sandbox. Remote session cookies stay in process memory. If you select **Keep me connected on this Mac**, the bot username/password is saved in macOS Keychain, scoped to this sandbox and local data directory. Otherwise the credential is not retained. Passwords never enter SQLite, project files, browser storage or exports. The local, unverified participant-name cookie lasts 30 days and refreshes when you return. Clicking external source links opens the destination in your browser.

**Download JSON** exports every local audit, exact records, links, complete history, immutable reports and base64-encoded attachments. It excludes local session tokens. **Download CSV ZIP** adds a separate CSV per record type and includes the complete JSON backup. Lists are JSON-encoded in CSV cells; formula-like cells are prefixed with an apostrophe for spreadsheet safety.

Restore a JSON backup into a *new, empty* directory:

```sh
python3 server.py --data-dir ./restored-data --restore /absolute/path/community-audit-backup.json --port 8766
```

Do not restore over an existing database. To start a separate blank pilot without the fictional case:

```sh
python3 server.py --data-dir ./blank-data --empty --port 8766
```

Hiding content changes normal visibility, not confidentiality: history, attachments, exports and reports created earlier still retain it. This is not suppression or a secure multi-user service. Review backups and reports before sharing. Use only non-sensitive evidence for this pilot.

## Connect Wikibase

**Shared-file upload blocker — FR-2.3 / FR-2.4 remain partial:** `phawm-sandbox.wikibase.cloud` rejects uploads with `uploaddisabled`, and its Special:Upload page reports that uploads are disabled. A read-only site-info API check on 1 December 2026 confirmed `uploadsenabled: false`. The bot has the upload grant, but it cannot override this site-wide setting. The site's advertised file extensions and maximum size do not mean uploads are enabled. Files can still be attached locally; shared binary attachments need an approved separate file host or an upload-enabled Wikibase deployment. A separate storage adapter is not yet implemented and the storage choice is pending. The native-upload implementation below is tested against fixtures; no live attachment upload has succeeded on this sandbox. See [the gap review](README_CORE_GAPS.md#why-shared-file-uploads-are-unavailable) for the remaining work.

The connector targets only <https://phawm-sandbox.wikibase.cloud>. No server URL can be supplied by an API caller. HTTPS certificate verification stays enabled. No packages are required; the adapter uses the MediaWiki/Wikibase Action API through Python's standard library.

1. Sign in to **your sandbox** as Admin1 and open <https://phawm-sandbox.wikibase.cloud/wiki/Special:BotPasswords>. Use an existing revocable bot password, or create one named `CommunityWorkbench`. Creating credentials is a user action; do not put the password in a chat, source file or shell command.
2. The bot grants must permit reading, editing existing pages, creating/editing/moving pages and creating Wikibase Properties. If the form uses different labels, the necessary effective rights are `read`, `edit`, `createpage`, `property-create` and Item creation/editing. Enable **Upload new files** to publish attachments. Deletion, suppression and user-administration grants are not needed.
3. Open **Pilot settings**, choose a local participant label, then **Connect Admin1 app credential**. Enter the exact generated username (for example `Admin1@CommunityWorkbench`) and bot password. Your main account password is intentionally not accepted.
4. **Connect and check access** verifies the account and permissions. Connecting alone makes no schema or contribution writes. The password is cleared from the form on submission and is not stored in the database, exports or source. Cookies remain in server memory. Select **Keep me connected on this Mac** to save the bot credential in macOS Keychain; leave it unchecked for session-only access. A Keychain failure keeps the current login but explicitly reports that automatic reconnection is off.
5. Select **Review publishing plan**. Inspect the record list and schema. Publishing sends the full contribution text **and imported original history** to a publicly readable sandbox. All existing fictional records remain explicitly marked synthetic.
6. Select **Publish and enable sync**. Properties, type Items and contribution Items are created or reused, and full-text/history pages are written. Progress and errors are shown in settings. Subsequent contribution saves automatically sync while connected. The local save remains available if remote sync fails.
7. Open a contribution and follow its **Wikibase Q…** link to inspect the Item. Text/history is linked from its PHAWM content-page Property. **Pause automatic sync** stops subsequent save-triggered sync jobs; an already-running job completes. **Sign out and forget** drops the in-memory session, disables automatic reconnection and removes this workbench’s Keychain item. If Keychain removal is denied, the app warns you; automatic reconnection remains disabled.
8. On restart, a remembered login is restored in the background from macOS Keychain. Restoring a login only authenticates; it does not publish pending records. An expired session during sync is renewed once from the saved credential before retrying the operation. Revoked credentials, a locked/denied Keychain or network failure show an actionable message and preserve local changes. Session-only access requires reconnecting after restart.

On a trusted personal Mac, remembering a revocable bot credential avoids repeated login. Anyone able to use the local pilot can act through its connected sandbox account. Use session-only access on a shared computer, sign out when finished, or revoke the bot password in the sandbox. Keychain is available only on macOS; other systems retain session-only access.

**Verified on this Mac:** saving the Admin1 bot credential and restoring the login after a normal `start.command` restart both succeeded on 1 December 2026. Restoration authenticated without publishing records. The automated development launcher blocks Keychain writes with OSStatus `100001`, so use the normal launcher. The database retains a non-secret Keychain identifier, allowing the project to move folders on the same Mac without losing the saved login. The credential itself stays in this Mac's Keychain and does not move through OneDrive. Another Mac requires its own login. Never put your Mac password or bot password in a chat.

When the project is stored in OneDrive, run only one local copy of the workbench at a time. Quit it before opening the same project on another computer; OneDrive synchronisation does not coordinate simultaneous SQLite database writes.

For a separate computer or restored local cache, **Pull remote records** loads the registered workbench contributions and their imported history. An empty local database is the clearest way to try this (`--empty` with a new data directory). Remote records must pass the complete graph validation before the import commits. Unsynced local/remote conflicts are refused instead of overwritten.

The sandbox account is verified by MediaWiki. **Original local participant labels remain unverified.** Every remote API edit is attributed to the connected sandbox account, not the typed local name. This is a service-account pilot integration, not Wikimedia single sign-on or authenticated per-contributor editing. Those remain separate work.

## Remote schema, conflict handling and limits

`wikibase.py` declares the actual Property datatypes. `GET /api/wikibase/plan` exposes the reviewable definitions and local contribution list. The remote registry is `PHAWM/CommunityWorkbenchV2/schema`; it stores Property IDs, type Item IDs and stable local-ID-to-QID mappings. Local receipts track both wiki-page and Item revisions.

Each Tool, Audit, Observation, Evidence, Effect, Discussion, Comment, Criterion, Evaluation, Finding, Recommendation and Response is an Item. Links use Item-valued Properties; likelihood/magnitude use dimensionless quantities; creation dates use day-precision Wikibase time values. Short contextual values are queryable strings. Full content, long contextual text and original local revisions, including exact creation timestamps, are preserved losslessly in an escaped JSON document on `PHAWM/CommunityWorkbenchV2/records/<stable-id>`. The wiki's page history preserves subsequent sync revisions, while the document preserves original local revision timestamps and labels.

Sync uses base-revision checks, records remote IDs before continuing and reuses the remote registry on restart. It never clears unrelated claims. If a remote structured claim or label disagrees with its full-text document, or both local and remote content changed, sync stops for review. There is no force-overwrite button. Export a JSON backup and inspect the Item/page history before resolving a conflict. Native Item changes are deliberately not guessed back into the local schema.

On an upload-enabled deployment, PNG/JPG/PDF attachments up to 5 MB publish through the MediaWiki Upload API. This sandbox currently disables that API operation. Each shared filename is derived from the complete SHA-256 checksum. Uploads happen before contribution writes; retry checks the remote SHA-1, size and MIME type and never overwrites a different file. Completed uploads survive retries even if their response or local receipt was lost. Unsupported upload warnings stop for review rather than being automatically ignored. A failed upload retains the local evidence and file, with an error shown in the evidence view.

Each evidence record keeps its original filename, type, byte size, SHA-256, original contributor label and creation date in its portable content/history document. Shared attachment URL, description-page URL and checksum are also native Wikibase statements. Local file IDs are replaced with shared metadata in remote records and all imported history. Pulling records into an empty cache therefore needs no original file bytes: **Open shared attachment** and **File history** open public sandbox URLs. JSON backups from the original computer still contain its local file bytes; pulled caches export links/metadata rather than downloading the binaries automatically.

Publishing includes supported attachments referenced by **earlier revisions**, including replaced or detached files. Removing an attachment from the current revision does not erase those files or their history. Hiding evidence locally does not suppress a published file. The publishing plan explains this and counts unique historical attachments. Original local contributor labels remain unverified; uploads use the connected sandbox account. File description pages contain provenance, not an inferred copyright licence.

TXT/CSV/JSON are accepted locally but are not allowed file extensions on this sandbox. Paste their contents into evidence text or add a public source URL, then remove the current attachment link before publishing. Preflight blocks current unsupported attachments before any remote writes. Historical unsupported attachments retain filename, checksum, size and attribution with an explicit local-only note; their bytes remain in the original local backup. Generated report snapshots and local moderation flags remain local.

Hiding a contribution locally does not erase it from Wikibase: published text, imported history, prior wiki revisions and prior reports remain available. Actual confidential suppression requires the sandbox's moderation procedures. Treat this sandbox as public when publishing.

## PHAWM compatibility

The inspected PHAWM platform is a PostgreSQL/FastAPI/React application, rather than a ready-made Wikibase backend. This pilot is a small independent implementation and copies no platform application code. The PHAWM repository identifies its licence as CC BY-NC 4.0; review intended code reuse and release terms with the project before combining implementations.

Known schema differences are documented in `schema.json`:

- Actual/potential is an explicit extension to the inspected `Events` model.
- Helpful/harmful maps to `valence` as +1/−1, without claiming that all source values are binary.
- Magnitude uses a provisional 0–1 scale; confirm it before exchange. The source frontend documentation describes percentages while backend types are floats.
- Proposed action recommendations and their statuses are distinct from the source platform's Pass/Fail audit outcomes.
- Observations may initially have zero effects, allowing neutral or uncertain accounts.
- Observations, findings, discussions, comment messages and contextual metadata are community extensions.

JSON/CSV backups use the documented local format `phawm-community-local`, schema version 1. The connector uses `phawm-wikibase-schema-v1` and `phawm-wikibase-record-v1` documents. These are explicit community extensions, not claimed to be directly importable by the upstream PostgreSQL platform. Confirm the final exchange format with PHAWM maintainers.

## Current limits

- Trusted-user local pilot only: no verified identity, protected moderator role or account access control.
- English interface only. Unicode content and automatic direction are supported; interface translation and full right-to-left layout remain future work.
- Keyboard-labelled controls, native dialogs, responsive layouts and visible focus are provided; formal WCAG 2.2 AA conformance has not been established.
- Browser views refresh on window focus and after saves. They do not push live updates between participants.
- No notifications, live ProVe import, automated evaluations or remote hosting.
- Privacy/governance policies, production moderation/suppression, operational monitoring and long-term stewardship require preparation before a wider deployment.

## Checks

```sh
python3 -m unittest discover -s tests -v
```

Tests exercise linked-record validation, cross-audit isolation, concurrent updates, atomic response/status history, archived audits, frozen reports, evidence files, full backup restoration, loopback request checks and CSV exports. Connector tests use a revisioned API fixture to check graph mapping, reconnect/retry idempotency, partial-write recovery, remote conflicts, atomic pull validation, long-text preservation, binary multipart uploads, attachment provenance and portability, historical replacements, upload failure/retry recovery, checksum conflicts and unsupported-type preflight. Tests never write to live Wikimedia, Wikibase or ProVe. Live public API checks are separate from credentialed write verification.

## Semantic web exports

Reports & export now offers per-audit Turtle and JSON-LD downloads, plus a versioned audit ontology. These contain current visible records, their relationships, attachment metadata and explicitly unverified auditor labels. Stable record URNs survive a Wikibase hostname change; mapped Items are optional references. See [semantic export documentation](docs/SEMANTIC_EXPORT.md) and [ontology](docs/ontology.ttl) for the model, scope and validation. This pilot vocabulary does not claim approved upstream PHAWM interoperability or verified participant identity.
