"""Email extraction, enrichment waterfall (Hunter/Apollo/Tomba), MX check, and pattern generator."""

import re
import shutil
import subprocess
import requests

from .config import get_config


def split_first_last(full_name):
    parts = [p for p in re.split(r"\s+", (full_name or "").strip()) if p]
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], parts[-1]


def check_domain_mx(domain, timeout=5.0):
    """Check if a domain has MX records via Google DoH or local dig (free, non-intrusive)."""
    dom = (domain or "").strip().lower()
    if not dom:
        return {"has_mx": False, "mx_records": []}

    try:
        resp = requests.get(
            "https://dns.google/resolve",
            params={"name": dom, "type": "MX"},
            timeout=timeout,
        )
        if resp.ok:
            data = resp.json()
            answers = [a.get("data", "") for a in data.get("Answer", []) if a.get("type") == 15]
            return {"has_mx": len(answers) > 0, "mx_records": answers[:5], "method": "doh"}
    except Exception:
        pass

    dig_bin = shutil.which("dig")
    if dig_bin:
        try:
            out = subprocess.check_output([dig_bin, "+short", "MX", dom], text=True, timeout=timeout)
            lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
            return {"has_mx": len(lines) > 0, "mx_records": lines[:5], "method": "dig"}
        except Exception:
            pass

    return {"has_mx": None, "mx_records": [], "method": "unavailable"}


def generate_email_patterns(full_name, domain):
    """Generate common startup corporate email candidates for a POC name + domain."""
    first, last = split_first_last(full_name)
    f = re.sub(r"[^a-z0-9]", "", first.lower())
    l = re.sub(r"[^a-z0-9]", "", last.lower())
    dom = (domain or "").strip().lower()
    if not f or not dom:
        return []
    candidates = [f"{f}@{dom}"]
    if l:
        candidates.extend([
            f"{f}.{l}@{dom}",
            f"{f}{l}@{dom}",
            f"{f[0]}{l}@{dom}",
            f"{f}_{l}@{dom}",
            f"{f}{l[0]}@{dom}",
        ])
    seen = []
    for c in candidates:
        if c not in seen:
            seen.append(c)
    return seen


def hunter_email_finder(first_name, last_name, domain, api_key, timeout=8.0):
    if not (api_key and domain and first_name):
        return None
    try:
        r = requests.get(
            "https://api.hunter.io/v2/email-finder",
            params={
                "domain": domain,
                "first_name": first_name,
                "last_name": last_name,
                "api_key": api_key,
            },
            timeout=timeout,
        )
        if r.ok:
            data = r.json().get("data") or {}
            email = data.get("email")
            if email:
                return {
                    "email": email.lower(),
                    "confidence": data.get("score"),
                    "source": "hunter_api",
                    "status": "verified_or_scored",
                }
    except Exception:
        pass
    return None


def hunter_verify_email(email, api_key, timeout=8.0):
    if not (api_key and email):
        return None
    try:
        r = requests.get(
            "https://api.hunter.io/v2/email-verifier",
            params={"email": email, "api_key": api_key},
            timeout=timeout,
        )
        if r.ok:
            data = r.json().get("data") or {}
            return {
                "email": email.lower(),
                "status": data.get("status", "unknown"),
                "score": data.get("score"),
                "source": "hunter_verifier",
            }
    except Exception:
        pass
    return None


def apollo_people_match(full_name, domain, company, api_key, timeout=8.0):
    if not (api_key and full_name and (domain or company)):
        return None
    first, last = split_first_last(full_name)
    try:
        r = requests.post(
            "https://api.apollo.io/api/v1/people/match",
            headers={"X-Api-Key": api_key, "Content-Type": "application/json"},
            json={
                "first_name": first,
                "last_name": last,
                "domain": domain,
                "organization_name": company,
                "reveal_personal_emails": False,
            },
            timeout=timeout,
        )
        if r.ok:
            person = r.json().get("person") or {}
            email = person.get("email")
            if email:
                return {
                    "email": email.lower(),
                    "title": person.get("title") or "",
                    "linkedin_url": person.get("linkedin_url") or "",
                    "source": "apollo_api",
                    "status": "verified_or_scored",
                }
    except Exception:
        pass
    return None


def tomba_email_finder(first_name, last_name, domain, key, secret, timeout=8.0):
    if not (key and secret and domain and first_name):
        return None
    try:
        r = requests.get(
            "https://api.tomba.io/v1/email-finder",
            headers={"X-Tomba-Key": key, "X-Tomba-Secret": secret},
            params={"domain": domain, "first_name": first_name, "last_name": last_name},
            timeout=timeout,
        )
        if r.ok:
            data = r.json().get("data") or {}
            email = data.get("email")
            if email:
                return {
                    "email": email.lower(),
                    "confidence": data.get("score"),
                    "source": "tomba_api",
                    "status": "verified_or_scored",
                }
    except Exception:
        pass
    return None


def extract_emails_for_pocs(domain, pocs, company="", generate_patterns=True, verify=False, cfg=None):
    """Run waterfall API enrichment + optional pattern generation for a list of POCs."""
    cfg = cfg or get_config()
    dom = (domain or "").strip().lower()
    mx_info = check_domain_mx(dom, timeout=min(cfg["http_timeout"], 5.0)) if dom else {"has_mx": None, "mx_records": []}

    enriched = []
    for poc in pocs:
        item = dict(poc)
        name = item.get("name", "")
        first, last = split_first_last(name)
        existing_email = (item.get("email") or "").strip().lower()

        if existing_email:
            item.setdefault("email_status", "known")
            if verify and cfg["hunter_api_key"]:
                v = hunter_verify_email(existing_email, cfg["hunter_api_key"], cfg["http_timeout"])
                if v:
                    item["verification"] = v
            enriched.append(item)
            continue

        found = (
            hunter_email_finder(first, last, dom, cfg["hunter_api_key"], cfg["http_timeout"])
            or apollo_people_match(name, dom, company, cfg["apollo_api_key"], cfg["http_timeout"])
            or tomba_email_finder(first, last, dom, cfg["tomba_key"], cfg["tomba_secret"], cfg["http_timeout"])
        )

        if found:
            item["email"] = found["email"]
            item["email_status"] = found["status"]
            item["email_source"] = found["source"]
            if found.get("title") and not item.get("title"):
                item["title"] = found["title"]
            if found.get("linkedin_url") and not item.get("linkedin_url"):
                item["linkedin_url"] = found["linkedin_url"]
        elif generate_patterns and dom and first:
            patterns = generate_email_patterns(name, dom)
            item["email"] = ""
            item["candidate_emails"] = patterns
            item["email_status"] = "pattern_candidate"
            item["email_source"] = "pattern_generator"
            if verify and cfg["hunter_api_key"] and patterns:
                for cand in patterns[:2]:
                    v = hunter_verify_email(cand, cfg["hunter_api_key"], cfg["http_timeout"])
                    if v and v.get("status") in ("valid", "accept_all"):
                        item["email"] = cand
                        item["email_status"] = f"hunter_{v['status']}"
                        item["verification"] = v
                        break
        else:
            item["email"] = ""
            item["email_status"] = "not_found"

        enriched.append(item)

    return {
        "domain": dom,
        "mx": mx_info,
        "pocs": enriched,
    }
