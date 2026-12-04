"""Build a static, browse-only demo from a fresh fictional example, never live data."""

import argparse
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
                "preview.json", "report.html", "ontology.ttl", "audit.ttl", "audit.jsonld", ".nojekyll"}
    if output.is_symlink() or (output.exists() and any(
            p.is_symlink() or not p.is_file() or p.name not in expected for p in output.iterdir())):
        raise ValueError("The output directory contains other files; choose an empty demo directory")
    with tempfile.TemporaryDirectory() as temporary:
        store = Store(temporary)
        try:
            store.seed()
            exported = store.export()
            records = exported["records"]
            if not records or not all(r["data"].get("synthetic") is True for r in records):
                raise ValueError("The demo must contain only fictional records")
            if exported["files"]:
                raise ValueError("The demo must not contain uploaded files")
            audit = next(r for r in records if r["kind"] == "audit")
            report = store.create_report(audit["id"], "Fictional example")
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
    index = index.replace("A local pilot for community-led audits of AI tools used on Wikidata.",
                          "Browse-only demonstration of community AI auditing, using fictional records.")
    index = index.replace("<title>PHAWM · Community Workbench</title>",
                          "<title>PHAWM · Read-only demo</title>")
    (output / "index.html").write_text(index)
    payload = {"state": {"records": records, "reports": [], "files": [], "schema": SCHEMA, "wikibase": None},
               "history": exported["history"]}
    (output / "preview.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2))
    graph = audit_graph(records, audit["id"], exported["history"])
    (output / "ontology.ttl").write_text(turtle(ontology_graph()))
    (output / "audit.ttl").write_text(turtle(graph))
    (output / "audit.jsonld").write_text(jsonld(graph))
    report = report_html(report).replace('href="/report.css"', 'href="./report.css"')
    report = report.replace('src="/phawm-logo.png"', 'src="./phawm-logo.png"')
    report = report.replace("PHAWM COMMUNITY WORKBENCH · LOCAL PILOT", "PHAWM COMMUNITY WORKBENCH · FICTIONAL DEMO")
    (output / "report.html").write_text(report)
    (output / ".nojekyll").write_text("")
    return payload


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "preview")
    arguments = parser.parse_args()
    data = build(arguments.output)
    print(f"Built browse-only demo with {len(data['state']['records'])} fictional records: {arguments.output}")
