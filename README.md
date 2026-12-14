# Antigravity — Company POC Discovery & Email Extraction Pipeline

A modular Python REST API and CLI pipeline that discovers approachable Points of Contact (POCs) across Indian startups and enterprises—targeting **Founder's Office, Product Management, Supply Chain & Operations, Growth, and Campus Recruiting**—and extracts/verifies corporate email addresses through a multi-source waterfall.

## Key Features
- **Two-Stage Discovery → Extraction Architecture:**
  1. **Stage 1 (`POST /api/pocs/discover`):** Finds and scores relevant POCs across local company-wise records, `robots.txt`-compliant public company pages (`/about`, `/team`, `/careers`, `/privacy`, `/terms`), public ATS boards (**Greenhouse**, **Lever**, **Ashby**), GitHub orgs, and B2B/open-web search APIs.
  2. **Stage 2 (`POST /api/emails/extract`):** Runs a waterfall across **Hunter.io**, **Apollo.io**, and **Tomba.io** APIs, checks domain **MX records** (DNS-over-HTTPS / `dig`), and generates ranked corporate email candidates (`pattern_candidate`).
- **Role-Track Scoring:** Ranks POCs (`0–100`) tailored to `all_business`, `founders_office`, `pm_intern`, `supply_chain`, `growth`, `hr`, `founders`, and `tech_intern`.
- **Company-Wise Deduplication & Extension Ingestion (`POST /api/import/contacts`):** Normalizes, deduplicates by email/phone/LinkedIn, and maintains company contact counts in a single master CSV (gitignored for privacy).
- **Zero-Dependency Core Server:** Built with Python's `ThreadingHTTPServer` + `requests` and an interactive explorer UI at `http://127.0.0.1:8000/`.

## Setup & Usage
```bash
git clone <your-repo-url>
cd antigravity
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp antigravity/.env.example antigravity/.env
# Add optional free-tier keys (HUNTER_API_KEY, APOLLO_API_KEY, TOMBA_KEY/SECRET, SERPER_API_KEY)

# Run tests
python3 -m unittest discover -s antigravity/tests -v

# Start REST API + Web Explorer
python3 -m antigravity.cli serve --port 8000

# Run CLI pipeline for a company
python3 -m antigravity.cli run --company "xPay" --domain "xpaycheckout.com" --track all_business
```
