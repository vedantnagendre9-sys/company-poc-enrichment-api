"""Configuration, environment loading, and POC scoring rules across internship tracks."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ROOT_DIR = BASE_DIR.parent
DEFAULT_MASTER_DB = ROOT_DIR / "master_internship_db.csv"


def load_dotenv(env_path=None):
    """Load simple KEY=VALUE lines from .env into os.environ if unset."""
    path = Path(env_path) if env_path else BASE_DIR / ".env"
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_dotenv()


def get_config():
    return {
        "master_db_path": Path(os.environ.get("MASTER_DB_PATH", str(DEFAULT_MASTER_DB))),
        "apollo_api_key": os.environ.get("APOLLO_API_KEY", "").strip(),
        "hunter_api_key": os.environ.get("HUNTER_API_KEY", "").strip(),
        "tomba_key": os.environ.get("TOMBA_KEY", "").strip(),
        "tomba_secret": os.environ.get("TOMBA_SECRET", "").strip(),
        "github_token": os.environ.get("GITHUB_TOKEN", "").strip(),
        "serper_api_key": os.environ.get("SERPER_API_KEY", "").strip(),
        "google_cse_key": os.environ.get("GOOGLE_CSE_KEY", "").strip(),
        "google_cse_cx": os.environ.get("GOOGLE_CSE_CX", "").strip(),
        "http_timeout": float(os.environ.get("HTTP_TIMEOUT", "8")),
    }


TRACK_KEYWORDS = {
    "all_business": {
        "high": (
            "founder's office", "founders office", "chief of staff", "ceo office", "ceo's office",
            "product manager", "head of product", "vp product", "vp of product", "cpo", "apm",
            "supply chain", "head of supply", "operations", "head of operations", "logistics", "procurement",
            "growth", "head of growth", "vp growth", "category manager", "strategy", "business development",
            "university recruiter", "campus recruiter", "talent acquisition",
        ),
        "medium": (
            "founder", "co-founder", "ceo", "coo", "chief operating", "managing director",
            "hr", "recruiter", "people operations", "marketing", "partnerships", "program manager",
        ),
    },
    "founders_office": {
        "high": ("founder's office", "founders office", "chief of staff", "ceo office", "ceo's office", "strategy", "founder", "co-founder", "ceo"),
        "medium": ("coo", "managing director", "vp", "head of", "talent acquisition", "hr"),
    },
    "pm_intern": {
        "high": ("product manager", "head of product", "vp product", "vp of product", "cpo", "chief product", "apm", "product lead", "director of product"),
        "medium": ("university recruiter", "campus recruiter", "early careers", "talent acquisition", "founder", "co-founder", "ceo", "founder's office", "hr", "recruiter"),
    },
    "supply_chain": {
        "high": ("supply chain", "head of supply", "logistics", "procurement", "operations", "head of operations", "coo", "chief operating", "inventory", "warehouse"),
        "medium": ("program manager", "category", "strategy", "founder", "talent acquisition", "hr"),
    },
    "growth": {
        "high": ("growth", "head of growth", "vp growth", "gtm", "business development", "partnerships", "revenue", "category manager", "marketing"),
        "medium": ("founder's office", "founder", "co-founder", "ceo", "product manager", "talent acquisition"),
    },
    "tech_intern": {
        "high": ("cto", "vp engineering", "vp of engineering", "head of engineering", "engineering manager", "tech lead", "chief technology"),
        "medium": ("university recruiter", "campus recruiter", "technical recruiter", "talent acquisition", "founder", "co-founder", "hr"),
    },
    "hr": {
        "high": ("university recruiter", "campus recruiter", "early careers", "talent acquisition", "head of hr", "people operations", "chief people", "recruiter", "hr"),
        "medium": ("founder's office", "founder", "ceo", "operations"),
    },
    "founders": {
        "high": ("founder", "co-founder", "ceo", "chief executive", "managing director", "founder's office"),
        "medium": ("cto", "cpo", "coo", "head of product", "vp"),
    },
}

ATS_ROLE_KEYWORDS = (
    "intern", "founder", "chief of staff", "product", "apm",
    "supply chain", "operations", "growth", "strategy", "analyst", "business",
)


def score_poc(title, track="all_business", has_email=False):
    """Score how strong a POC is for outreach (0-100) for the selected role track."""
    t = (title or "").lower()
    rules = TRACK_KEYWORDS.get(track, TRACK_KEYWORDS["all_business"])
    score = 35
    matched_role = "general"

    if any(k in t for k in rules["high"]):
        score = 85
        matched_role = "primary_poc"
    elif any(k in t for k in rules["medium"]):
        score = 68
        matched_role = "secondary_poc"
    elif any(k in t for k in ("manager", "lead", "head", "director", "vp")):
        score = 52
        matched_role = "leadership"

    if has_email:
        score = min(100, score + 10)
    return score, matched_role
