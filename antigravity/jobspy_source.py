"""JobSpy integration to discover Indian companies actively hiring for target business/product roles."""

import math
import re
from collections import defaultdict

from .config import get_config
from .db_store import extract_domain, search_company_contacts

try:
    from jobspy import scrape_jobs as _scrape_jobs
except ImportError:
    _scrape_jobs = None

TRACK_SEARCH_TERMS = {
    "all_business": ["Founder's Office", "Product Manager Intern", "Supply Chain", "Growth"],
    "founders_office": ["Founder's Office"],
    "pm_intern": ["Product Manager Intern"],
    "supply_chain": ["Supply Chain Operations"],
    "growth": ["Growth Marketing"],
    "hr": ["Talent Acquisition Intern"],
}


def is_jobspy_available():
    return _scrape_jobs is not None


def _clean_cell(val):
    if val is None:
        return ""
    if isinstance(val, float) and math.isnan(val):
        return ""
    s = str(val).strip()
    return "" if s.lower() in ("nan", "none", "nat") else s


def _parse_emails_field(val):
    s = _clean_cell(val)
    if not s:
        return []
    found = re.findall(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", s)
    out = []
    for e in found:
        el = e.lower()
        if el not in out:
            out.append(el)
    return out


def discover_hiring_companies(
    search_term="",
    track="all_business",
    location="India",
    sites=None,
    results_wanted=15,
    hours_old=168,
    country_indeed="India",
    cfg=None,
):
    """Query JobSpy for active openings and group results company-wise with Master DB matches."""
    if _scrape_jobs is None:
        return {
            "available": False,
            "error": "python-jobspy is not installed in this Python environment. Activate .venv or run: pip install python-jobspy",
            "total_jobs": 0,
            "unique_companies": 0,
            "companies": [],
        }

    cfg = cfg or get_config()
    terms = [search_term.strip()] if (search_term or "").strip() else TRACK_SEARCH_TERMS.get(track, TRACK_SEARCH_TERMS["all_business"])
    site_list = sites or ["indeed", "naukri"]

    all_rows = []
    errors = []
    for term in terms:
        try:
            df = _scrape_jobs(
                site_name=site_list,
                search_term=term,
                location=location,
                country_indeed=country_indeed,
                results_wanted=int(results_wanted),
                hours_old=int(hours_old) if hours_old else None,
                verbose=0,
            )
            if df is not None and len(df) > 0:
                for rec in df.to_dict(orient="records"):
                    rec["_matched_term"] = term
                    all_rows.append(rec)
        except Exception as exc:
            errors.append(f"{term}: {exc}")

    grouped = defaultdict(lambda: {
        "company": "",
        "domain": "",
        "company_url": "",
        "jobs": [],
        "posting_emails": [],
        "sites": [],
    })

    for rec in all_rows:
        comp = _clean_cell(rec.get("company"))
        if not comp:
            continue
        ckey = comp.lower()
        entry = grouped[ckey]
        if not entry["company"]:
            entry["company"] = comp
        comp_url = _clean_cell(rec.get("company_url") or rec.get("company_url_direct"))
        if comp_url and not entry["company_url"]:
            entry["company_url"] = comp_url
            entry["domain"] = extract_domain(comp_url)

        site = _clean_cell(rec.get("site"))
        if site and site not in entry["sites"]:
            entry["sites"].append(site)

        for em in _parse_emails_field(rec.get("emails")):
            if em not in entry["posting_emails"]:
                entry["posting_emails"].append(em)

        entry["jobs"].append({
            "title": _clean_cell(rec.get("title")),
            "location": _clean_cell(rec.get("location")),
            "site": site,
            "matched_term": rec.get("_matched_term", ""),
            "job_url": _clean_cell(rec.get("job_url") or rec.get("job_url_direct")),
            "date_posted": _clean_cell(rec.get("date_posted")),
        })

    companies = []
    for entry in grouped.values():
        db_matches = search_company_contacts(
            cfg["master_db_path"],
            query=entry["company"],
            domain=entry["domain"],
        )
        db_emails = [m["Email"] for m in db_matches if m.get("Email")]
        entry["master_db_contacts_count"] = len(db_matches)
        entry["master_db_sample_emails"] = db_emails[:10]
        companies.append(entry)

    companies.sort(key=lambda c: (-len(c["jobs"]), -c["master_db_contacts_count"], c["company"].lower()))

    return {
        "available": True,
        "terms_searched": terms,
        "sites": site_list,
        "location": location,
        "total_jobs": len(all_rows),
        "unique_companies": len(companies),
        "companies": companies,
        "errors": errors,
    }
