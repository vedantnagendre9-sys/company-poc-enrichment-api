"""CLI entrypoint for running the Antigravity API server or batch POC/email extraction."""

import argparse
import json

from .jobspy_source import discover_hiring_companies
from .server import run_company_pipeline, serve


def main():
    parser = argparse.ArgumentParser(description="Antigravity India POC & Email Extraction API")
    sub = parser.add_subparsers(dest="cmd", required=True)

    s_srv = sub.add_parser("serve", help="Start HTTP REST API server")
    s_srv.add_argument("--host", default="127.0.0.1")
    s_srv.add_argument("--port", type=int, default=8000)

    s_run = sub.add_parser("run", help="Run Stage 1 + Stage 2 pipeline for a company")
    s_run.add_argument("--company", required=True)
    s_run.add_argument("--domain", default="")
    s_run.add_argument(
        "--track",
        default="all_business",
        choices=["all_business", "founders_office", "pm_intern", "supply_chain", "growth", "tech_intern", "hr", "founders"],
    )
    s_run.add_argument("--no-web", action="store_true")
    s_run.add_argument("--no-ats", action="store_true")
    s_run.add_argument("--save", action="store_true", help="Save discovered POCs back to master_internship_db.csv")

    s_jobs = sub.add_parser("jobs", help="Discover hiring companies in India via JobSpy")
    s_jobs.add_argument("--term", default="", help="Search term (defaults to track presets)")
    s_jobs.add_argument(
        "--track",
        default="all_business",
        choices=["all_business", "founders_office", "pm_intern", "supply_chain", "growth", "hr"],
    )
    s_jobs.add_argument("--location", default="India")
    s_jobs.add_argument("--results", type=int, default=15)
    s_jobs.add_argument("--sites", nargs="+", default=["indeed", "naukri"])
    s_jobs.add_argument("--enrich", action="store_true", help="Run POC & email pipeline on top 5 companies")
    s_jobs.add_argument("--save", action="store_true", help="Save enriched POCs to master_internship_db.csv")

    args = parser.parse_args()
    if args.cmd == "serve":
        serve(host=args.host, port=args.port)
    elif args.cmd == "run":
        res = run_company_pipeline({
            "company": args.company,
            "domain": args.domain,
            "track": args.track,
            "include_web": not args.no_web,
            "include_ats": not args.no_ats,
            "save_to_db": args.save,
        })
        print(json.dumps(res, indent=2, ensure_ascii=False))
    elif args.cmd == "jobs":
        res = discover_hiring_companies(
            search_term=args.term,
            track=args.track,
            location=args.location,
            sites=args.sites,
            results_wanted=args.results,
        )
        if args.enrich and res.get("companies"):
            res["enriched_companies"] = [
                run_company_pipeline({
                    "company": c["company"],
                    "domain": c["domain"],
                    "track": args.track,
                    "save_to_db": args.save,
                })
                for c in res["companies"][:5]
            ]
        print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
