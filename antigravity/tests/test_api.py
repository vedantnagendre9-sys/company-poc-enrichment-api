"""Unit and HTTP integration tests for the Antigravity POC & Email API."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from antigravity.config import get_config, score_poc
from antigravity.db_store import search_company_contacts, upsert_contacts
from antigravity.discovery import _PageExtractor, check_public_ats
from antigravity.email_finder import extract_emails_for_pocs, generate_email_patterns
from antigravity.server import AntigravityHandler


class TestAntigravityPipeline(unittest.TestCase):
    def test_poc_scoring_ranks_business_tracks(self):
        pm_score, pm_tier = score_poc("Head of Product", track="pm_intern", has_email=True)
        fo_score, fo_tier = score_poc("Founder's Office", track="founders_office", has_email=True)
        sc_score, sc_tier = score_poc("Head of Supply Chain & Operations", track="supply_chain", has_email=True)
        gr_score, gr_tier = score_poc("Head of Growth", track="growth", has_email=True)
        gen_score, gen_tier = score_poc("Office Assistant", track="all_business", has_email=False)
        self.assertEqual(pm_tier, "primary_poc")
        self.assertEqual(fo_tier, "primary_poc")
        self.assertEqual(sc_tier, "primary_poc")
        self.assertEqual(gr_tier, "primary_poc")
        self.assertGreater(min(pm_score, fo_score, sc_score, gr_score), gen_score)
        self.assertEqual(gen_tier, "general")

    def test_generate_email_patterns(self):
        patterns = generate_email_patterns("Aniket Gupta", "xpaycheckout.com")
        self.assertEqual(patterns[0], "aniket@xpaycheckout.com")
        self.assertIn("aniket.gupta@xpaycheckout.com", patterns)
        self.assertIn("agupta@xpaycheckout.com", patterns)

    def test_html_extractor_reads_mailto_and_jsonld(self):
        html = """
        <html><head>
        <script type="application/ld+json">
        {"@type": "Person", "name": "Amitabh Nagpal", "jobTitle": "Co-Founder"}
        </script>
        </head><body>
        <a href="mailto:careers@weekday.works?subject=Intern">Careers</a>
        </body></html>
        """
        p = _PageExtractor()
        p.feed(html)
        self.assertEqual(p.mailto_emails, ["careers@weekday.works"])
        self.assertEqual(len(p.json_ld_blocks), 1)

    def test_real_master_db_contains_xpay(self):
        cfg = get_config()
        matches = search_company_contacts(cfg["master_db_path"], query="xpay")
        emails = {m["Email"] for m in matches}
        self.assertIn("aniket@xpaycheckout.com", emails)
        self.assertIn("rakshit@xpaycheckout.com", emails)

    @patch("antigravity.discovery.requests.get")
    def test_check_public_ats_ashby_mock(self, mock_get):
        def fake_get(url, timeout=6.0):
            resp = MagicMock()
            if "ashbyhq.com" in url:
                resp.ok = True
                resp.json.return_value = {
                    "jobs": [
                        {"title": "Product Manager Intern", "location": "Bengaluru", "jobUrl": "https://jobs.ashbyhq.com/cred/1"},
                        {"title": "Staff Accountant", "location": "Bengaluru", "jobUrl": "https://jobs.ashbyhq.com/cred/2"},
                    ]
                }
            else:
                resp.ok = False
            return resp

        mock_get.side_effect = fake_get
        ats = check_public_ats("cred")
        self.assertEqual(ats["ats"], "ashby")
        self.assertEqual(ats["total_jobs"], 2)
        self.assertEqual(len(ats["matching_roles"]), 1)
        self.assertEqual(ats["matching_roles"][0]["title"], "Product Manager Intern")

    @patch("antigravity.email_finder.check_domain_mx")
    @patch("antigravity.email_finder.hunter_email_finder")
    def test_stage2_email_extraction_waterfall(self, mock_hunter, mock_mx):
        mock_mx.return_value = {"has_mx": True, "mx_records": ["1 aspmx.l.google.com."], "method": "doh"}
        mock_hunter.return_value = {
            "email": "amit@weekday.works",
            "confidence": 94,
            "source": "hunter_api",
            "status": "verified_or_scored",
        }
        res = extract_emails_for_pocs(
            domain="weekday.works",
            pocs=[
                {"name": "Amit Agarwal", "title": "Co-Founder"},
                {"name": "Rohan Verma", "title": "Product Manager"},
            ],
            company="Weekday",
            generate_patterns=True,
            cfg={
                "master_db_path": Path("missing.csv"),
                "apollo_api_key": "",
                "hunter_api_key": "dummy",
                "tomba_key": "",
                "tomba_secret": "",
                "github_token": "",
                "http_timeout": 2.0,
            },
        )
        self.assertEqual(res["pocs"][0]["email"], "amit@weekday.works")
        self.assertEqual(res["pocs"][0]["email_source"], "hunter_api")

    def test_upsert_into_temp_master_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_file = Path(tmp) / "master.csv"
            r1 = upsert_contacts(db_file, [
                {"Company Name": "Weekday", "Contact Name": "Amit", "Email": "amit@weekday.works", "Designation": "Co-Founder"}
            ])
            self.assertEqual(r1["new_total_count"], 1)
            r2 = upsert_contacts(db_file, [
                {"Company Name": "Weekday", "Contact Name": "Amit Agarwal", "Email": "amit@weekday.works", "Designation": "Co-Founder & CEO"},
                {"Company Name": "Weekday", "Contact Name": "Shubham", "Email": "shubham@weekday.works", "Designation": "Product Manager"},
            ])
            self.assertEqual(r2["new_total_count"], 2)
            matches = search_company_contacts(db_file, query="weekday")
            self.assertEqual(len(matches), 2)
            self.assertEqual(matches[0]["Company Contact Count"], "2")

    def _invoke_handler(self, method, path, body=None):
        raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
        handler = AntigravityHandler.__new__(AntigravityHandler)
        handler.path = path
        handler.request_version = "HTTP/1.1"
        handler.client_address = ("127.0.0.1", 12345)
        handler.headers = {"Content-Length": str(len(raw_body))}
        handler.rfile = io.BytesIO(raw_body)
        handler.wfile = io.BytesIO()
        status_box = []
        handler.send_response = lambda code, msg=None: status_box.append(code)
        handler.send_header = lambda k, v: None
        handler.end_headers = lambda: None
        if method == "GET":
            handler.do_GET()
        else:
            handler.do_POST()
        return status_box[0], json.loads(handler.wfile.getvalue().decode("utf-8"))

    def test_http_server_endpoints(self):
        code, health = self._invoke_handler("GET", "/health")
        self.assertEqual(code, 200)
        self.assertEqual(health["status"], "ok")
        self.assertGreater(health["db"]["total_contacts"], 10000)

        code, db_res = self._invoke_handler("GET", "/api/db/company?q=xpay")
        self.assertEqual(code, 200)
        self.assertGreaterEqual(db_res["count"], 2)

        code, data = self._invoke_handler(
            "POST",
            "/api/pipeline/batch",
            {
                "companies": [
                    {"company": "xPay", "domain": "xpaycheckout.com"},
                    {
                        "company": "Weekday",
                        "domain": "weekday.works",
                        "seed_pocs": [{"name": "Amit Agarwal", "title": "Co-Founder"}],
                    },
                ],
                "track": "pm_intern",
                "include_web": False,
                "include_ats": False,
                "generate_patterns": True,
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual(data["processed"], 2)
        self.assertGreaterEqual(data["results"][0]["pocs_with_email"], 2)
        self.assertEqual(data["results"][1]["pocs"][0]["candidate_emails"][0], "amit@weekday.works")

    def test_import_extension_contacts_endpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_file = Path(tmp) / "ext_master.csv"
            with patch("antigravity.server.get_config") as mock_cfg:
                mock_cfg.return_value = {
                    "master_db_path": db_file,
                    "apollo_api_key": "",
                    "hunter_api_key": "",
                    "tomba_key": "",
                    "tomba_secret": "",
                    "github_token": "",
                    "http_timeout": 2.0,
                }
                code, res = self._invoke_handler(
                    "POST",
                    "/api/import/contacts",
                    {
                        "source": "Lusha Extension",
                        "contacts": [
                            {
                                "First Name": "Priya",
                                "Last Name": "Sharma",
                                "Company": "Hindustan Unilever",
                                "Title": "Campus Lead",
                                "Email": "priya.sharma@unilever.com",
                                "Mobile": "+91 98200 12345",
                            }
                        ],
                    },
                )
            self.assertEqual(code, 200)
            self.assertEqual(res["imported"], 1)
            self.assertEqual(res["db_upsert"]["new_total_count"], 1)
            saved = search_company_contacts(db_file, query="Hindustan Unilever")
            self.assertEqual(saved[0]["Phone Number"], "+91 98200 12345")

    @patch("antigravity.jobspy_source._scrape_jobs")
    def test_jobspy_discover_endpoint(self, mock_scrape):
        fake_df = MagicMock()
        fake_df.__len__.return_value = 2
        fake_df.to_dict.return_value = [
            {
                "company": "xPay",
                "company_url": "https://xpaycheckout.com",
                "title": "Founder's Office Intern",
                "location": "Bengaluru",
                "site": "naukri",
                "job_url": "https://www.naukri.com/job-1",
                "date_posted": "2026-12-14",
                "emails": "careers@xpaycheckout.com",
            },
            {
                "company": "Weekday",
                "company_url": "https://weekday.works",
                "title": "Growth Intern",
                "location": "Bengaluru",
                "site": "indeed",
                "job_url": "https://in.indeed.com/job-2",
                "date_posted": "2026-12-14",
                "emails": float("nan"),
            },
        ]
        mock_scrape.return_value = fake_df
        code, res = self._invoke_handler(
            "POST",
            "/api/jobs/discover",
            {"search_term": "Founder's Office", "location": "India", "results_wanted": 10},
        )
        self.assertEqual(code, 200)
        self.assertTrue(res["available"])
        self.assertEqual(res["unique_companies"], 2)
        xpay_entry = [c for c in res["companies"] if c["company"] == "xPay"][0]
        self.assertEqual(xpay_entry["posting_emails"], ["careers@xpaycheckout.com"])
        self.assertGreaterEqual(xpay_entry["master_db_contacts_count"], 2)


if __name__ == "__main__":
    unittest.main()
