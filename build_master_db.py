"""Build a company-wise Internship & HR Master DB across all 6 target DBs + matched TestAIng companies."""

import csv
import json
import os
import re
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}

TARGET_PRODUCT_COMPANIES = {
    "zomato", "blinkit", "swiggy", "cred", "razorpay", "phonepe", "phone pay",
    "groww", "meesho", "urban company", "zepto", "flipkart", "bharatpe",
    "mobikwik", "cashfree", "cashfree payments", "revolut", "nobroker",
    "spinny", "bookmyshow", "apna", "darwinbox", "perfios", "tata 1mg",
    "shiprocket", "incred", "open", "open finance", "liquiloans", "mindtickle",
    "innovaccer", "cardekho", "curefit", "rapido", "boat lifestyle", "droom",
    "purplle", "purplle.com", "moglix", "leadsquared", "easemytrip",
    "paytm", "paytm money", "paytm insurance", "supermoney", "supermoney upi",
    "jio financial services", "jio blackrock", "khatabook", "jar",
    "indmoney", "pocket fm", "webengage", "spotdraft", "hevo data", "writesonic",
    "pixis", "browserstack", "postman", "freshworks", "atlassian", "zoho",
}

TARGET_COMPANY_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(c) for c in sorted(TARGET_PRODUCT_COMPANIES, key=len, reverse=True)) + r")\b",
    re.I,
)

HR_KEYWORDS = ("hr", "human resource", "talent", "recruit", "campus", "university", "people", "hiring")
PRODUCT_KEYWORDS = ("product", "apm", "cpo", "tech", "cto", "engineering", "ai ")
EXEC_KEYWORDS = ("founder", "ceo", "md", "chief executive", "managing director", "director", "vp")

