"""Wikibase pilot adapter with optional, app-scoped Keychain credential storage."""

import copy
import hashlib
import html
import http.cookiejar
import json
from pathlib import Path
import re
import secrets
import ssl
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request

from credentials import CredentialStoreError, KeychainStore


ORIGIN = "https://phawm-sandbox.wikibase.cloud"
PREFIX = "PHAWM/CommunityWorkbenchV2"
MANIFEST_TITLE = PREFIX + "/schema"
UPLOAD_TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "application/pdf": ".pdf"}
ATTACHMENT_FIELDS = {"attachment_url", "attachment_page", "attachment_name", "attachment_mime",
                     "attachment_sha256", "attachment_size", "attachment_creator", "attachment_created_at",
                     "attachment_note"}
LINK_FIELDS = {
    "request_id", "evaluation_ids",
    "tool_id", "observation_id", "observation_ids", "effect_id", "effect_ids", "evidence_ids",
    "thread_id", "thread_ids", "finding_ids", "criterion_id", "recommendation_id", "reply_to", "audit_id",
}
TEXT_FIELDS = {
    "status", "resulting_status", "project", "language", "community", "workflow", "topic",
    "occurrence", "valence", "evidence_type", "source_version", "captured_at", "claim_id",
    "metric_type", "result", "target", "stance", "version", "maintainer", "moderation",
}
PROPERTIES = {
    "record_id": ("external-id", "Stable workbench identifier"),
    "record_type": ("wikibase-item", "Community workbench record type"),
    "content_page": ("url", "Full contribution and original local revision history"),
    "created_by": ("string", "Unverified local contributor label; not a verified Wikimedia identity"),
    "created_at": ("time", "Original contribution creation time"),
    "synthetic": ("string", "Whether this contribution is a fictional test example"),
    "url": ("url", "Source or tool URL"),
    "likelihood": ("quantity", "Participant assessment on a provisional 0–1 scale"),
    "magnitude": ("quantity", "Participant assessment on a provisional 0–1 scale"),
    "attachment_url": ("url", "Shared evidence attachment"),
    "attachment_page": ("url", "Attachment description and upload history"),
    "attachment_sha256": ("string", "SHA-256 checksum of the original attachment bytes"),
    **{field: ("wikibase-item", field.replace("_", " ")) for field in sorted(LINK_FIELDS)},
    **{field: ("string", field.replace("_", " ")) for field in sorted(TEXT_FIELDS)},
}
FORMAT = "phawm-wikibase-record-v1"


class WikibaseError(ValueError):
    pass


class RemoteConflict(WikibaseError):
    pass


class AuthenticationExpired(WikibaseError):
    pass


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def page_url(title):
    return ORIGIN + "/wiki/" + urllib.parse.quote(title.replace(" ", "_"), safe="/")


def attachment_metadata(file):
    extension = UPLOAD_TYPES.get(file["mime"])
    filename = "PHAWM-" + file["sha256"] + (extension or "")
    return {"attachment_name": file["name"], "attachment_mime": file["mime"],
            "attachment_sha256": file["sha256"], "attachment_size": str(len(file["content"])),
            "attachment_creator": file["created_by"], "attachment_created_at": file["created_at"],
            **({"attachment_url": page_url("Special:Redirect/file/" + filename),
                "attachment_page": page_url("File:" + filename)} if extension else
               {"attachment_note": "Historical local-only attachment; file bytes were not published."})}


def validate_attachment(data):
    if not any(key in data for key in ATTACHMENT_FIELDS):
        return
    required = ATTACHMENT_FIELDS - {"attachment_url", "attachment_page", "attachment_note"}
    if not required <= data.keys() or not re.fullmatch(r"[0-9a-f]{64}", data["attachment_sha256"]):
        raise WikibaseError("Attachment metadata is incomplete or has an invalid checksum")
    if not data["attachment_size"].isdigit() or not 0 < int(data["attachment_size"]) <= 5 * 1024 * 1024:
        raise WikibaseError("Attachment size must be between 1 byte and 5 MB")
    extension = UPLOAD_TYPES.get(data["attachment_mime"])
    if extension:
        filename = "PHAWM-" + data["attachment_sha256"] + extension
        if (data.get("attachment_url") != page_url("Special:Redirect/file/" + filename)
                or data.get("attachment_page") != page_url("File:" + filename)):
            raise WikibaseError("Shared attachment links must match this sandbox and checksum")
    elif data.get("attachment_url") or data.get("attachment_page") or not data.get("attachment_note"):
        raise WikibaseError("Unsupported attachment type")


def encode_document(value):
    # Escape wiki syntax as numeric entities, as well as HTML, before placing JSON in a pre block.
    text = html.escape(json.dumps(value, ensure_ascii=False, indent=2), quote=False)
    text = text.replace("{", "&#123;").replace("}", "&#125;").replace("[", "&#91;").replace("]", "&#93;")
    return "<pre>\n" + text + "\n</pre>"


def decode_document(text):
    if not text.startswith("<pre>\n") or not text.endswith("\n</pre>"):
        raise RemoteConflict("A workbench data page was edited into an unsupported format. Review it on Wikibase.")
    try:
        return json.loads(html.unescape(text[6:-7]))
    except (ValueError, TypeError):
        raise RemoteConflict("A workbench data page contains invalid JSON. Review it on Wikibase.") from None


class SameSiteRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlparse(newurl).netloc != urllib.parse.urlparse(ORIGIN).netloc:
            raise WikibaseError("The sandbox redirected to another host; no credentials were forwarded.")
        if req.data is not None:
            raise WikibaseError("The sandbox redirected an API write. Check its API URL.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def https_context():
    context = ssl.create_default_context()
    paths = ssl.get_default_verify_paths()
    # Some python.org macOS installations have no configured CA bundle.
    if sys.platform == "darwin" and not (paths.cafile or paths.capath):
        bundle = Path("/etc/ssl/cert.pem")
        if bundle.is_file():
            context.load_verify_locations(cafile=str(bundle))
    return context


class Client:
    def __init__(self):
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()), SameSiteRedirect(),
            urllib.request.HTTPSHandler(context=https_context()))
        self.csrf = None
        self.account = None

    def request(self, action, post=False, file=None, **params):
        values = {"action": action, "format": "json", "formatversion": "2", **params}
        raw = urllib.parse.urlencode(values).encode()
        content_type = "application/x-www-form-urlencoded"
        if file is not None:
            boundary = "phawm-" + secrets.token_hex(24)
            parts = []
            for key, value in values.items():
                parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n').encode())
            parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{values["filename"]}"\r\nContent-Type: {file["mime"]}\r\n\r\n').encode())
            parts.extend([file["content"], f"\r\n--{boundary}--\r\n".encode()])
            raw = b"".join(parts)
            content_type = "multipart/form-data; boundary=" + boundary
        url = ORIGIN + "/w/api.php"
        req = urllib.request.Request(url if post else url + "?" + raw.decode(),
                                     data=raw if post else None,
                                     headers={"User-Agent": "PHAWM-CommunityWorkbench/0.2 (local sandbox pilot)",
                                              "Content-Type": content_type})
        try:
            with self.opener.open(req, timeout=25) as response:
                result = json.load(response)
                if not isinstance(result, dict):
                    raise ValueError()
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
            reason = getattr(error, "reason", error)
            if isinstance(reason, ssl.SSLCertVerificationError):
                message = "Python could not verify the sandbox's HTTPS certificate. Install trusted certificates for this Python, then restart the workbench."
            elif isinstance(error, urllib.error.HTTPError):
                message = "The Wikibase API returned HTTP " + str(error.code) + ". Check the sandbox and try again."
            elif isinstance(error, ValueError):
                message = "The Wikibase API returned an invalid JSON response. Try again shortly."
            else:
                message = "The Wikibase API could not be reached. Check the internet connection and sandbox, then try again."
            if post and action != "login":
                message += " A write may have succeeded; retry uses existing IDs and checks revisions."
            else:
                message += " This request did not publish contribution records."
            raise WikibaseError(message) from None
        if "error" in result:
            code = result["error"].get("code", "unknown")
            messages = {
                "editconflict": "The remote record changed. Pull remote changes or review its wiki history before retrying.",
                "badtoken": "The sandbox session expired. Disconnect and connect again.",
                "assertuserfailed": "The sandbox session expired. Connect again.",
                "permissiondenied": "The app credential lacks permission to create or edit pages/Items/Properties.",
                "modification-failed": "Wikibase rejected a statement value. The connector's data format needs review; local records are retained.",
                "noapiwrite": "The sandbox does not allow this API write.",
                "maxlag": "The sandbox is busy (maxlag). Wait briefly, then sync again.",
                "ratelimited": "The sandbox rate limit was reached. Wait briefly, then sync again.",
            }
            message = messages.get(code, "Wikibase rejected the request. Check the credential grants or review the remote page.")
            if action == "upload":
                message = ("Attachment upload was refused. Enable Upload new files on the bot credential and reconnect."
                           if code in {"permissiondenied", "badaccess-groups", "mustbeloggedin"} else
                           "Attachment upload failed. The local file is retained; check the file type, permissions and sandbox status before retrying.")
                if code == "uploaddisabled":
                    message = "This sandbox disables file uploads at site level. Changing bot permissions cannot enable them. Use a separate shared file host; the local attachment is retained."
            if code == "editconflict":
                raise RemoteConflict(message)
            if code in {"badtoken", "assertuserfailed", "notloggedin"}:
                raise AuthenticationExpired(message)
            raise WikibaseError(message + " (" + re.sub(r"[^a-zA-Z0-9_-]", "", code)[:60] + ")")
        return result

    def probe(self):
        result = self.request("query", meta="siteinfo|userinfo", siprop="general", uiprop="rights")
        general = result["query"]["general"]
        user = result["query"]["userinfo"]
        if "wikibase-propertytypes" not in general:
            raise WikibaseError("This site does not expose the Wikibase repository API")
        return {"site": general["sitename"], "generator": general["generator"],
                "account": user.get("name") if user.get("id") else None,
                "uploads_enabled": bool(general.get("uploadsenabled", False)),
                "rights": user.get("rights", []), "max_page_size": general.get("maxarticlesize", 2097152)}

    def login(self, username, password):
        if not isinstance(username, str) or "@" not in username or len(username) > 200:
            raise WikibaseError("Use the generated bot username, for example Admin1@CommunityWorkbench, not the main account password.")
        if not isinstance(password, str) or not password or len(password) > 500:
            raise WikibaseError("Enter the generated bot password")
        token = self.request("query", meta="tokens", type="login")["query"]["tokens"]["logintoken"]
        result = self.request("login", post=True, lgname=username, lgpassword=password, lgtoken=token)
        if result.get("login", {}).get("result") != "Success":
            raise WikibaseError("The bot login failed. Check the generated username/password and its permissions.")
        info = self.probe()
        if not info["account"]:
            raise WikibaseError("Wikibase did not establish an authenticated session")
        missing = {"edit", "createpage", "property-create"} - set(info["rights"])
        if missing:
            raise WikibaseError("The credential needs page creation, page editing and Property creation rights.")
        self.account = info["account"]
        self.csrf = self.request("query", meta="tokens")["query"]["tokens"]["csrftoken"]
        return info

    def write(self, action, **params):
        if not self.account or not self.csrf:
            raise WikibaseError("Connect a sandbox app credential first")
        return self.request(action, post=True, token=self.csrf, maxlag=5,
                            **{"assert": "user"}, **params)

    def page(self, title):
        pages = self.request("query", prop="revisions", titles=title, rvslots="main",
                             rvprop="ids|content", rvlimit=1)["query"]["pages"]
        page = pages[0]
        if "missing" in page:
            return None, 0
        revision = page["revisions"][0]
        return decode_document(revision["slots"]["main"]["content"]), revision["revid"]

    def put_page(self, title, value, base_revision=0):
        text = encode_document(value)
        if len(text.encode()) > 1800000:
            raise WikibaseError("The versioned data page is too large for this sandbox. Export a backup before splitting its history.")
        params = {"title": title, "text": text, "summary": "PHAWM workbench: preserve contribution data and original local history"}
        params.update({"baserevid": base_revision, "nocreate": "1"} if base_revision else {"createonly": "1"})
        result = self.write("edit", **params).get("edit", {})
        if result.get("result") != "Success":
            raise WikibaseError("The wiki page write did not complete. Check for CAPTCHA or permission restrictions.")
        return result.get("newrevid") or result.get("oldrevid") or base_revision

    def entity(self, qid):
        entity = self.request("wbgetentities", ids=qid)["entities"].get(qid)
        if not entity or "missing" in entity:
            raise RemoteConflict("A linked Wikibase Item or Property was deleted. Restore it before syncing.")
        return entity

    def search(self, text, entity_type):
        return self.request("wbsearchentities", search=text, language="en", type=entity_type, limit=50).get("search", [])

    def file_info(self, filename):
        pages = self.request("query", prop="imageinfo", titles="File:" + filename,
                             iiprop="sha1|size|mime|url")["query"]["pages"]
        return next((p["imageinfo"][0] for p in pages if p.get("imageinfo")), None)

    def upload_file(self, file):
        mime, raw = file["mime"], file["content"]
        signatures = {"image/png": b"\x89PNG\r\n\x1a\n", "image/jpeg": b"\xff\xd8\xff", "application/pdf": b"%PDF-"}
        if (mime not in UPLOAD_TYPES or not 0 < len(raw) <= 5 * 1024 * 1024
                or not raw.startswith(signatures[mime]) or hashlib.sha256(raw).hexdigest() != file["sha256"]):
            raise WikibaseError("The attachment type, contents or checksum is invalid; no file was uploaded")
        filename = "PHAWM-" + file["sha256"] + UPLOAD_TYPES[mime]
        info = self.file_info(filename)
        if info is None:
            result = self.write("upload", filename=filename, file=file,
                comment="PHAWM evidence attachment; original attribution is recorded on its evidence Item",
                text=encode_document({"format": "phawm-evidence-file-v1", **attachment_metadata(file),
                                      "attribution": "Original contributor label is unverified. Upload attributed to the connected sandbox account."})).get("upload", {})
            if result.get("result") != "Success":
                warnings = ", ".join(re.sub(r"[^a-zA-Z0-9_-]", "", key) for key in result.get("warnings", {}))
                raise WikibaseError("Attachment upload needs review" + (": " + warnings if warnings else "") + ". Existing files were not overwritten; retry checks for a completed upload.")
            info = self.file_info(filename)
        # Imageinfo uses hexadecimal SHA-1; never overwrite a different remote file.
        if (not info or info.get("sha1", "").lower() != hashlib.sha1(raw).hexdigest()
                or info.get("size") != len(raw) or info.get("mime") != mime):
            raise RemoteConflict("A shared attachment differs from its original bytes. Review File:" + filename)
        return {"filename": filename, "url": attachment_metadata(file)["attachment_url"]}


