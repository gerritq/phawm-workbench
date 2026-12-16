"""Build a static, browse-only demo from a fresh fictional example, never live data."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server import SCHEMA, Store, report_html
from semantic import audit_graph, jsonld, ontology_graph, turtle


def build(output):
    output = Path(output)
    if output.resolve() in {ROOT, ROOT / "static", ROOT / "data"}:
        raise ValueError("Choose a separate output directory for the static demo")
    expected = {"app.js", "preview.js", "styles.css", "report.css", "favicon.svg", "phawm-logo.png", "index.html",
                "preview.json", "report.html", "second.html", "second.ttl", "second.jsonld", "ontology.ttl", "audit.ttl", "audit.jsonld", ".nojekyll"}
    if output.is_symlink() or (output.exists() and any(
            p.is_symlink() or not p.is_file() or p.name not in expected for p in output.iterdir())):
        raise ValueError("The output directory contains other files; choose an empty demo directory")
    with tempfile.TemporaryDirectory() as temporary:
        store = Store(temporary)
        try:
            store.seed_examples()
            exported = store.export()
            records = exported["records"]
            if not records or not all(r["data"].get("synthetic") is True for r in records):
                raise ValueError("The demo must contain only fictional records")
            if exported["files"]:
                raise ValueError("The demo must not contain uploaded files")
            reports = [store.create_report(r["id"], "Fictional example") for r in records if r["kind"] == "audit"]
            if len(reports) != 2:
                raise ValueError("Expected two example workspaces")
        finally:
            store.db.close()

    output.mkdir(parents=True, exist_ok=True)
    for name in ("app.js", "preview.js", "styles.css", "report.css", "favicon.svg", "phawm-logo.png"):
        shutil.copy2(ROOT / "static" / name, output / name)
    index = (ROOT / "static/index.html").read_text()
    index = index.replace('href="/', 'href="./').replace('src="/', 'src="./')
    index = index.replace('<meta charset="utf-8">', '<meta charset="utf-8">\n  <meta name="phawm-preview" content="read-only">')
    index = index.replace('<script src="./app.js" defer></script>',
                          '<script src="./preview.js" defer></script>\n  <script src="./app.js" defer></script>')
    index = index.replace("A local pilot for community-led evaluations of AI tools used on Wikidata.",
                          "Browse-only demonstration of community AI evaluation, using fictional records.")
    index = index.replace("<title>PHAWM · AI Evaluation Workbench</title>",
                          "<title>PHAWM · Read-only demo</title>")
    version = hashlib.sha256((output / "app.js").read_bytes()).hexdigest()[:12]
    index = index.replace('src="./app.js"', f'src="./app.js?v={version}"')
    css_version = hashlib.sha256((output / "styles.css").read_bytes()).hexdigest()[:12]
    index = index.replace('href="./styles.css"', f'href="./styles.css?v={css_version}"')
    (output / "index.html").write_text(index)
    payload = {"state": {"records": records, "reports": [], "files": [], "schema": SCHEMA, "wikibase": None},
               "history": exported["history"]}
    (output / "preview.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2))
    (output / "ontology.ttl").write_text(turtle(ontology_graph()))
    for prefix, snapshot in zip(("audit", "second"), reports):
        graph = audit_graph(records, snapshot["audit_id"], exported["history"])
        (output / f"{prefix}.ttl").write_text(turtle(graph))
        (output / f"{prefix}.jsonld").write_text(jsonld(graph))
        report = report_html(snapshot).replace('href="/report.css"', 'href="./report.css"')
        report = report.replace('src="/phawm-logo.png"', 'src="./phawm-logo.png"')
        report = report.replace("PHAWM AI EVALUATION WORKBENCH · LOCAL PILOT", "PHAWM AI EVALUATION WORKBENCH · FICTIONAL DEMO")
        filename = "report.html" if prefix == "audit" else "second.html"
        (output / filename).write_text(report)
    (output / ".nojekyll").write_text("")
    return payload


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "preview")
    arguments = parser.parse_args()
    data = build(arguments.output)
    print(f"Built browse-only demo with {len(data['state']['records'])} fictional records: {arguments.output}")
