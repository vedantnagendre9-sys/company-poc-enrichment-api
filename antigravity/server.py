"""Zero-dependency HTTP REST API server for POC discovery and email extraction."""

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .config import get_config
from .db_store import get_db_stats, list_top_companies, search_company_contacts, upsert_contacts
from .discovery import discover_company_pocs
from .email_finder import extract_emails_for_pocs
from .jobspy_source import discover_hiring_companies, is_jobspy_available

EXPLORER_HTML = """<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <title>Antigravity — India Company POC & Email API</title>
  <style>
    body { font-family: system-ui, -apple-system, sans-serif; max-width: 960px; margin: 32px auto; padding: 0 16px; color: #111; }
    h1 { margin-bottom: 4px; }
    .card { border: 1px solid #ddd; border-radius: 8px; padding: 16px; margin: 16px 0; }
    input, select, button { padding: 8px 10px; margin: 4px 6px 4px 0; font-size: 14px; }
    button { background: #1a73e8; color: #fff; border: 0; border-radius: 6px; cursor: pointer; }
    pre { background: #f6f8fa; padding: 12px; border-radius: 6px; overflow: auto; max-height: 460px; font-size: 13px; }
  </style>
</head>
<body>
  <h1>Antigravity POC & Email API</h1>
  <p>Stage 1: Discover approachable POCs (Master DB, public site, ATS boards, Hunter/Apollo/Tomba). Stage 2: Extract &amp; verify work emails.</p>
  <div class="card">
    <input id="company" placeholder="Company (e.g. xPay, Weekday)" value="xPay" />
    <input id="domain" placeholder="Domain (e.g. xpaycheckout.com)" value="xpaycheckout.com" />
    <select id="track">
      <option value="all_business">All Business (Founder's Office, PM, Supply Chain, Growth)</option>
      <option value="founders_office">Founder's Office / Strategy</option>
      <option value="pm_intern">Product Management</option>
      <option value="supply_chain">Supply Chain / Operations</option>
      <option value="growth">Growth / Business Dev</option>
      <option value="hr">HR / Campus Recruiting</option>
      <option value="founders">Founders / C-Suite</option>
      <option value="tech_intern">Tech / Engineering</option>
    </select>
    <button onclick="runPipeline()">Find POCs &amp; Emails</button>
    <button onclick="searchDb()">Search Local DB Only</button>
  </div>
  <div class="card">
    <strong>JobSpy: Find Companies Actively Hiring in India</strong><br/>
    <input id="jobTerm" placeholder="Role (blank uses selected track)" value="" />
    <input id="jobLoc" placeholder="Location" value="India" />
    <input id="jobLimit" type="number" value="10" style="width:70px" />
    <label><input id="jobEnrich" type="checkbox" /> Run POC &amp; Email pipeline on top 5</label>
    <button onclick="discoverJobs()">Find Hiring Companies</button>
  </div>
  <pre id="out">Click a button to test the API...</pre>
  <script>
    async function runPipeline() {
      document.getElementById('out').textContent = 'Running discovery + email extraction...';
      const r = await fetch('/api/pipeline/company', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
          company: document.getElementById('company').value,
          domain: document.getElementById('domain').value,
          track: document.getElementById('track').value,
          include_web: true,
          include_ats: true,
          generate_patterns: true
        })
      });
      document.getElementById('out').textContent = JSON.stringify(await r.json(), null, 2);
    }
    async function searchDb() {
      const q = encodeURIComponent(document.getElementById('company').value);
      const r = await fetch('/api/db/company?q=' + q);
      document.getElementById('out').textContent = JSON.stringify(await r.json(), null, 2);
    }
    async function discoverJobs() {
      document.getElementById('out').textContent = 'Searching Naukri & Indeed via JobSpy (may take 10-25s)...';
      const r = await fetch('/api/jobs/discover', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
          search_term: document.getElementById('jobTerm').value,
          track: document.getElementById('track').value,
          location: document.getElementById('jobLoc').value,
          results_wanted: Number(document.getElementById('jobLimit').value || 10),
          enrich_pocs: document.getElementById('jobEnrich').checked
        })
      });
      document.getElementById('out').textContent = JSON.stringify(await r.json(), null, 2);
    }
  </script>
</body>
</html>
"""