def statement(property_id, datatype, value):
    if datatype == "wikibase-item":
        value = {"entity-type": "item", "numeric-id": int(value[1:]), "id": value}
        value_type = "wikibase-entityid"
    elif datatype == "quantity":
        value = {"amount": "+" + str(value), "unit": "1"}
        value_type = "quantity"
    elif datatype == "time":
        # Wikibase accepts day precision; the content page preserves the exact original timestamp.
        value = {"time": "+" + value[:10] + "T00:00:00Z", "timezone": 0, "before": 0, "after": 0,
                 "precision": 11, "calendarmodel": "http://www.wikidata.org/entity/Q1985727"}
        value_type = "time"
    else:
        value = str(value)
        value_type = "string"
    return {"mainsnak": {"snaktype": "value", "property": property_id, "datatype": datatype,
                        "datavalue": {"value": value, "type": value_type}}, "type": "statement", "rank": "normal"}


def normalized_claims(entity, managed):
    """Ignore API-generated IDs/hashes; compare values, qualifiers, references and ranks."""
    normalized = {}
    for prop, claims in entity.get("claims", {}).items():
        if prop not in managed or not claims:
            continue
        values = []
        for claim in claims:
            snak = claim["mainsnak"]
            value = copy.deepcopy(snak.get("datavalue", {}).get("value"))
            if isinstance(value, dict) and "numeric-id" in value:
                value = {"id": value.get("id", "Q" + str(value["numeric-id"]))}
            if isinstance(value, dict) and "amount" in value:
                value["amount"] = float(value["amount"])
            values.append({"value": value, "snaktype": snak["snaktype"], "rank": claim.get("rank", "normal"),
                           "qualifiers": claim.get("qualifiers", {}), "references": claim.get("references", [])})
        normalized[prop] = sorted(values, key=canonical)
    return normalized


