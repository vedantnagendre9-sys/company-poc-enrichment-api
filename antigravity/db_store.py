"""Thread-safe reader and upserter for master_internship_db.csv."""

import csv
import re
import threading
from collections import Counter, defaultdict
from pathlib import Path

DB_COLUMNS = [
    "Company Name",
    "Company Contact Count",
    "Contact Name",
    "Designation",
    "Email",
    "Phone Number",
    "LinkedIn URL",
    "Website",
    "Vertical",
    "Company Size",
    "City",
    "Country",
    "Unsubscribed",
    "Source Workbooks",
    "Source Tabs",
]

_LOCK = threading.Lock()


def canonical_company_key(name):
    s = re.sub(r"\s+", " ", (name or "")).strip().lower()
    if not s:
        return "(unknown company)"
    aliases = {
        "phone pay": "phonepe",
        "nobrokercom": "nobroker",
        "nobroker.com": "nobroker",
        "district by zomato": "zomato",
        "purplle.com": "purplle",
        "cashfree": "cashfree payments",
        "cashfree payments": "cashfree payments",
        "supermoney upi": "supermoney",
        "open finance": "open financial",
    }
    if s in aliases:
        return aliases[s]
    cleaned = re.sub(r"\b(pvt\.?|private|ltd\.?|limited|inc\.?|llp)\b", "", s)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.-")
    return aliases.get(cleaned, cleaned or s)


def extract_domain(url_or_domain):
    s = (url_or_domain or "").strip().lower()
    s = re.sub(r"^https?://", "", s)
    s = s.split("/")[0].split("?")[0]
    if s.startswith("www."):
        s = s[4:]
    return s


def load_db_rows(db_path):
    path = Path(db_path)
    if not path.exists():
        return []
    with _LOCK:
        with open(path, encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))


def get_db_stats(db_path):
    rows = load_db_rows(db_path)
    companies = {canonical_company_key(r.get("Company Name", "")) for r in rows}
    emails = {r.get("Email", "").strip().lower() for r in rows if r.get("Email", "").strip()}
    return {
        "total_contacts": len(rows),
        "unique_emails": len(emails),
        "unique_companies": len(companies),
        "db_path": str(db_path),
    }


def search_company_contacts(db_path, query="", domain=""):
    """Find existing contacts in the Master DB matching a company name or email domain."""
    rows = load_db_rows(db_path)
    q = (query or "").strip().lower()
    q_re = re.compile(rf"\b{re.escape(q)}\b", re.I) if q else None
    dom = extract_domain(domain)
    matches = []
    for r in rows:
        comp = r.get("Company Name") or ""
        em = (r.get("Email") or "").lower()
        web = extract_domain(r.get("Website") or "")
        if (q_re and q_re.search(comp)) or (dom and (em.endswith(f"@{dom}") or dom in web)):
            matches.append(r)
    return matches


def list_top_companies(db_path, limit=50):
    rows = load_db_rows(db_path)
    groups = defaultdict(list)
    for r in rows:
        groups[canonical_company_key(r.get("Company Name", ""))].append(r)
    summary = []
    for _, crows in groups.items():
        cname = Counter(r.get("Company Name") or "(Unknown)" for r in crows).most_common(1)[0][0]
        emails = [r["Email"] for r in crows if r.get("Email")]
        summary.append({
            "company": cname,
            "total_contacts": len(crows),
            "emails_count": len(emails),
            "sample_emails": emails[:5],
        })
    summary.sort(key=lambda x: (-x["emails_count"], -x["total_contacts"], x["company"].lower()))
    return summary[:limit]


def _pick_better(old_val, new_val):
    if not old_val:
        return new_val
    if not new_val:
        return old_val
    if len(new_val) > len(old_val) and old_val.lower() in new_val.lower():
        return new_val
    return old_val


def upsert_contacts(db_path, new_contacts):
    """Merge new contacts into master_internship_db.csv, deduplicating by email/LinkedIn/phone."""
    path = Path(db_path)
    with _LOCK:
        existing = []
        if path.exists():
            with open(path, encoding="utf-8-sig", newline="") as f:
                existing = list(csv.DictReader(f))

        by_key = {}
        for row in existing + new_contacts:
            em = (row.get("Email") or "").strip().lower()
            ph = re.sub(r"\D", "", row.get("Phone Number") or "")
            li = (row.get("LinkedIn URL") or "").strip().lower().rstrip("/")
            if em:
                key = ("email", em)
            elif ph:
                key = ("phone", ph, (row.get("Contact Name") or "").strip().lower())
            elif li:
                key = ("li", li)
            else:
                key = ("name", canonical_company_key(row.get("Company Name", "")), (row.get("Contact Name") or "").strip().lower())

            if key not in by_key:
                clean_row = {col: (row.get(col) or "").strip() for col in DB_COLUMNS}
                clean_row["Email"] = em
                by_key[key] = clean_row
            else:
                cur = by_key[key]
                for col in DB_COLUMNS:
                    if col in ("Company Contact Count", "Source Workbooks", "Source Tabs"):
                        continue
                    cur[col] = _pick_better(cur[col], (row.get(col) or "").strip())
                for src_col in ("Source Workbooks", "Source Tabs"):
                    parts = [p.strip() for p in cur[src_col].split(";") if p.strip()]
                    for p in (row.get(src_col) or "").split(";"):
                        p = p.strip()
                        if p and p not in parts:
                            parts.append(p)
                    cur[src_col] = "; ".join(parts)

        merged = list(by_key.values())
        counts = Counter(canonical_company_key(r["Company Name"]) for r in merged)
        for r in merged:
            r["Company Contact Count"] = str(counts[canonical_company_key(r["Company Name"])])

        merged.sort(
            key=lambda r: (
                -int(r["Company Contact Count"]),
                canonical_company_key(r["Company Name"]),
                r["Contact Name"].lower(),
                r["Email"],
            )
        )

        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=DB_COLUMNS)
            writer.writeheader()
            writer.writerows(merged)

    return {
        "previous_count": len(existing),
        "new_total_count": len(merged),
        "net_added": len(merged) - len(existing),
    }
