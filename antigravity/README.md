# Antigravity — India Company POC Discovery & Email Extraction API

Two-stage pipeline and HTTP REST API for discovering approachable Points of Contact (POCs) at Indian companies (such as `xPay`, `Weekday`, `CRED`, `Zepto`, etc.) and extracting/verifying their work emails from sanctioned sources.

## Pipeline Architecture
1. **Stage 1 (`POST /api/pocs/discover`) — Discover POCs:**
   - Searches your local `master_internship_db.csv` (`10,315` contacts across `3,330` companies).
   - Crawls public company pages (`/`, `/about`, `/team`, `/careers`, `/contact`) while respecting `robots.txt` for public `mailto:` addresses and JSON-LD `Person` metadata.
   - Queries unauthenticated public ATS boards (**Greenhouse**, **Lever**, **Ashby**) for open intern / PM roles.
   - Optionally queries **GitHub** public org members and **Hunter / Apollo / Tomba** official APIs (when keys are set in `.env`).
   - Scores and ranks POCs (`0–100`) by internship track (`pm_intern`, `tech_intern`, `hr`, `founders`).

2. **Stage 2 (`POST /api/emails/extract`) — Extract & Verify Emails:**
   - Runs enrichment waterfall across **Hunter Email Finder**, **Apollo People Match**, and **Tomba Email Finder**.
   - Checks domain **MX records** (DNS-over-HTTPS / `dig`) and generates candidate work email patterns (`first@domain`, `first.last@domain`, etc.) tagged clearly as `pattern_candidate`.

3. **End-to-End (`POST /api/pipeline/company` & `POST /api/pipeline/batch`):**
   - Chains Stage 1 + Stage 2 and optionally saves newly found contacts into `master_internship_db.csv` (`"save_to_db": true`).

## Quickstart
```bash
cp antigravity/.env.example antigravity/.env
# Add your free Hunter / Apollo / Tomba API keys if you have them

# Start the API server (interactive explorer at http://127.0.0.1:8000/)
python3 -m antigravity.cli serve --port 8000

# Or run from CLI for a single company
python3 -m antigravity.cli run --company "xPay" --domain "xpaycheckout.com" --track pm_intern --no-web --no-ats
```