class WikibaseSync:
    def __init__(self, store, schema, client_factory=Client, credential_store=None):
        self.store = store
        self.schema = schema
        self.client_factory = client_factory
        self.client = client_factory()
        self.credential_error = None
        self.restoring = False
        self.connection_generation = 0
        self.thread = None
        self.guard = threading.RLock()
        self.progress = "Not connected"
        self.error = None
        self.checked = None
        self.rerun = False
        self.manifest = None
        self.file_errors = {}
        self.uploading_file = None
        with store.lock, store.db:
            store.db.executescript("""
                CREATE TABLE IF NOT EXISTS wikibase_links (
                    record_id TEXT PRIMARY KEY, qid TEXT NOT NULL, entity_revision INTEGER NOT NULL DEFAULT 0,
                    page_revision INTEGER NOT NULL DEFAULT 0, local_revision INTEGER NOT NULL DEFAULT 0,
                    content_hash TEXT, synced_at TEXT
                );
                CREATE TABLE IF NOT EXISTS wikibase_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS wikibase_uploads (
                    sha256 TEXT PRIMARY KEY, filename TEXT NOT NULL, url TEXT NOT NULL, uploaded_at TEXT NOT NULL
                );
            """)
            row = store.db.execute("SELECT value FROM wikibase_settings WHERE key='credential_scope'").fetchone()
            self.credential_store = credential_store if credential_store is not None else KeychainStore(
                store.directory, ORIGIN, scope=row[0] if row else None)
            if row is None and credential_store is None:
                # Keep the same Keychain item when the project folder is moved.
                store.db.execute("INSERT INTO wikibase_settings VALUES ('credential_scope', ?)",
                                 (self.credential_store.scope,))
        row = store.db.execute("SELECT value FROM wikibase_settings WHERE key='enabled'").fetchone()
        self.enabled = row is not None and row[0] == "true"
        row = store.db.execute("SELECT value FROM wikibase_settings WHERE key='remember_connection'").fetchone()
        self.remembered = row is not None and row[0] == "true"

    def set_remembered(self, value):
        with self.store.lock, self.store.db:
            self.store.db.execute("INSERT OR REPLACE INTO wikibase_settings VALUES ('remember_connection', ?)",
                                  ("true" if value else "false",))
        self.remembered = value

    def saved_login(self):
        saved = self.credential_store.load()
        if not saved:
            raise CredentialStoreError("No saved Wikibase credential was found. Connect again with Keep me connected selected.")
        try:
            candidate = self.client_factory()
            info = candidate.login(saved["username"], saved["password"])
            return candidate, info
        finally:
            saved.clear()

    def restore_connection(self):
        """Restore in the background so a locked Keychain cannot block the local app."""
        if not self.remembered:
            return
        generation = self.connection_generation
        self.restoring = True
        self.progress = "Restoring saved Wikibase connection"
        def restore():
            try:
                candidate, info = self.saved_login()
                with self.guard:
                    if generation == self.connection_generation:
                        self.client = candidate
                        self.checked = {key: info.get(key) for key in ("site", "generator", "account", "uploads_enabled")}
                        self.progress = "Saved Wikibase connection restored; no records were published"
                        self.credential_error = None
            except (CredentialStoreError, WikibaseError):
                with self.guard:
                    if generation == self.connection_generation:
                        self.credential_error = "The saved login could not be restored. Unlock macOS Keychain, check the network, or reconnect if the bot credential was changed or revoked."
                        self.progress = "Saved login needs attention; local records are available"
            finally:
                with self.guard:
                    if generation == self.connection_generation:
                        self.restoring = False
        self.connection_thread = threading.Thread(target=restore, daemon=True)
        self.connection_thread.start()

    def rows(self):
        with self.store.lock:
            return [r for r in self.store.records() if r["kind"] != "flag"]

    def links(self):
        with self.store.lock:
            return {row["record_id"]: dict(row) for row in self.store.db.execute("SELECT * FROM wikibase_links")}

    def remember(self, identifier, **values):
        with self.store.lock, self.store.db:
            prior = self.links().get(identifier, {})
            prior.update(values)
            self.store.db.execute("INSERT OR REPLACE INTO wikibase_links VALUES (?, ?, ?, ?, ?, ?, ?)",
                (identifier, prior["qid"], prior.get("entity_revision", 0), prior.get("page_revision", 0),
                 prior.get("local_revision", 0), prior.get("content_hash"), prior.get("synced_at")))

    def document(self, record):
        with self.store.lock:
            history = [{k: v for k, v in h.items() if k != "sequence"} for h in self.store.history(record["id"])
                       if h["snapshot"]["revision"] <= record["revision"]]
        for entry in history:
            entry["snapshot"] = self.portable_record(entry["snapshot"])
        return {"format": FORMAT, "record": self.portable_record(record), "history": history,
                "attribution": "Original local participant labels are unverified. Wiki edits are attributed to the connected sandbox account."}

    def local_file(self, identifier):
        with self.store.lock:
            row = self.store.db.execute("SELECT * FROM files WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise WikibaseError("An evidence attachment is missing from local storage")
        return dict(row)

    def portable_record(self, record):
        record = copy.deepcopy(record)
        identifier = record["data"].pop("file_id", None)
        if identifier:
            for key in ATTACHMENT_FIELDS:
                record["data"].pop(key, None)
            record["data"].update(attachment_metadata(self.local_file(identifier)))
        return record

    def attachment_status(self):
        with self.store.lock:
            uploaded = {row["sha256"] for row in self.store.db.execute("SELECT sha256 FROM wikibase_uploads")}
            files = [dict(row) for row in self.store.db.execute("SELECT * FROM files")]
        return {file["id"]: {**attachment_metadata(file),
                "status": "uploading" if file["sha256"] == self.uploading_file else
                          "error" if file["sha256"] in self.file_errors else
                          "published" if file["sha256"] in uploaded else "saved locally",
                "error": self.file_errors.get(file["sha256"])} for file in files}

    def status(self):
        links = self.links()
        rows = self.rows()
        pending = sum(links.get(r["id"], {}).get("content_hash") != digest(self.document(r)) for r in rows)
        return {"origin": ORIGIN, "connected": bool(self.client.account), "account": self.client.account,
                "remembered": self.remembered, "keychain_available": self.credential_store.available,
                "credential_error": self.credential_error, "restoring": self.restoring,
                "enabled": self.enabled, "running": bool(self.thread and self.thread.is_alive()),
                "progress": self.progress, "error": self.error, "checked": self.checked,
                "pending": pending, "records": len(rows), "mapped": len(links),
                "attachments": self.attachment_status(),
                "links": {key: {"qid": row["qid"], "url": ORIGIN + "/wiki/Item:" + row["qid"],
                                "local_revision": row["local_revision"], "synced_at": row["synced_at"]} for key, row in links.items()}}

    def probe(self):
        info = self.client.probe()
        self.checked = {key: info.get(key) for key in ("site", "generator", "account", "uploads_enabled")}
        return self.checked

    def connect(self, username, password, remember=False):
        if not isinstance(remember, bool):
            raise WikibaseError("Keep me connected must be true or false")
        with self.guard:
            if self.thread and self.thread.is_alive():
                raise WikibaseError("Wait for the current sync to finish before reconnecting")
            candidate = self.client_factory()
            info = candidate.login(username, password)
            self.connection_generation += 1
            self.restoring = False
            self.client = candidate
            self.checked = {key: info.get(key) for key in ("site", "generator", "account", "uploads_enabled")}
            self.progress = "Connected; review the sync plan before publishing"
            self.error = None
            self.credential_error = None
            was_remembered = self.remembered
            # Disable automatic restoration before changing Keychain state.
            self.set_remembered(False)
            try:
                if remember:
                    self.credential_store.save(username, password)
                    self.set_remembered(True)
                elif was_remembered:
                    self.credential_store.delete()
            except CredentialStoreError as error:
                self.credential_error = "Connected for this session only; automatic reconnection is off. " + str(error)
            return self.status()

    def disconnect(self):
        with self.guard:
            if self.thread and self.thread.is_alive():
                raise WikibaseError("Wait for sync to finish before disconnecting")
            self.connection_generation += 1
            self.restoring = False
            self.set_remembered(False)
            self.client = self.client_factory()
            self.client.account = None
            self.progress = "Disconnected; local changes remain saved"
            self.error = None
            self.credential_error = None
            if self.credential_store.available:
                try:
                    self.credential_store.delete()
                except CredentialStoreError:
                    self.credential_error = "Signed out and automatic reconnection is off, but Keychain could not remove the saved item. Remove the PHAWM Community Workbench item in Keychain Access or reconnect and sign out again."
            return self.status()

    def plan(self):
        rows = self.rows()
        return {"origin": ORIGIN, "properties": [{"key": key, "label": "PHAWM " + key.replace("_", " "), "datatype": spec[0]} for key, spec in PROPERTIES.items()],
                "types": [key for key in self.schema["entities"] if key != "flag"],
                "records": [{"id": r["id"], "kind": r["kind"], "title": r["data"]["title"], "synthetic": r["data"].get("synthetic", False)} for r in rows],
                "local_attachments": sum(bool(r["data"].get("file_id")) for r in rows),
                "unsupported_attachments": sum(bool(r["data"].get("file_id")) and self.local_file(r["data"]["file_id"])["mime"] not in UPLOAD_TYPES for r in rows),
                "historical_attachments": len(self.files_for(rows)),
                "uploads_enabled": (self.checked or {}).get("uploads_enabled"),
                "notice": "Sync publishes contribution text, imported history and PNG/JPG/PDF attachments referenced by current or earlier revisions to this publicly readable sandbox. Local moderation flags and generated reports remain local. TXT/CSV/JSON files must be pasted as evidence text or linked through a public URL; historical unsupported files retain metadata only."}

    def validate_attachments(self, rows):
        for record in rows:
            if record["data"].get("file_id") and self.local_file(record["data"]["file_id"])["mime"] not in UPLOAD_TYPES:
                raise WikibaseError("A current attachment is TXT/CSV/JSON. Paste its contents into evidence text or add a public URL, then remove its attachment link. Shared uploads support PNG, JPG and PDF; nothing was published in this sync.")
        self.files_for(rows)

    def files_for(self, rows):
        files = {}
        for record in rows:
            with self.store.lock:
                snapshots = [record] + [h["snapshot"] for h in self.store.history(record["id"])
                                        if h["snapshot"]["revision"] <= record["revision"]]
            for snapshot in snapshots:
                identifier = snapshot["data"].get("file_id")
                if identifier:
                    file = self.local_file(identifier)
                    if file["mime"] in UPLOAD_TYPES:
                        files[file["sha256"]] = file
        return list(files.values())

    def upload_attachments(self, rows):
        from datetime import datetime, timezone
        files = self.files_for(rows)
        for index, file in enumerate(files):
            self.progress = f"Uploading/verifying attachment {index + 1} of {len(files)}: " + file["name"]
            self.uploading_file = file["sha256"]
            try:
                receipt = self.client.upload_file(file)
            except WikibaseError as error:
                self.file_errors[file["sha256"]] = str(error)
                raise
            finally:
                self.uploading_file = None
            self.file_errors.pop(file["sha256"], None)
            with self.store.lock, self.store.db:
                self.store.db.execute("INSERT OR REPLACE INTO wikibase_uploads VALUES (?, ?, ?, ?)",
                    (file["sha256"], receipt["filename"], receipt["url"], datetime.now(timezone.utc).isoformat()))

    def ensure_schema(self):
        manifest, revision = self.client.page(MANIFEST_TITLE)
        if manifest is None:
            manifest = {"format": "phawm-wikibase-schema-v1", "version": 1, "properties": {}, "types": {}, "records": {}}
        if manifest.get("format") != "phawm-wikibase-schema-v1" or manifest.get("version") != 1:
            raise RemoteConflict("The sandbox already contains an incompatible workbench registry")
        self.manifest = manifest
        self.manifest_revision = revision
        for key, (datatype, description) in PROPERTIES.items():
            label = "PHAWM " + key.replace("_", " ")
            if key not in manifest["properties"]:
                matches = [r for r in self.client.search(label, "property") if r.get("label") == label]
                if len(matches) > 1:
                    raise RemoteConflict("More than one matching schema Property exists. Review the registry.")
                if matches:
                    entity = self.client.entity(matches[0]["id"])
                    if entity.get("datatype") != datatype:
                        raise RemoteConflict("An existing PHAWM Property has a different datatype: " + key)
                else:
                    entity = self.client.write("wbeditentity", new="property", data=json.dumps({
                        "datatype": datatype, "labels": {"en": {"language": "en", "value": label}},
                        "descriptions": {"en": {"language": "en", "value": description}}}), summary="PHAWM community workbench schema")["entity"]
                manifest["properties"][key] = entity["id"]
                self.save_manifest()
            else:
                entity = self.client.entity(manifest["properties"][key])
                if entity.get("datatype") != datatype or entity.get("labels", {}).get("en", {}).get("value") != label:
                    raise RemoteConflict("A registered PHAWM Property datatype changed: " + key)
        for kind in self.schema["entities"]:
            if kind == "flag" or kind in manifest["types"]:
                continue
            label = "PHAWM " + kind.replace("_", " ")
            marker = "PHAWM Community Workbench type: " + kind
            matches = [r for r in self.client.search(label, "item") if r.get("description") == marker]
            if len(matches) > 1:
                raise RemoteConflict("Duplicate workbench type Items require review")
            entity = self.client.entity(matches[0]["id"]) if matches else self.client.write("wbeditentity", new="item", data=json.dumps({
                "labels": {"en": {"language": "en", "value": label}},
                "descriptions": {"en": {"language": "en", "value": marker}}}), summary="PHAWM community workbench type")["entity"]
            manifest["types"][kind] = entity["id"]
            self.save_manifest()

    def save_manifest(self):
        self.manifest_revision = self.client.put_page(MANIFEST_TITLE, self.manifest, self.manifest_revision)

    def claims(self, record, links):
        data = self.portable_record(record)["data"]
        values = {key: value for key, value in data.items() if key in PROPERTIES and key not in {"record_id", "record_type", "content_page", "created_by", "created_at"}}
        values.update({"record_id": record["id"], "record_type": self.manifest["types"][record["kind"]],
                       "content_page": page_url(PREFIX + "/records/" + record["id"]),
                       "created_by": record["created_by"], "created_at": record["created_at"],
                       "synthetic": "true" if data.get("synthetic") else "false"})
        if record["audit_id"]:
            values["audit_id"] = record["audit_id"]
        result = {}
        for key, value in values.items():
            if value in (None, "", []):
                continue
            datatype = PROPERTIES[key][0]
            # Long free text remains lossless in the versioned content page; it is never truncated.
            if datatype == "string" and len(str(value)) > 400:
                continue
            entries = value if isinstance(value, list) else [value]
            prop = self.manifest["properties"][key]
            for entry in entries:
                if key in LINK_FIELDS:
                    if entry not in links:
                        raise WikibaseError("A linked contribution has no Wikibase Item yet")
                    entry = links[entry]["qid"]
                result.setdefault(prop, []).append(statement(prop, datatype, entry))
        return result

    def check_projection(self, entity, record, links):
        managed = set(self.manifest["properties"].values())
        if normalized_claims(entity, managed) != normalized_claims({"claims": self.claims(record, links)}, managed):
            raise RemoteConflict("A Wikibase Item's structured statements differ from its workbench content page. Review " + entity["id"] + " before syncing; external changes were not overwritten.")
        if entity.get("labels", {}).get("en", {}).get("value") != record["data"]["title"]:
            raise RemoteConflict("The Wikibase Item label changed outside the workbench. Review " + entity["id"] + " before syncing.")

    def allocate(self, record):
        identifier = record["id"]
        links = self.links()
        qid = links.get(identifier, {}).get("qid") or self.manifest["records"].get(identifier)
        if qid:
            entity = self.client.entity(qid)
        else:
            marker = "PHAWM workbench record: " + identifier
            matches = [r for r in self.client.search(identifier, "item") if r.get("description") == marker]
            if len(matches) > 1:
                raise RemoteConflict("Duplicate Items for a workbench identifier require review")
            entity = self.client.entity(matches[0]["id"]) if matches else self.client.write("wbeditentity", new="item", data=json.dumps({
                "labels": {"en": {"language": "en", "value": record["data"]["title"]}},
                "aliases": {"en": [{"language": "en", "value": identifier}]},
                "descriptions": {"en": {"language": "en", "value": marker}}}), summary="Create PHAWM community audit record")["entity"]
            qid = entity["id"]
        if entity.get("descriptions", {}).get("en", {}).get("value") != "PHAWM workbench record: " + identifier:
            raise RemoteConflict("The registry points to an Item not owned by this workbench record: " + qid)
        if identifier not in links:
            self.remember(identifier, qid=qid, entity_revision=entity["lastrevid"])
        if self.manifest["records"].get(identifier) != qid:
            self.manifest["records"][identifier] = qid
            self.save_manifest()

    def push_record(self, record):
        links = self.links()
        link = links[record["id"]]
        document = self.document(record)
        content_hash = digest(document)
        title = PREFIX + "/records/" + record["id"]
        remote_doc, page_revision = self.client.page(title)
        entity = self.client.entity(link["qid"])
        if remote_doc is not None:
            if remote_doc.get("format") != FORMAT or remote_doc["record"]["id"] != record["id"]:
                raise RemoteConflict("An unrelated page occupies this workbench record's content URL")
            # A concurrent remote page change is never replaced by stale local data.
            if page_revision != link["page_revision"] and digest(remote_doc) != content_hash:
                raise RemoteConflict("A versioned wiki page changed remotely. Pull changes before syncing " + link["qid"] + ".")
            if entity["lastrevid"] != link["entity_revision"]:
                self.check_projection(entity, remote_doc["record"], links)
        elif entity["lastrevid"] != link["entity_revision"]:
            raise RemoteConflict("An incompletely synced Item was edited remotely. Review " + link["qid"] + ".")
        if remote_doc is not None and digest(remote_doc) == content_hash:
            expected = {"claims": self.claims(record, links)}
            managed = set(self.manifest["properties"].values())
            if normalized_claims(entity, managed) == normalized_claims(expected, managed) and entity.get("labels", {}).get("en", {}).get("value") == record["data"]["title"]:
                from datetime import datetime, timezone
                self.remember(record["id"], page_revision=page_revision, entity_revision=entity["lastrevid"],
                              local_revision=record["revision"], content_hash=content_hash, synced_at=datetime.now(timezone.utc).isoformat())
                return
        if remote_doc is None or digest(remote_doc) != content_hash:
            page_revision = self.client.put_page(title, document, page_revision)
            self.remember(record["id"], page_revision=page_revision)
        managed = set(self.manifest["properties"].values())
        claims = [c for group in self.claims(record, links).values() for c in group]
        claims += [{"id": c["id"], "remove": ""} for prop, group in entity.get("claims", {}).items() if prop in managed for c in group]
        updated = self.client.write("wbeditentity", id=link["qid"], baserevid=entity["lastrevid"],
            data=json.dumps({"labels": {"en": {"language": "en", "value": record["data"]["title"]}}, "claims": claims}),
            summary="Sync PHAWM contribution; original local attribution is unverified")["entity"]
        from datetime import datetime, timezone
        self.remember(record["id"], page_revision=page_revision, entity_revision=updated["lastrevid"],
                      local_revision=record["revision"], content_hash=content_hash, synced_at=datetime.now(timezone.utc).isoformat())

    def push(self):
        rows = self.rows()
        self.validate_attachments(rows)
        info = self.client.probe()
        if not info["account"]:
            raise AuthenticationExpired("The Wikibase session expired. Reconnect before syncing.")
        self.checked = {key: info.get(key) for key in ("site", "generator", "account", "uploads_enabled")}
        if info.get("uploads_enabled") is False and self.files_for(rows):
            raise WikibaseError("This sandbox disables file uploads at site level (uploaddisabled). Changing bot permissions cannot enable them. Use a separate shared file host; local attachments are retained and nothing was published in this sync.")
        self.upload_attachments(rows)
        self.progress = "Preparing Wikibase Properties and record types"
        self.ensure_schema()
        for record in rows:
            self.progress = "Linking " + record["kind"] + ": " + record["data"]["title"]
            self.allocate(record)
        for index, record in enumerate(rows):
            self.progress = f"Syncing contribution {index + 1} of {len(rows)}"
            self.push_record(record)
        self.progress = "All contribution records are synced"

    def pull(self):
        manifest, _ = self.client.page(MANIFEST_TITLE)
        if not manifest or manifest.get("format") != "phawm-wikibase-schema-v1":
            raise WikibaseError("No compatible community workbench registry exists on this sandbox yet")
        self.manifest = manifest
        links = self.links()
        for identifier, qid in manifest["records"].items():
            links.setdefault(identifier, {"qid": qid})
        incoming = []
        for identifier, mapping in links.items():
            self.progress = "Reading " + mapping["qid"]
            document, page_revision = self.client.page(PREFIX + "/records/" + identifier)
            if document is None:
                raise WikibaseError("A remote record is only partially synced. Finish syncing it from its source computer first.")
            if document.get("format") != FORMAT or document["record"]["id"] != identifier:
                raise RemoteConflict("A remote workbench record has an incompatible identity or format")
            entity = self.client.entity(mapping["qid"])
            self.check_projection(entity, document["record"], links)
            with self.store.lock:
                local = self.store.get(identifier)
            if local and digest(self.document(local)) != digest(document):
                known = mapping.get("content_hash")
                if known is None or digest(self.document(local)) != known:
                    raise RemoteConflict("Unsynced local and remote edits both exist for " + mapping["qid"] + ". Export a backup and review the conflict.")
            incoming.append((document, page_revision, entity["lastrevid"], mapping["qid"]))
        self.import_records(incoming)
        self.progress = "Remote contribution records loaded into the local cache"

    def import_records(self, incoming):
        from datetime import datetime, timezone
        with self.store.lock, self.store.db:
            for document, page_revision, entity_revision, qid in incoming:
                record = document["record"]
                self.store.db.execute("INSERT OR REPLACE INTO records VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (record["id"], record["kind"], record["audit_id"], json.dumps(record["data"]), record["revision"], record["created_at"], record["updated_at"], record["created_by"]))
            # Validate the complete graph before committing any remote records.
            for document, _, _, _ in incoming:
                record = document["record"]
                if record["kind"] == "flag" or record["data"].get("file_id"):
                    raise WikibaseError("The remote document contains an unsupported private flag or local-only attachment")
                self.store.validate(record["kind"], record["audit_id"], record["data"], record["id"], allow_archived=True)
                history = document.get("history", [])
                if not history or history[0]["snapshot"] != record or any(h["record_id"] != record["id"] or h["snapshot"]["id"] != record["id"] for h in history):
                    raise RemoteConflict("The remote revision history does not match its contribution")
            for document, page_revision, entity_revision, qid in incoming:
                record = document["record"]
                self.store.db.execute("DELETE FROM history WHERE record_id=?", (record["id"],))
                for entry in reversed(document["history"]):
                    self.store.db.execute("INSERT INTO history (record_id, at, actor, action, snapshot) VALUES (?, ?, ?, ?, ?)",
                        (record["id"], entry["at"], entry["actor"], entry["action"], json.dumps(entry["snapshot"])))
                self.store.db.execute("INSERT OR REPLACE INTO wikibase_links VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (record["id"], qid, entity_revision, page_revision, record["revision"], digest(document), datetime.now(timezone.utc).isoformat()))

    def start(self, mode="push", enable=False):
        with self.guard:
            if self.thread and self.thread.is_alive():
                if mode == "push":
                    self.rerun = True
                return self.status()
            if mode == "push" and not self.client.account:
                raise WikibaseError("Connect a sandbox app credential before syncing")
            if enable:
                with self.store.lock, self.store.db:
                    self.store.db.execute("INSERT OR REPLACE INTO wikibase_settings VALUES ('enabled', 'true')")
                self.enabled = True
            self.error = None
            self.progress = "Starting " + mode
            self.thread = threading.Thread(target=self.run, args=(mode,), daemon=True)
            self.thread.start()
            return self.status()

    def run(self, mode):
        try:
            refreshed_login = False
            while True:
                self.rerun = False
                try:
                    self.push() if mode == "push" else self.pull()
                except AuthenticationExpired:
                    if not self.remembered or refreshed_login:
                        raise
                    self.progress = "Refreshing saved Wikibase login"
                    try:
                        self.client, info = self.saved_login()
                    except (CredentialStoreError, WikibaseError):
                        raise WikibaseError("The saved login could not be renewed. Unlock Keychain or reconnect with a valid bot credential; local changes are retained.") from None
                    self.checked = {key: info.get(key) for key in ("site", "generator", "account", "uploads_enabled")}
                    refreshed_login = True
                    continue
                if not self.rerun:
                    break
        except (WikibaseError, ValueError, KeyError, TypeError) as error:
            # Only our own messages are surfaced, never server responses containing credentials.
            self.error = str(error) if isinstance(error, WikibaseError) else "Remote data could not be validated. Review the wiki pages and export a local backup."
            self.progress = "Sync needs attention; local records are retained"
        except Exception:
            self.error = "Sync could not finish. Local data is retained; reconnect and retry."
            self.progress = "Sync needs attention"

    def after_save(self):
        if self.enabled and self.client.account:
            self.start()

    def pause(self):
        with self.store.lock, self.store.db:
            self.store.db.execute("INSERT OR REPLACE INTO wikibase_settings VALUES ('enabled', 'false')")
        self.enabled = False
        return self.status()