def run_company_pipeline(payload, cfg=None):
    """Execute Stage 1 (POC discovery) -> Stage 2 (email extraction) -> optional DB upsert."""
    cfg = cfg or get_config()
    company = (payload.get("company") or "").strip()
    domain = (payload.get("domain") or "").strip()
    track = payload.get("track") or "pm_intern"

    stage1 = discover_company_pocs(
        company=company,
        domain=domain,
        track=track,
        ats_slug=payload.get("ats_slug", ""),
        github_org=payload.get("github_org", ""),
        include_web=payload.get("include_web", True),
        include_ats=payload.get("include_ats", True),
        include_github=payload.get("include_github", False),
        seed_pocs=payload.get("seed_pocs"),
        cfg=cfg,
    )

    stage2 = extract_emails_for_pocs(
        domain=stage1["domain"] or domain,
        pocs=stage1["pocs"],
        company=company,
        generate_patterns=payload.get("generate_patterns", True),
        verify=payload.get("verify", False),
        cfg=cfg,
    )

    result = {
        "company": stage1["company"],
        "domain": stage2["domain"],
        "track": track,
        "mx": stage2["mx"],
        "ats": stage1["ats"],
        "website_scan": stage1["website_scan"],
        "b2b_sources_used": stage1["b2b_sources_used"],
        "total_pocs": len(stage2["pocs"]),
        "pocs_with_email": sum(1 for p in stage2["pocs"] if p.get("email")),
        "pocs": stage2["pocs"],
    }

    if payload.get("save_to_db"):
        to_save = []
        for p in stage2["pocs"]:
            if p.get("email") or p.get("linkedin_url") or p.get("phone"):
                to_save.append({
                    "Company Name": company or stage2["domain"],
                    "Contact Name": p.get("name", ""),
                    "Designation": p.get("title", ""),
                    "Email": p.get("email", ""),
                    "Phone Number": p.get("phone", ""),
                    "LinkedIn URL": p.get("linkedin_url", ""),
                    "Website": f"https://{stage2['domain']}" if stage2["domain"] else "",
                    "Country": "India",
                    "Source Workbooks": "Antigravity API",
                    "Source Tabs": f"Antigravity API::{p.get('email_source') or p.get('source') or 'pipeline'}",
                })
        result["db_upsert"] = upsert_contacts(cfg["master_db_path"], to_save)

    return result


