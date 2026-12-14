"""Stage 1: Company POC discovery from Master DB, public websites, ATS boards, GitHub, and B2B APIs."""

import json
import re
from html.parser import HTMLParser
from urllib import robotparser
from urllib.parse import urljoin

import requests

from .config import ATS_ROLE_KEYWORDS, get_config, score_poc
from .db_store import extract_domain, search_company_contacts

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
NOISE_PREFIXES = ("noreply@", "no-reply@", "donotreply@", "mailer-daemon@", "privacy@", "legal@", "abuse@")
ROLE_INBOX_PREFIXES = ("careers@", "jobs@", "hr@", "talent@", "hiring@", "recruit@", "internships@", "hello@", "team@", "founders@")
USER_AGENT = "AntigravityInternshipFinder/1.0 (+public-contact-discovery)"


class _PageExtractor(HTMLParser):
    """Lightweight stdlib HTML extractor for mailto links, JSON-LD, and text snippets."""

    def __init__(self):
        super().__init__()
        self.mailto_emails = []
        self.json_ld_blocks = []
        self.text_chunks = []
        self._in_script_ld = False
        self._in_ignored = False
        self._ld_buf = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        attr_map = dict(attrs)
        if t == "a":
            href = (attr_map.get("href") or "").strip()
            if href.lower().startswith("mailto:"):
                addr = href[7:].split("?")[0].strip().lower()
                if EMAIL_RE.fullmatch(addr) and addr not in self.mailto_emails:
                    self.mailto_emails.append(addr)
        elif t == "script" and (attr_map.get("type") or "").lower() == "application/ld+json":
            self._in_script_ld = True
            self._ld_buf = []
        elif t in ("script", "style", "noscript"):
            self._in_ignored = True

    def handle_endtag(self, tag):
        t = tag.lower()
        if t == "script" and self._in_script_ld:
            self._in_script_ld = False
            raw = "".join(self._ld_buf).strip()
            if raw:
                self.json_ld_blocks.append(raw)
        elif t in ("script", "style", "noscript"):
            self._in_ignored = False

    def handle_data(self, data):
        if self._in_script_ld:
            self._ld_buf.append(data)
        elif not self._in_ignored and data.strip():
            self.text_chunks.append(data.strip())


def _robots_allows(base_url, path, timeout=4.0):
    try:
        rp = robotparser.RobotFileParser()
        robots_url = urljoin(base_url, "/robots.txt")
        r = requests.get(robots_url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
        if r.status_code == 200:
            rp.parse(r.text.splitlines())
            return rp.can_fetch(USER_AGENT, urljoin(base_url, path))
    except Exception:
        pass
    return True


def _extract_people_from_jsonld(blocks):
    people = []

    def walk(node):
        if isinstance(node, list):
            for x in node:
                walk(x)
        elif isinstance(node, dict):
            ntype = str(node.get("@type", "")).lower()
            if "person" in ntype and node.get("name"):
                people.append({
                    "name": str(node["name"]).strip(),
                    "title": str(node.get("jobTitle") or "").strip(),
                    "email": str(node.get("email") or "").replace("mailto:", "").strip().lower(),
                    "source": "website_jsonld",
                })
            for v in node.values():
                walk(v)

    for raw in blocks:
        try:
            walk(json.loads(raw))
        except Exception:
            continue
    return people


def crawl_public_website(domain, timeout=6.0):
    """Fetch public company pages (respecting robots.txt) for emails and team/founder POCs."""
    dom = extract_domain(domain)
    if not dom:
        return {"emails": [], "pocs": [], "pages_checked": [], "errors": []}

    base_url = f"https://{dom}"
    candidate_paths = [
        "/", "/about", "/about-us", "/team", "/our-team", "/leadership",
        "/founders", "/people", "/careers", "/jobs", "/work-with-us",
        "/contact", "/contact-us", "/company", "/privacy", "/privacy-policy", "/terms",
    ]
    found_emails = []
    found_pocs = []
    pages_checked = []
    errors = []

    for path in candidate_paths:
        if not _robots_allows(base_url, path, timeout=min(timeout, 4.0)):
            errors.append(f"robots.txt disallowed {path}")
            continue
        url = urljoin(base_url, path)
        try:
            r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=timeout, allow_redirects=True)
            if r.status_code >= 400 or "text/html" not in (r.headers.get("Content-Type") or "").lower():
                continue
            pages_checked.append(r.url)
            parser = _PageExtractor()
            parser.feed(r.text)
            text_blob = " ".join(parser.text_chunks)
            all_emails = list(parser.mailto_emails)
            for m in EMAIL_RE.findall(text_blob):
                em = m.lower()
                if em not in all_emails:
                    all_emails.append(em)
            for em in all_emails:
                if any(em.startswith(p) for p in NOISE_PREFIXES):
                    continue
                if em not in found_emails:
                    found_emails.append(em)
            for p in _extract_people_from_jsonld(parser.json_ld_blocks):
                if p not in found_pocs:
                    found_pocs.append(p)
        except Exception as exc:
            errors.append(f"{path}: {exc}")

    for em in found_emails:
        if any(em.startswith(p) for p in ROLE_INBOX_PREFIXES) or em.endswith(f"@{dom}"):
            found_pocs.append({
                "name": "",
                "title": "Public Hiring / Contact Inbox" if any(em.startswith(p) for p in ROLE_INBOX_PREFIXES) else "Public Team Contact",
                "email": em,
                "source": "website_public_page",
            })

    return {
        "emails": found_emails,
        "pocs": found_pocs,
        "pages_checked": pages_checked,
        "errors": errors[:5],
    }