MASTER_COLUMNS = [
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


def clean_str(val):
    if val is None:
        return ""
    return re.sub(r"\s+", " ", str(val)).strip()


def normalize_email(email):
    return email.strip().lower()


def normalize_phone(phone):
    s = clean_str(phone)
    digits = re.sub(r"\D", "", s)
    return s if len(digits) >= 7 else ""


def split_emails(cell_val):
    if not cell_val:
        return []
    seen = []
    for e in EMAIL_RE.findall(str(cell_val)):
        ne = normalize_email(e)
        if ne not in seen:
            seen.append(ne)
    return seen


def split_names(cell_val):
    if not cell_val:
        return []
    return [clean_str(p) for p in re.split(r"[\n,;]+", str(cell_val)) if clean_str(p)]


def join_first_last(first, last):
    f = clean_str(first)
    l = clean_str(last)
    if f and l:
        return f if l.lower() in f.lower() else f"{f} {l}"
    return f or l


def row_to_dict(headers, row):
    d = {}
    for idx, h in enumerate(headers):
        key = clean_str(h)
        if key:
            d[key] = row[idx] if idx < len(row) else ""
    return d


def parse_read_all(path):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    parts = re.split(r"^--- (.+?) ---\s*$", text, flags=re.M)
    tabs = {}
    for i in range(1, len(parts), 2):
        tab = parts[i].strip()
        body = parts[i + 1].strip()
        rows = json.loads(body) if body else []
        if rows is not None:
            tabs[tab] = rows
    return tabs


def col_to_idx(ref):
    m = re.match(r"([A-Z]+)", ref)
    n = 0
    for ch in (m.group(1) if m else "A"):
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def read_xlsx(path):
    out = {}
    with zipfile.ZipFile(path) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", NS):
                shared.append("".join(t.text or "" for t in si.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")))
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        rid_to_target = {rel.attrib["Id"]: rel.attrib["Target"] for rel in rels}
        for sh in wb.findall(".//m:sheet", NS):
            name = sh.attrib["name"]
            rid = sh.attrib["{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"]
            target = rid_to_target[rid].lstrip("/")
            if not target.startswith("xl/"):
                target = "xl/" + target
            sroot = ET.fromstring(z.read(target))
            rows = []
            for row_el in sroot.findall(".//m:sheetData/m:row", NS):
                rd = {}
                mc = -1
                for c in row_el.findall("m:c", NS):
                    idx = col_to_idx(c.attrib.get("r", "A1"))
                    t = c.attrib.get("t", "")
                    val = ""
                    if t == "inlineStr":
                        is_el = c.find("m:is", NS)
                        if is_el is not None:
                            val = "".join(x.text or "" for x in is_el.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t"))
                    else:
                        v_el = c.find("m:v", NS)
                        if v_el is not None and v_el.text is not None:
                            val = shared[int(v_el.text)] if t == "s" else v_el.text
                    rd[idx] = val
                    mc = max(mc, idx)
                rows.append([rd.get(i, "") for i in range(mc + 1)])
            out[name] = rows
    return out


def canonical_company_key(name):
    s = clean_str(name).lower()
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
        "swiggy": "swiggy",
        "zomato": "zomato",
        "cred": "cred",
    }
    if s in aliases:
        return aliases[s]
    s_clean = re.sub(r"\b(pvt\.?|private|ltd\.?|limited|inc\.?|llp)\b", "", s)
    s_clean = re.sub(r"\s+", " ", s_clean).strip(" ,.-")
    return aliases.get(s_clean, s_clean or s)


def make_rec(
    email="", cname="", desig="", company="", website="", vertical="", size="",
    phone="", city="", country="", linkedin="", unsub="", wb="", tab=""
):
    return {
        "Email": email,
        "Contact Name": cname,
        "Designation": desig,
        "Company Name": company,
        "Website": website,
        "Vertical": vertical,
        "Company Size": size,
        "Phone Number": phone,
        "City": city,
        "Country": country,
        "LinkedIn URL": linkedin,
        "Unsubscribed": unsub,
        "Source Workbook": wb,
        "Source Tab": tab,
    }


def extract_six_internship_dbs(unsub_emails):
    records = []
    wb_stats = []

    # 2. Series A - Mumbai (no header)
    t2 = parse_read_all("raw_exports/2_SeriesA_Mumbai.json")
    c2 = 0
    for tab, rows in t2.items():
        for r in rows:
            if not any(clean_str(x) for x in r):
                continue
            cname = clean_str(r[0]) if len(r) > 0 else ""
            emails = split_emails(r[1] if len(r) > 1 else "")
            company = clean_str(r[2]) if len(r) > 2 else ""
            desig = clean_str(r[3]) if len(r) > 3 else ""
            linkedin = clean_str(r[4]) if len(r) > 4 else ""
            if emails:
                for em in emails:
                    records.append(make_rec(
                        email=em, cname=cname, desig=desig, company=company,
                        city="Mumbai", country="India", linkedin=linkedin,
                        unsub="Yes" if em in unsub_emails else "",
                        wb="Series A - Mumbai", tab=tab,
                    ))
                    c2 += 1
            elif linkedin or cname:
                records.append(make_rec(
                    cname=cname, desig=desig, company=company,
                    city="Mumbai", country="India", linkedin=linkedin,
                    wb="Series A - Mumbai", tab=tab,
                ))
                c2 += 1
    wb_stats.append(("Series A - Mumbai", c2))

    # 3. Intern Unicorn
    t3 = parse_read_all("raw_exports/3_Intern_Unicorn.json")
    c3 = 0
    for tab, rows in t3.items():
        if not rows:
            continue
        headers = rows[0]
        for r in rows[1:]:
            d = row_to_dict(headers, r)
            cname = clean_str(d.get("Name", ""))
            company = clean_str(d.get("Company", ""))
            for em in split_emails(d.get("Email", "")):
                records.append(make_rec(
                    email=em, cname=cname, company=company,
                    unsub="Yes" if em in unsub_emails else "",
                    wb="Intern Unicorn", tab=tab,
                ))
                c3 += 1
    wb_stats.append(("Intern Unicorn", c3))

    # 4. HR-TA Contacts (4_HR_List.xlsx)
    c4 = 0
    for sh, rows in read_xlsx("raw_exports/4_HR_List.xlsx").items():
        headers = rows[0]
        for r in rows[1:]:
            d = row_to_dict(headers, r)
            company = clean_str(d.get("Company", ""))
            cname = clean_str(d.get("Contact Name", ""))
            if not (company or cname):
                continue
            records.append(make_rec(
                cname=cname,
                desig=clean_str(d.get("Title", "")),
                company=company,
                vertical=clean_str(d.get("Sector", "")),
                city=clean_str(d.get("City", "")),
                country="India",
                linkedin=clean_str(d.get("LinkedIn URL", "")),
                wb="HR-TA Contacts (File 4)",
                tab=sh,
            ))
            c4 += 1
    wb_stats.append(("HR-TA Contacts (File 4)", c4))

    # 5. HR Lists 3.xlsx (yc_top2000_creator_outreach)
    c5 = 0
    for sh, rows in read_xlsx("raw_exports/5_HR_Lists_3.xlsx").items():
        headers = rows[0]
        for r in rows[1:]:
            d = row_to_dict(headers, r)
            company = clean_str(d.get("Organization Name", ""))
            cname = clean_str(d.get("Full Name", ""))
            website = clean_str(d.get("Organization Domain", ""))
            emails = split_emails(d.get("Email", ""))
            if emails:
                for em in emails:
                    records.append(make_rec(
                        email=em, cname=cname, company=company, website=website,
                        unsub="Yes" if em in unsub_emails else "",
                        wb="HR Lists 3 (YC Top 2000)", tab=sh,
                    ))
                    c5 += 1
            elif company and cname:
                records.append(make_rec(
                    cname=cname, company=company, website=website,
                    wb="HR Lists 3 (YC Top 2000)", tab=sh,
                ))
                c5 += 1
    wb_stats.append(("HR Lists 3 (YC Top 2000)", c5))

    # 6. HR Lists 1.xlsx
    c6 = 0
    for sh, rows in read_xlsx("raw_exports/6_HR_Lists_1.xlsx").items():
        headers = rows[0]
        for r in rows[1:]:
            d = row_to_dict(headers, r)
            cname = clean_str(d.get("Name", ""))
            desig = clean_str(d.get("Title", ""))
            company = clean_str(d.get("Company", ""))
            emails = split_emails(d.get("Email", ""))
            if emails:
                for em in emails:
                    records.append(make_rec(
                        email=em, cname=cname, desig=desig, company=company,
                        unsub="Yes" if em in unsub_emails else "",
                        wb="HR Lists 1", tab=sh,
                    ))
                    c6 += 1
            elif company and cname:
                records.append(make_rec(
                    cname=cname, desig=desig, company=company,
                    wb="HR Lists 1", tab=sh,
                ))
                c6 += 1
    wb_stats.append(("HR Lists 1", c6))

    # 7. Apping Good Companies
    t7 = parse_read_all("raw_exports/7_Apping_Good_Companies.json")
    for fn, tname in [
        ("raw_exports/7_tab_Cashfree_Payments.json", "Cashfree Payments"),
        ("raw_exports/7_tab_Miscellaneuous.json", "Miscellaneuous"),
    ]:
        if os.path.exists(fn):
            with open(fn, encoding="utf-8") as f:
                data = json.load(f)
            if data:
                t7[tname] = data

    c7 = 0
    for tab, rows in t7.items():
        if tab == "Companies" or not rows:
            continue
        headers = rows[0]
        for r in rows[1:]:
            if not any(clean_str(x) for x in r):
                continue
            d = row_to_dict(headers, r)
            if tab == "Mobile Numbers":
                cname = clean_str(d.get("Name", ""))
                phone = normalize_phone(d.get("Number", ""))
                company = clean_str(d.get("Company", ""))
                desig = clean_str(r[3]) if len(r) > 3 else ""
                if phone or cname:
                    records.append(make_rec(
                        cname=cname, desig=desig, company=company, phone=phone,
                        wb="Apping Good Companies", tab=tab,
                    ))
                    c7 += 1
                continue
            if tab == "University Projects":
                cname = clean_str(d.get("Prof Name", ""))
                company = clean_str(d.get("University", ""))
                desig = clean_str(d.get("Project", ""))
                for em in split_emails(d.get("Email", "")):
                    records.append(make_rec(
                        email=em, cname=cname, desig=desig, company=company,
                        vertical="Education",
                        unsub="Yes" if em in unsub_emails else "",
                        wb="Apping Good Companies", tab=tab,
                    ))
                    c7 += 1
                continue
            first = d.get("First Name") or d.get("Name") or ""
            last = d.get("Last Name") or ""
            cname = join_first_last(first, last)
            company = clean_str(d.get("Company Name") or d.get("Company Name for Emails") or tab)
            desig = clean_str(d.get("Title", ""))
            linkedin = clean_str(d.get("Person Linkedin Url", ""))
            for em in split_emails(d.get("Email", "")):
                records.append(make_rec(
                    email=em, cname=cname, desig=desig, company=company, linkedin=linkedin,
                    unsub="Yes" if em in unsub_emails else "",
                    wb="Apping Good Companies", tab=tab,
                ))
                c7 += 1
    wb_stats.append(("Apping Good Companies", c7))

    return records, wb_stats


def extract_matched_testaing(allowed_company_keys, unsub_emails):
    """Extract ONLY TestAIng contacts whose company matches the 6 DBs or target product companies."""
    t1 = parse_read_all("raw_exports/1_TestAIng.json")
    matched = []
    for tab in [
        "DPDP Top Priority (Tier 0-1)",
        "Best Contacts DB",
        "Dashboard Format",
        "Client Action Responses",
        "Prospect Research",
    ]:
        rows = t1.get(tab, [])
        if not rows:
            continue
        headers = rows[0]
        for r in rows[1:]:
            if not any(clean_str(x) for x in r):
                continue
            d = row_to_dict(headers, r)
            company = clean_str(d.get("Company Name", ""))
            ckey = canonical_company_key(company)
            if ckey not in allowed_company_keys and not TARGET_COMPANY_RE.search(company):
                continue
            emails = split_emails(d.get("Email") or d.get("Email id") or "")
            if not emails:
                continue
            names = split_names(d.get("Contact Name") or d.get("Authority Name") or d.get("First Name") or "")
            phone = normalize_phone(d.get("Contact Number", ""))
            website = clean_str(d.get("Website", ""))
            vertical = clean_str(d.get("Vertical", ""))
            size = clean_str(d.get("Company Size", ""))
            desig = clean_str(d.get("Designation") or d.get("Authority Designation") or "")
            city = clean_str(d.get("City") or d.get("Authority City") or "")
            country = clean_str(d.get("Country") or d.get("Authority Country") or "")
            linkedin = clean_str(d.get("LinkedIn URL") or d.get("Linkedin URL") or "")
            for idx, em in enumerate(emails):
                cname = names[idx] if len(names) == len(emails) else (names[0] if names else "")
                matched.append(make_rec(
                    email=em, cname=cname, desig=desig, company=company,
                    website=website, vertical=vertical, size=size, phone=phone,
                    city=city, country=country, linkedin=linkedin,
                    unsub="Yes" if em in unsub_emails else "",
                    wb="TestAIng (Matched)", tab=tab,
                ))
    return matched


def pick_better(existing, incoming):
    if not existing:
        return incoming
    if not incoming:
        return existing
    if len(incoming) > len(existing) and existing.lower() in incoming.lower():
        return incoming
    return existing


def deduplicate(records):
    by_key = {}
    for rec in records:
        em = rec["Email"]
        ph = re.sub(r"\D", "", rec["Phone Number"])
        li = rec["LinkedIn URL"].lower().strip("/")
        if em:
            key = ("email", em)
        elif ph:
            key = ("phone", ph, rec["Contact Name"].lower())
        elif li:
            key = ("li", li)
        else:
            key = ("name", canonical_company_key(rec["Company Name"]), rec["Contact Name"].lower())

        wb = rec["Source Workbook"]
        tb = f"{wb}::{rec['Source Tab']}"
        if key not in by_key:
            m = {k: rec.get(k, "") for k in MASTER_COLUMNS if k not in ("Source Workbooks", "Source Tabs")}
            m["_wbs"] = [wb]
            m["_tabs"] = [tb]
            by_key[key] = m
        else:
            m = by_key[key]
            for f in (
                "Company Name", "Contact Name", "Designation", "Email",
                "Phone Number", "LinkedIn URL", "Website", "Vertical",
                "Company Size", "City", "Country", "Unsubscribed",
            ):
                m[f] = pick_better(m[f], rec.get(f, ""))
            if wb not in m["_wbs"]:
                m["_wbs"].append(wb)
            if tb not in m["_tabs"]:
                m["_tabs"].append(tb)

    out = []
    for m in by_key.values():
        m["Source Workbooks"] = "; ".join(m.pop("_wbs"))
        m["Source Tabs"] = "; ".join(m.pop("_tabs"))
        out.append(m)
    out.sort(key=lambda r: (canonical_company_key(r["Company Name"]), r["Contact Name"].lower(), r["Email"]))
    return out


def build_company_summary(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[canonical_company_key(r["Company Name"])].append(r)

    summary = []
    for ckey, crows in groups.items():
        # Choose cleanest/most common display name
        names = Counter(r["Company Name"] or "(Unknown Company)" for r in crows)
        cname = names.most_common(1)[0][0]
        emails = [r["Email"] for r in crows if r["Email"]]
        phones = [r["Phone Number"] for r in crows if r["Phone Number"]]
        linkedins = [r["LinkedIn URL"] for r in crows if r["LinkedIn URL"]]
        hr_cnt = sum(1 for r in crows if any(k in r["Designation"].lower() for k in HR_KEYWORDS))
        prod_cnt = sum(1 for r in crows if any(k in r["Designation"].lower() for k in PRODUCT_KEYWORDS))
        exec_cnt = sum(1 for r in crows if any(k in r["Designation"].lower() for k in EXEC_KEYWORDS))
        websites = [r["Website"] for r in crows if r["Website"]]
        verticals = [r["Vertical"] for r in crows if r["Vertical"]]
        cities = [r["City"] for r in crows if r["City"]]
        wbs = []
        for r in crows:
            for wb in r["Source Workbooks"].split("; "):
                if wb and wb not in wbs:
                    wbs.append(wb)
        summary.append({
            "Company Name": cname,
            "Total Unique Contacts": len(crows),
            "Contacts With Email": len(emails),
            "Contacts With Phone": len(phones),
            "Contacts With LinkedIn": len(linkedins),
            "HR / Recruiting Contacts": hr_cnt,
            "Product / Tech Contacts": prod_cnt,
            "Founder / Exec Contacts": exec_cnt,
            "Website": websites[0] if websites else "",
            "Vertical / Sector": verticals[0] if verticals else "",
            "City": cities[0] if cities else "",
            "All Emails": "; ".join(emails),
            "Source Workbooks": "; ".join(wbs),
        })
    summary.sort(key=lambda x: (-x["Contacts With Email"], -x["Total Unique Contacts"], x["Company Name"].lower()))
    return summary


def write_csv(path, fieldnames, rows):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)


def main():
    t1 = parse_read_all("raw_exports/1_TestAIng.json")
    unsub_emails = {e for r in t1.get("Unsubscribe", [])[1:] for e in split_emails(" ".join(str(x) for x in r))}

    six_records, wb_stats = extract_six_internship_dbs(unsub_emails)
    six_dedup = deduplicate(six_records)
    allowed_keys = {canonical_company_key(r["Company Name"]) for r in six_dedup if r["Company Name"]}

    matched_testaing = extract_matched_testaing(allowed_keys, unsub_emails)
    combined_dedup = deduplicate(six_records + matched_testaing)

    company_summary_6 = build_company_summary(six_dedup)
    company_summary_combined = build_company_summary(combined_dedup)
    comp_counts = {canonical_company_key(c["Company Name"]): c["Total Unique Contacts"] for c in company_summary_combined}
    for row in combined_dedup:
        row["Company Contact Count"] = comp_counts.get(canonical_company_key(row["Company Name"]), 1)

    combined_dedup.sort(
        key=lambda r: (
            -r["Company Contact Count"],
            canonical_company_key(r["Company Name"]),
            r["Contact Name"].lower(),
            r["Email"],
        )
    )

    write_csv("master_internship_db.csv", MASTER_COLUMNS, combined_dedup)

    print("=== 6 INTERNSHIP / HR DBs ===")
    for wb, cnt in wb_stats:
        print(f"  {wb}: {cnt} raw contact records")
    print(f"6 DBs deduplicated: {len(six_dedup)} contacts | emails={sum(1 for r in six_dedup if r['Email'])} | companies={len(company_summary_6)}")
    print(f"Matched TestAIng records added (for matching/target companies only): {len(matched_testaing)}")
    print(f"Single Master Sheet (master_internship_db.csv): {len(combined_dedup)} unique contacts | emails={sum(1 for r in combined_dedup if r['Email'])} | phones={sum(1 for r in combined_dedup if r['Phone Number'])} | companies={len(company_summary_combined)}")
    print("\nTop 25 Companies (Emails / Total Contacts / Sources):")
    for c in company_summary_combined[:25]:
        print(f"  {c['Company Name']}: {c['Contacts With Email']} emails ({c['Total Unique Contacts']} total) | {c['Source Workbooks']}")


if __name__ == "__main__":
    main()