class AntigravityHandler(BaseHTTPRequestHandler):
    def _send_json(self, code, data):
        body = json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, code, html):
        body = html.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        return json.loads(raw) if raw.strip() else {}

    def do_GET(self):
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        cfg = get_config()

        if parsed.path == "/":
            return self._send_html(200, EXPLORER_HTML)

        if parsed.path == "/health":
            return self._send_json(200, {
                "status": "ok",
                "db": get_db_stats(cfg["master_db_path"]),
                "jobspy_installed": is_jobspy_available(),
                "configured_keys": {
                    "apollo": bool(cfg["apollo_api_key"]),
                    "hunter": bool(cfg["hunter_api_key"]),
                    "tomba": bool(cfg["tomba_key"] and cfg["tomba_secret"]),
                    "github": bool(cfg["github_token"]),
                },
            })

        if parsed.path == "/api/db/company":
            q = (qs.get("q") or [""])[0]
            dom = (qs.get("domain") or [""])[0]
            matches = search_company_contacts(cfg["master_db_path"], query=q, domain=dom)
            return self._send_json(200, {"query": q, "domain": dom, "count": len(matches), "contacts": matches})

        if parsed.path == "/api/db/companies":
            limit = int((qs.get("limit") or ["50"])[0])
            return self._send_json(200, {"companies": list_top_companies(cfg["master_db_path"], limit=limit)})

        if parsed.path == "/api/jobs/discover":
            res = discover_hiring_companies(
                search_term=payload.get("search_term", ""),
                track=payload.get("track", "all_business"),
                location=payload.get("location", "India"),
                sites=payload.get("sites"),
                results_wanted=payload.get("results_wanted", 15),
                hours_old=payload.get("hours_old", 168),
                country_indeed=payload.get("country_indeed", "India"),
                cfg=cfg,
            )
            if payload.get("enrich_pocs") and res.get("companies"):
                top_n = int(payload.get("enrich_limit", 5))
                track = payload.get("track", "all_business")
                save_to_db = bool(payload.get("save_to_db", False))
                enriched = []
                for comp_entry in res["companies"][:top_n]:
                    enriched.append(run_company_pipeline({
                        "company": comp_entry["company"],
                        "domain": comp_entry["domain"],
                        "track": track,
                        "include_web": payload.get("include_web", True),
                        "include_ats": payload.get("include_ats", True),
                        "generate_patterns": payload.get("generate_patterns", True),
                        "save_to_db": save_to_db,
                    }, cfg=cfg))
                res["enriched_companies"] = enriched
            status_code = 200 if res.get("available") else 503
            return self._send_json(status_code, res)

        if parsed.path == "/api/import/contacts":
            raw_rows = payload.get("contacts", [])
            source_name = (payload.get("source") or "Chrome Extension Import").strip()
            normalized = []
            for r in raw_rows:
                cname = (r.get("Contact Name") or r.get("name") or f"{r.get('First Name', '')} {r.get('Last Name', '')}").strip()
                normalized.append({
                    "Company Name": (r.get("Company Name") or r.get("company") or r.get("Company") or "").strip(),
                    "Contact Name": cname,
                    "Designation": (r.get("Designation") or r.get("title") or r.get("Title") or "").strip(),
                    "Email": (r.get("Email") or r.get("email") or "").strip().lower(),
                    "Phone Number": (r.get("Phone Number") or r.get("phone") or r.get("Mobile") or r.get("Number") or "").strip(),
                    "LinkedIn URL": (r.get("LinkedIn URL") or r.get("linkedin_url") or r.get("Person Linkedin Url") or "").strip(),
                    "Website": (r.get("Website") or r.get("website") or "").strip(),
                    "City": (r.get("City") or r.get("city") or "").strip(),
                    "Country": (r.get("Country") or r.get("country") or "India").strip(),
                    "Source Workbooks": source_name,
                    "Source Tabs": f"{source_name}::import",
                })
            stats = upsert_contacts(cfg["master_db_path"], normalized)
            return self._send_json(200, {"imported": len(normalized), "db_upsert": stats})

        return self._send_json(404, {"error": f"Unknown route: {parsed.path}"})

    def do_POST(self):
        parsed = urlparse(self.path)
        cfg = get_config()
        try:
            payload = self._read_json()
        except Exception as exc:
            return self._send_json(400, {"error": f"Invalid JSON body: {exc}"})

        if parsed.path == "/api/pocs/discover":
            res = discover_company_pocs(
                company=payload.get("company", ""),
                domain=payload.get("domain", ""),
                track=payload.get("track", "pm_intern"),
                ats_slug=payload.get("ats_slug", ""),
                github_org=payload.get("github_org", ""),
                include_web=payload.get("include_web", True),
                include_ats=payload.get("include_ats", True),
                include_github=payload.get("include_github", False),
                seed_pocs=payload.get("seed_pocs"),
                cfg=cfg,
            )
            return self._send_json(200, res)

        if parsed.path == "/api/emails/extract":
            res = extract_emails_for_pocs(
                domain=payload.get("domain", ""),
                pocs=payload.get("pocs", []),
                company=payload.get("company", ""),
                generate_patterns=payload.get("generate_patterns", True),
                verify=payload.get("verify", False),
                cfg=cfg,
            )
            return self._send_json(200, res)

        if parsed.path == "/api/pipeline/company":
            return self._send_json(200, run_company_pipeline(payload, cfg=cfg))

        if parsed.path == "/api/pipeline/batch":
            companies = payload.get("companies", [])
            track = payload.get("track", "pm_intern")
            save_to_db = bool(payload.get("save_to_db", False))
            results = []
            for entry in companies:
                item = dict(entry) if isinstance(entry, dict) else {"company": str(entry)}
                item.setdefault("track", track)
                item.setdefault("save_to_db", save_to_db)
                item.setdefault("include_web", payload.get("include_web", True))
                item.setdefault("include_ats", payload.get("include_ats", True))
                item.setdefault("generate_patterns", payload.get("generate_patterns", True))
                results.append(run_company_pipeline(item, cfg=cfg))
            return self._send_json(200, {"processed": len(results), "results": results})

        if parsed.path == "/api/jobs/discover":
            res = discover_hiring_companies(
                search_term=payload.get("search_term", ""),
                track=payload.get("track", "all_business"),
                location=payload.get("location", "India"),
                sites=payload.get("sites"),
                results_wanted=payload.get("results_wanted", 15),
                hours_old=payload.get("hours_old", 168),
                country_indeed=payload.get("country_indeed", "India"),
                cfg=cfg,
            )
            if payload.get("enrich_pocs") and res.get("companies"):
                top_n = int(payload.get("enrich_limit", 5))
                track = payload.get("track", "all_business")
                save_to_db = bool(payload.get("save_to_db", False))
                enriched = []
                for comp_entry in res["companies"][:top_n]:
                    enriched.append(run_company_pipeline({
                        "company": comp_entry["company"],
                        "domain": comp_entry["domain"],
                        "track": track,
                        "include_web": payload.get("include_web", True),
                        "include_ats": payload.get("include_ats", True),
                        "generate_patterns": payload.get("generate_patterns", True),
                        "save_to_db": save_to_db,
                    }, cfg=cfg))
                res["enriched_companies"] = enriched
            status_code = 200 if res.get("available") else 503
            return self._send_json(status_code, res)

        if parsed.path == "/api/import/contacts":
            raw_rows = payload.get("contacts", [])
            source_name = (payload.get("source") or "Chrome Extension Import").strip()
            normalized = []
            for r in raw_rows:
                cname = (r.get("Contact Name") or r.get("name") or f"{r.get('First Name', '')} {r.get('Last Name', '')}").strip()
                normalized.append({
                    "Company Name": (r.get("Company Name") or r.get("company") or r.get("Company") or "").strip(),
                    "Contact Name": cname,
                    "Designation": (r.get("Designation") or r.get("title") or r.get("Title") or "").strip(),
                    "Email": (r.get("Email") or r.get("email") or "").strip().lower(),
                    "Phone Number": (r.get("Phone Number") or r.get("phone") or r.get("Mobile") or r.get("Number") or "").strip(),
                    "LinkedIn URL": (r.get("LinkedIn URL") or r.get("linkedin_url") or r.get("Person Linkedin Url") or "").strip(),
                    "Website": (r.get("Website") or r.get("website") or "").strip(),
                    "City": (r.get("City") or r.get("city") or "").strip(),
                    "Country": (r.get("Country") or r.get("country") or "India").strip(),
                    "Source Workbooks": source_name,
                    "Source Tabs": f"{source_name}::import",
                })
            stats = upsert_contacts(cfg["master_db_path"], normalized)
            return self._send_json(200, {"imported": len(normalized), "db_upsert": stats})

        return self._send_json(404, {"error": f"Unknown route: {parsed.path}"})

    def log_message(self, format, *args):
        # Keep stdout clean when running tests; log to stderr concisely.
        sys.stderr.write(f"[antigravity] {self.address_string()} - {format % args}\n")


def serve(host="127.0.0.1", port=8000):
    server = ThreadingHTTPServer((host, port), AntigravityHandler)
    print(f"Antigravity API listening on http://{host}:{port}")
    server.serve_forever()


if __name__ == "__main__":
    serve()