def check_public_ats(slug, timeout=6.0):
    """Query unauthenticated public Greenhouse, Lever, and Ashby job boards for open intern/PM roles."""
    s = re.sub(r"[^a-z0-9\-_]", "", (slug or "").strip().lower())
    if not s:
        return {"ats": None, "total_jobs": 0, "intern_or_pm_jobs": []}

    endpoints = [
        ("greenhouse", f"https://boards-api.greenhouse.io/v1/boards/{s}/jobs"),
        ("lever", f"https://api.lever.co/v0/postings/{s}?mode=json"),
        ("ashby", f"https://api.ashbyhq.com/posting-api/job-board/{s}"),
    ]

    for provider, url in endpoints:
        try:
            r = requests.get(url, timeout=timeout)
            if not r.ok:
                continue
            data = r.json()
            jobs = []
            if provider == "greenhouse":
                for j in data.get("jobs", []):
                    jobs.append({
                        "title": j.get("title", ""),
                        "location": (j.get("location") or {}).get("name", ""),
                        "url": j.get("absolute_url", ""),
                    })
            elif provider == "lever":
                if isinstance(data, list):
                    for j in data:
                        jobs.append({
                            "title": j.get("text", ""),
                            "location": (j.get("categories") or {}).get("location", ""),
                            "url": j.get("hostedUrl", ""),
                        })
            elif provider == "ashby":
                for j in data.get("jobs", []):
                    jobs.append({
                        "title": j.get("title", ""),
                        "location": j.get("location", ""),
                        "url": j.get("jobUrl", ""),
                    })
            if jobs:
                relevant = [
                    j for j in jobs
                    if any(k in (j["title"] or "").lower() for k in ATS_ROLE_KEYWORDS)
                ]
                return {
                    "ats": provider,
                    "board_url": url,
                    "total_jobs": len(jobs),
                    "matching_roles": relevant[:25],
                }
        except Exception:
            continue

    return {"ats": None, "total_jobs": 0, "matching_roles": []}


def fetch_github_org_pocs(org_slug, github_token="", timeout=6.0):
    """Fetch public GitHub org members who explicitly display a public email or name."""
    org = re.sub(r"[^a-zA-Z0-9\-]", "", (org_slug or "").strip())
    if not org:
        return []
    headers = {"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT}
    if github_token:
        headers["Authorization"] = f"Bearer {github_token}"
    pocs = []
    try:
        r = requests.get(f"https://api.github.com/orgs/{org}/members", params={"per_page": 20}, headers=headers, timeout=timeout)
        if not r.ok:
            return []
        for m in r.json()[:10]:
            login = m.get("login")
            if not login:
                continue
            ur = requests.get(f"https://api.github.com/users/{login}", headers=headers, timeout=timeout)
            if ur.ok:
                u = ur.json()
                if u.get("email") or u.get("name"):
                    pocs.append({
                        "name": u.get("name") or login,
                        "title": (u.get("bio") or "Engineering / Tech Team (GitHub)")[:120],
                        "email": (u.get("email") or "").lower(),
                        "github_url": u.get("html_url", ""),
                        "source": "github_public_api",
                    })
    except Exception:
        pass
    return pocs


def search_b2b_pocs(domain, company, track="pm_intern", cfg=None):
    """Query Hunter / Apollo / Tomba official APIs for approachable POCs if API keys are set."""
    cfg = cfg or get_config()
    dom = extract_domain(domain)
    pocs = []
    sources_used = []

    if cfg["hunter_api_key"] and dom:
        try:
            r = requests.get(
                "https://api.hunter.io/v2/domain-search",
                params={"domain": dom, "limit": 20, "api_key": cfg["hunter_api_key"]},
                timeout=cfg["http_timeout"],
            )
            if r.ok:
                sources_used.append("hunter_domain_search")
                for e in (r.json().get("data") or {}).get("emails", []):
                    full_name = " ".join(x for x in (e.get("first_name"), e.get("last_name")) if x).strip()
                    pocs.append({
                        "name": full_name,
                        "title": e.get("position") or e.get("department") or "",
                        "email": (e.get("value") or "").lower(),
                        "linkedin_url": e.get("linkedin") or "",
                        "email_status": "hunter_domain_search",
                        "source": "hunter_api",
                    })
        except Exception:
            pass

    if cfg["apollo_api_key"] and (dom or company):
        titles_by_track = {
            "all_business": [
                "Founder's Office", "Chief of Staff", "Product Manager", "Head of Product",
                "Supply Chain", "Head of Operations", "Head of Growth", "Strategy",
                "University Recruiter", "Talent Acquisition", "Founder", "CEO",
            ],
            "founders_office": ["Founder's Office", "Chief of Staff", "Strategy", "Founder", "Co-Founder", "CEO"],
            "pm_intern": ["Product Manager", "Head of Product", "VP Product", "University Recruiter", "Talent Acquisition", "Founder", "CEO"],
            "supply_chain": ["Supply Chain", "Head of Supply Chain", "Operations", "Head of Operations", "COO", "Logistics", "Procurement"],
            "growth": ["Head of Growth", "Growth Manager", "Business Development", "Category Manager", "Marketing", "Founder's Office"],
            "tech_intern": ["CTO", "VP Engineering", "Head of Engineering", "Engineering Manager", "University Recruiter", "Founder"],
            "hr": ["University Recruiter", "Campus Recruiter", "Talent Acquisition", "HR", "People Operations"],
            "founders": ["Founder", "Co-Founder", "CEO", "COO", "CTO"],
        }
        try:
            r = requests.post(
                "https://api.apollo.io/api/v1/mixed_people/search",
                headers={"X-Api-Key": cfg["apollo_api_key"], "Content-Type": "application/json"},
                json={
                    "q_organization_domains": dom if dom else None,
                    "q_organization_name": company if not dom else None,
                    "person_titles": titles_by_track.get(track, titles_by_track["pm_intern"]),
                    "page": 1,
                    "per_page": 25,
                },
                timeout=cfg["http_timeout"],
            )
            if r.ok:
                sources_used.append("apollo_people_search")
                for p in r.json().get("people", []):
                    em = (p.get("email") or "").lower()
                    if em.startswith("email_not_unlocked"):
                        em = ""
                    pocs.append({
                        "name": p.get("name") or "",
                        "title": p.get("title") or "",
                        "email": em,
                        "linkedin_url": p.get("linkedin_url") or "",
                        "email_status": "apollo_verified" if em else "needs_unlock",
                        "source": "apollo_api",
                    })
        except Exception:
            pass

    if cfg["tomba_key"] and cfg["tomba_secret"] and dom:
        try:
            r = requests.get(
                "https://api.tomba.io/v1/domain-search",
                headers={"X-Tomba-Key": cfg["tomba_key"], "X-Tomba-Secret": cfg["tomba_secret"]},
                params={"domain": dom},
                timeout=cfg["http_timeout"],
            )
            if r.ok:
                sources_used.append("tomba_domain_search")
                for e in (r.json().get("data") or {}).get("emails", []):
                    pocs.append({
                        "name": e.get("full_name") or "",
                        "title": e.get("position") or "",
                        "email": (e.get("email") or "").lower(),
                        "linkedin_url": e.get("linkedin") or "",
                        "email_status": "tomba_domain_search",
                        "source": "tomba_api",
                    })
        except Exception:
            pass

    return pocs, sources_used


def search_open_web_apis(domain, company, track="pm_intern", cfg=None):
    """Query free-tier web search APIs (Serper / Google CSE) for public mentions of emails & POCs."""
    cfg = cfg or get_config()
    dom = extract_domain(domain)
    comp = (company or "").strip()
    if not (dom or comp):
        return [], []

    role_terms = {
        "all_business": '"Founder\'s Office" OR "Product Manager" OR "Supply Chain" OR "Growth" OR "Operations" OR "Recruiter"',
        "founders_office": '"Founder\'s Office" OR "Chief of Staff" OR "Strategy" OR "Founder"',
        "pm_intern": '"Product Manager" OR "Head of Product" OR "Founder" OR "Recruiter"',
        "supply_chain": '"Supply Chain" OR "Operations" OR "Logistics" OR "Procurement" OR "COO"',
        "growth": '"Growth" OR "Business Development" OR "Category" OR "Marketing" OR "Partnerships"',
        "tech_intern": '"CTO" OR "Head of Engineering" OR "Founder" OR "Recruiter"',
        "hr": '"Talent Acquisition" OR "HR" OR "Recruiter" OR "Campus"',
        "founders": '"Founder" OR "Co-Founder" OR "CEO"',
    }.get(track, '"Founder\'s Office" OR "Product Manager" OR "Supply Chain" OR "Growth" OR "Recruiter"')

    query = f'("@{dom}" OR site:{dom}) ({role_terms})' if dom else f'"{comp}" ({role_terms})'
    pocs = []
    sources_used = []
    snippets_to_scan = []

    if cfg.get("serper_api_key"):
        try:
            r = requests.post(
                "https://google.serper.dev/search",
                headers={"X-API-KEY": cfg["serper_api_key"], "Content-Type": "application/json"},
                json={"q": query, "num": 10},
                timeout=cfg["http_timeout"],
            )
            if r.ok:
                sources_used.append("serper_web_search")
                for item in r.json().get("organic", []):
                    snippets_to_scan.append((item.get("title", ""), item.get("snippet", ""), item.get("link", "")))
        except Exception:
            pass

    if cfg.get("google_cse_key") and cfg.get("google_cse_cx"):
        try:
            r = requests.get(
                "https://www.googleapis.com/customsearch/v1",
                params={"key": cfg["google_cse_key"], "cx": cfg["google_cse_cx"], "q": query, "num": 10},
                timeout=cfg["http_timeout"],
            )
            if r.ok:
                sources_used.append("google_cse")
                for item in r.json().get("items", []):
                    snippets_to_scan.append((item.get("title", ""), item.get("snippet", ""), item.get("link", "")))
        except Exception:
            pass

    for title, snippet, link in snippets_to_scan:
        blob = f"{title} {snippet}"
        for em in EMAIL_RE.findall(blob):
            em_l = em.lower()
            if not any(em_l.startswith(p) for p in NOISE_PREFIXES):
                pocs.append({
                    "name": "",
                    "title": title[:120],
                    "email": em_l,
                    "email_status": "web_search_public",
                    "source": f"open_web_search ({link})",
                })

    return pocs, sources_used


def discover_company_pocs(
    company="",
    domain="",
    track="pm_intern",
    ats_slug="",
    github_org="",
    include_web=True,
    include_ats=True,
    include_github=False,
    seed_pocs=None,
    cfg=None,
):
    """Discover and rank approachable POCs for a target company across all sanctioned sources."""
    cfg = cfg or get_config()
    dom = extract_domain(domain)
    comp = (company or "").strip()

    raw_pocs = []
    for p in seed_pocs or []:
        raw_pocs.append({
            "name": (p.get("name") or "").strip(),
            "title": (p.get("title") or "").strip(),
            "email": (p.get("email") or "").strip().lower(),
            "linkedin_url": (p.get("linkedin_url") or "").strip(),
            "source": "seed_input",
        })

    # 1. Local Master DB
    db_matches = search_company_contacts(cfg["master_db_path"], query=comp, domain=dom)
    for m in db_matches:
        raw_pocs.append({
            "name": m.get("Contact Name", ""),
            "title": m.get("Designation", ""),
            "email": (m.get("Email") or "").lower(),
            "phone": m.get("Phone Number", ""),
            "linkedin_url": m.get("LinkedIn URL", ""),
            "email_status": "master_db",
            "source": m.get("Source Workbooks", "master_db"),
        })
        if not dom and m.get("Website"):
            dom = extract_domain(m["Website"])

    # 2. Public company website crawl
    web_info = {"emails": [], "pocs": [], "pages_checked": [], "errors": []}
    if include_web and dom:
        web_info = crawl_public_website(dom, timeout=min(cfg["http_timeout"], 6.0))
        raw_pocs.extend(web_info["pocs"])

    # 3. Public ATS job board (Greenhouse / Lever / Ashby)
    ats_info = {"ats": None, "total_jobs": 0, "intern_or_pm_jobs": []}
    slug = ats_slug or re.sub(r"[^a-z0-9]", "", comp.lower())
    if include_ats and slug:
        ats_info = check_public_ats(slug, timeout=min(cfg["http_timeout"], 6.0))

    # 4. Public GitHub org members
    if include_github and (github_org or slug):
        raw_pocs.extend(fetch_github_org_pocs(github_org or slug, cfg["github_token"], timeout=min(cfg["http_timeout"], 6.0)))

    # 5. B2B APIs (Hunter / Apollo / Tomba)
    b2b_pocs, b2b_sources = search_b2b_pocs(dom, comp, track=track, cfg=cfg)
    raw_pocs.extend(b2b_pocs)

    # 6. Open-Web Search APIs (Serper / Google CSE)
    web_api_pocs, web_api_sources = search_open_web_apis(dom, comp, track=track, cfg=cfg)
    raw_pocs.extend(web_api_pocs)
    b2b_sources.extend(web_api_sources)

    # Deduplicate and score POCs
    dedup = {}
    for p in raw_pocs:
        em = (p.get("email") or "").strip().lower()
        name = (p.get("name") or "").strip()
        key = ("email", em) if em else ("name", name.lower(), (p.get("title") or "").lower())
        if key not in dedup:
            dedup[key] = dict(p)
        else:
            cur = dedup[key]
            for fld in ("name", "title", "email", "linkedin_url", "phone", "email_status"):
                if not cur.get(fld) and p.get(fld):
                    cur[fld] = p[fld]
            if p.get("source") and p["source"] not in (cur.get("source") or ""):
                cur["source"] = f"{cur.get('source', '')}; {p['source']}".strip("; ")

    ranked = []
    for p in dedup.values():
        score, tier = score_poc(p.get("title", ""), track=track, has_email=bool(p.get("email")))
        p["poc_score"] = score
        p["poc_tier"] = tier
        ranked.append(p)

    ranked.sort(key=lambda x: (-x["poc_score"], 0 if x.get("email") else 1, x.get("name", "").lower()))

    return {
        "company": comp,
        "domain": dom,
        "track": track,
        "total_pocs": len(ranked),
        "pocs": ranked,
        "ats": ats_info,
        "website_scan": {
            "pages_checked": web_info["pages_checked"],
            "public_emails": web_info["emails"],
            "errors": web_info["errors"],
        },
        "b2b_sources_used": b2b_sources,
    }
