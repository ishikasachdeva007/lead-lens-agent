"""
pre_filter.py — v15
--------------------
Deterministic pre-filter that classifies JDs BEFORE the AI call.
Handles all clear-cut exclusions using Python rules only.

KEY CHANGES IN v15 (on top of v14):
  - Broker-dealers removed from viable company signals → Not Viable
  - Retail bank/credit union → always Not Viable (analytical role override removed)
  - Non-financial viable trigger updated: investment heads, FP&A, financial
    modelling, data analytics → Viable
  - Financial Planning Exclusion B expanded: now includes taxation, auditing,
    succession planning
  - Sales Exclusion 10 expanded: relationship management and frequent
    interaction with individual/potential customers now included
  - Trading Exclusion 12: trade support/back-office carve-out removed
  - Compliance Exclusion 15: financial due diligence carve-out removed
  - Client servicing Exclusion 17: account opening/closing added
  - Generic tokens list: shore, ridge, summit, peak, bridge, point removed

Returns one of two verdicts:
  "Not Viable" — clear exclusion, AI call skipped
  "Review_AI"  — ambiguous or contention present, send to AI
  (never returns "Viable" — only AI can do that)

Architecture:
  1. REIT detection — if REIT, skip all RE exclusions
  2. Hard role exclusions (title + JD keywords) — Exclusions 7-18
  3. Company-level exclusions — Exclusions 1-6
  4. Formal activity exclusions — A, B, C, D
  5. Everything else → Review_AI
"""

import re
from typing import Tuple

try:
    from rapidfuzz import fuzz as _fuzz
    _FUZZY_AVAILABLE = True
except ImportError:
    _FUZZY_AVAILABLE = False


# ─────────────────────────────────────────────────────────────────────────────
# GENERIC TOKENS — never drive a fuzzy company name match on their own
# NOTE v15: shore, ridge, summit, peak, bridge, point REMOVED from this list
# ─────────────────────────────────────────────────────────────────────────────

GENERIC_TOKENS = {
    "capital", "partners", "growth", "management", "group", "advisors",
    "advisers", "investments", "investment", "asset", "assets", "fund",
    "funds", "financial", "finance", "global", "national", "northern",
    "southern", "eastern", "western", "new", "first", "premier", "strategic",
    "solutions", "services", "holdings", "ventures", "equity", "credit",
    "wealth", "consulting", "associates", "international", "inc", "llc",
    "ltd", "lp", "llp", "co", "corp", "corporation",
    "the", "and", "of", "for", "in", "at", "by", "real", "estate",
}


# ─────────────────────────────────────────────────────────────────────────────
# REIT SIGNALS — if any present, skip all RE operator / lender exclusions
# ─────────────────────────────────────────────────────────────────────────────

REIT_SIGNALS = [
    "reit",
    "real estate investment trust",
    "publicly traded reit",
    "publicly-traded reit",
    "nyse:",
    "nasdaq:",
    "income-producing real estate",
    "distributions to shareholders",
    "distributions to unitholders",
    "publicly listed",
    "publicly traded",
    "traded on the",
    "exchange-listed",
]

# ─────────────────────────────────────────────────────────────────────────────
# LP FUND CAPITAL OVERRIDE — overrides RE operator exclusion when present
# ─────────────────────────────────────────────────────────────────────────────

LP_FUND_OVERRIDE_SIGNALS = [
    "institutional investors", "institutional capital",
    "lp capital", "limited partners",
    "fund capital", "investment fund",
    "aum", "assets under management",
    "raises capital", "raising capital",
    "private equity fund", "real estate fund",
    "investor capital", "pension fund",
    "endowment", "sovereign wealth",
    "fund of funds", "secondaries",
]


# ─────────────────────────────────────────────────────────────────────────────
# ROLE EXCLUSION SIGNALS
# ─────────────────────────────────────────────────────────────────────────────

# Role Exclusion 7 — Intern / fellowship (title match)
INTERN_TITLE_SIGNALS = [
    "intern", "internship", "fellowship", "fellow",
    "summer analyst", "summer associate", "summer mba", "summer intern",
    "venture fellow", "investment fellow", "research fellow",
    "co-op", "coop", "co op", "student",
]

# Role Exclusion 8 — HR / Recruitment (title match)
HR_TITLE_SIGNALS = [
    "human resources", "people ops", "people operations",
    "talent acquisition", "recruiter", "recruiting",
    "hr manager", "hr director", "head of hr", "chro",
    "chief people officer",
]

# Role Exclusion 9 — Strategic C-suite (title match — NOT CFO)
CSUITE_TITLE_SIGNALS = [
    "chief executive officer",
    "chief operating officer",
    "chief technology officer",
    "chief human resources",
]
CSUITE_ABBREV_PATTERNS = [
    r"\bceo\b", r"\bcoo\b", r"\bcto\b",
]

# Role Exclusion 10 — Sales as PRIMARY (JD match)
# v15: added relationship management and frequent interaction with
# individual/potential customers
SALES_PRIMARY_JD_SIGNALS = [
    "commission-only", "commission only", "100% commission",
    "profit participation within",
    "cold calling as", "cold calling is",
    "telemarketing",
    "high-volume phone sales",
    r"revenue targets.*\bkra\b",
    r"\bkra\b.*revenue targets",
    "new business development.*primary",
    "sales as.*primary",
    r"quota.*primary",
    "frequent interaction with.*customers",
    "frequent interaction with.*clients.*individual",
    "relationship management.*individual.*clients.*primary",
    "prospecting.*individual.*clients.*primary",
]

# Role Exclusion 11 — Physical / field (JD match)
FIELD_JD_SIGNALS = [
    "driver's license required", "drivers license required",
    "valid driver's license", "valid drivers license",
    "must travel to properties",
    "on-site property visits",
    "field visits required",
    "property inspections required",
]

# Role Exclusion 12 — Trading as KEY function (JD match)
# v15: trade support/back-office carve-out REMOVED — trading signals now
# always excluded regardless of context
TRADING_PRIMARY_JD_SIGNALS = [
    "execute trades", "trade execution.*primary", "trading.*central function",
    "portfolio execution.*primary", "place.*trade orders",
    "trading corporate debt",
    "order management.*primary",
    r"marketaxess.*primary", r"tradeweb.*primary",
    "trading desk.*primary",
    "trade orders.*primary",
]

# Role Exclusion 13 — Brokerage ops primary (JD match)
BROKERAGE_OPS_JD_SIGNALS = [
    "kyc.*aml.*primary", "kyc/aml.*primary",
    "money movement.*primary", "wire.*primary.*function",
    "trade lifecycle.*primary",
]

# Role Exclusion 14 — Technology implementation primary (JD match)
TECH_IMPL_JD_SIGNALS = [
    "yardi implementation", "yardi configuration", "yardi rollout",
    "erp implementation", "erp rollout", "erp deployment",
    "software implementation.*primary", "system implementation.*primary",
    "salesforce.*implementation.*primary",
]

# Role Exclusion 15 — Compliance / legal primary (JD match)
# v15: financial due diligence carve-out REMOVED — compliance signals now
# always excluded regardless of context
COMPLIANCE_PRIMARY_JD_SIGNALS = [
    "regulatory compliance.*primary", "chief compliance officer",
    "compliance framework.*ownership", "compliance officer.*primary",
    r"third.party risk management.*primary",
    r"tprm.*primary",
    "legal counsel.*primary", "general counsel",
    "chief legal officer",
    "compliance reporting.*primary",
    "regulatory reporting.*primary",
]

# Role Exclusion 16 — Mortgage / loan execution primary (JD match)
MORTGAGE_EXEC_JD_SIGNALS = [
    "bid stipulations",
    "residential mortgage contracts",
    "servicing transfers.*primary",
    "side-letter management.*primary",
    "loan origination.*primary role",
]

# Role Exclusion 17 — Client servicing or relationship management primary
# v15: added account opening/maintenance/closing
CLIENT_SERVICING_JD_SIGNALS = [
    "client account maintenance.*primary",
    "client servicing.*primary",
    r"\brelationship manager\b",
    "relationship management.*primary",
    "partnerships lead",
    "strategic partnerships.*primary",
    "account management.*primary",
    "client relationship.*primary",
    "partnership development.*primary",
    "external relationship management.*primary",
    "opening.*maintenance.*closing.*accounts",
    "account opening.*primary",
    "account closing.*primary",
]

# Role Exclusion 18 — Primary asset manager / external representative
EXTERNAL_REP_JD_SIGNALS = [
    "primary point of contact.*external",
    "primary.*point of contact.*lender",
    "primary.*point of contact.*broker",
    r"negotiate.*lenders",
    r"negotiate.*brokers",
    r"negotiate.*counterpart",
    "fiduciary ownership",
    r"full p.l responsibility",
    "full p&l responsibility",
    "own the asset.*primary",
    "lease negotiation.*primary",
    "represent.*ownership.*externally",
    "represent.*firm.*externally",
    "investment decision.making.*primary",
    "discretionary.*authority.*primary",
    "governance responsibility.*primary",
    "fiduciary responsibility.*primary",
]

# REIT-specific role exclusion signals
# REITs pass company-level pre-filter but the ROLE is still assessed
# These signals indicate the role is property-level execution, not analytical support
# Note: these fire when 2+ signals match (counted in pre_filter function)
# Individual signals can appear in analytical roles too — it is the combination that matters
REIT_ROLE_EXCLUSION_SIGNALS = [
    r"abstract leases",
    r"lease abstraction",
    r"tenant onboarding",
    r"coordinate site visits",
    r"manage.*communications with tenants",
    r"ongoing communications with tenants",
    r"collections process.*portfolio",
    r"tracking rent payments",
    r"cam reconciliations",
    r"work closely with.*brokers.*legal counsel",
    r"lease renewals.*disputes",
    r"own the.*collections process",
    r"post-closing deliverables.*tenants",
    r"direct.*property managers",
    r"lease administration.*primary",
    r"tenant.*reimbursables.*reconciliation",
]


# ─────────────────────────────────────────────────────────────────────────────
# COMPANY-LEVEL EXCLUSION SIGNALS
# ─────────────────────────────────────────────────────────────────────────────

# Exclusion 1 — Direct competitor (JD signals)
COMPETITOR_JD_SIGNALS = [
    "fractional cfo", "outsourced cfo", "outsourced accounting",
    "outsourced bookkeeping", "outsourced finance",
    "fund administration services.*to clients",
    "fund admin.*platform.*clients",
    r"we provide.*accounting.*services.*to.*clients",
    "accounting.*outsourcing.*firm",
    "finance.*outsourcing.*firm",
    "virtual cfo", "part-time cfo.*services",
    "we are.*outsourced.*finance",
    "outsourced.*financial.*operations.*to",
    "outsourced asset management.*operations",
    "fund accounting.*for clients",
]

# Exclusion 2 — RE lender signals
RE_LENDER_JD_SIGNALS = [
    "bridge loan.*primary", "bridge lending.*primary", "bridge lender.*primary",
    "construction loan.*primary", "construction lending", "construction lender",
    "hard money lending", "fix-and-flip.*primary", "fix and flip.*primary",
    "loan origination.*primary", "originating loans.*primary",
    "loan servicing.*primary", "mortgage servicing.*primary",
    "private lender.*primary", "direct lender.*primary",
    "merchant cash advance.*primary",
    "sba loan origination", "sba lending.*primary",
    "lender finance", "specialty finance lender",
]

# Exclusion 2 — RE operator signals
RE_OPERATOR_JD_SIGNALS = [
    r"property manager.*primary",
    "homebuilder", "home builder",
    "residential developer",
    r"we develop.*residential",
    r"we build.*residential",
    r"ground.up construction.*primary",
    "vertically integrated real estate developer",
    "vertically integrated real estate operator",
]

# Exclusion 3 — Retail bank / credit union
# v15: analytical role override REMOVED — always Not Viable
RETAIL_BANK_SIGNALS = [
    "credit union", "federal credit union", "community credit union",
    "savings bank", "community bank", "retail banking",
    "banking for individuals", "retail bank",
    r"member.{0,10}fdic",
    r"insured by the fdic",
]

# Exclusion 4 — Public sector / nonprofit
# Must NOT fire on "city of" / "state of" in addresses only
PUBLIC_SECTOR_JD_SIGNALS = [
    "government agency", "municipal government",
    "city government", "county government",
    r"public sector.*employer",
    "nonprofit organization", "not-for-profit",
    r"501\(c\)",
    "community development corporation",
    "urban revitalization.*nonprofit",
    "public school district", "public university system",
    "housing authority",
    "non-profit.*real estate developer",
    "non-profit.*property manager",
    r"non.profit.*mission.*affordable housing",
]

# Investment role signals — override public sector exclusion
# Public pension funds with investment analyst roles remain Viable
INVESTMENT_ROLE_OVERRIDE = [
    "investment analyst", "private markets", "endowment",
    "portfolio management", "asset allocation", "pension investment",
    "chief financial officer", "cfo", "finance director",
    "financial analyst", "financial planning", "fp&a",
    "investment management", "portfolio analyst",
]

# Exclusion 5 — Non-financial / zero finance signal
NON_FINANCIAL_SIGNALS = [
    "real estate content platform",
    "real estate media",
    "working capital platform",
    "supply chain finance platform",
    "early payment platform",
    "proptech platform",
    "cre technology platform",
    "ai tools platform",
    "podcast.*company",
    "media company.*real estate",
]

# Tech platform signals — excluded regardless of role type
# These are technology companies, not financial services firms
# No FP&A/finance role override applies
TECH_PLATFORM_SIGNALS = [
    "fraud prevention.*platform",
    "aml.*compliance.*platform",
    "risk platform.*fraud",
    "fight financial crime.*platform",
    "fraud detection.*platform",
    "leading agentic risk platform",
    "integrated.*fraud.*aml.*solutions",
    # Data product/vendor companies — sell data TO financial firms, not financial firms
    "data.*analytics division.*of",
    r"otc.*data.*products.*to.*clients",
    r"market data.*provider.*to.*clients",
    r"data product.*roadmap.*clients",
    r"sell.*data.*to.*financial",
    r"proprietary data.*to.*clients",
    r"data division.*of.*group",
]

# Exclusion 6 — Crypto / DeFi / Web3 firms
# Crypto firms are a company-level exclusion by default.
# The only exception is a role with genuine institutional finance signals
# at a crypto firm that manages external institutional capital
# (e.g. a crypto hedge fund with LP investors, not a crypto platform).
CRYPTO_JD_SIGNALS = [
    "defi protocol", "defi platform", "decentralized finance",
    "crypto exchange", "cryptocurrency exchange",
    "blockchain protocol", "web3 protocol",
    "nft platform", "nft marketplace",
    "prop trading.*crypto",
    "algorithmic trading.*crypto",
]

# Crypto company name signals — if company name contains these,
# treat as crypto firm and exclude unless institutional finance override
CRYPTO_COMPANY_SIGNALS = [
    "crypto", "blockchain", "web3", r"\bdefi\b", "nft", "bitcoin",
    "ethereum", "coinbase", "binance", "digital assets",
]

# Institutional finance override — only pass a crypto firm through
# if these signals appear in the JD, indicating external capital management
CRYPTO_INSTITUTIONAL_OVERRIDE = [
    "institutional investors", "institutional capital",
    "hedge fund", "investment fund", "aum", "assets under management",
    "limited partners", "lp capital", "external capital",
]

# Broker-dealer signals — v15: broker-dealers now Not Viable
# (removed from viable company signals)
BROKER_DEALER_SIGNALS = [
    # These are unambiguous — explicit BD role execution language
    "broker-dealer.*client accounts",
    "broker dealer.*client accounts",
    r"registered broker.dealer.*executing.*trades",
    r"registered broker.dealer.*managing.*client.*portfolios",
    "finra.*client.*portfolios",
    "securities execution.*broker",
    "executing trades.*clients",
    "brokerage.*client accounts.*primary",
    # Portfolio management for individual/retail clients
    "managing.*portfolios.*private clients",
    "managing.*portfolios.*individual clients",
    "equity.*fixed income.*balanced portfolios.*private clients",
    "investment management.*private clients.*institutions",
]

# BD registration facts — these alone do NOT exclude
# Many IB boutiques and advisory firms are registered but role is analytical
# These only trigger exclusion when combined with client-facing role signals
BD_REGISTRATION_SIGNALS = [
    "registered broker.dealer",
    "broker-dealer",
    "broker dealer",
    "member finra",
    "member of finra",
]

# Role signals that confirm client-facing brokerage when combined with BD registration
BD_ROLE_SIGNALS = [
    "client accounts", "managing client", "retail clients",
    "individual investors", "commission", "brokerage services",
    "executing.*on behalf of clients", "trading for clients",
]

# Non-financial viable override — v15 updated trigger
# Non-financial companies hiring for these roles → pass to AI (Viable)
NON_FINANCIAL_VIABLE_ROLE_SIGNALS = [
    "head of investment", "investment head",
    "fp&a", "financial planning and analysis", "financial planning & analysis",
    "financial modelling", "financial modeling",
    "data analytics", "data analyst",
    "financial analyst", "investment analyst",
    "corporate finance", "capital markets",
    "financial controller", "controller",
    "chief financial officer", "cfo",
    "head of finance",
]


# ─────────────────────────────────────────────────────────────────────────────
# FORMAL ACTIVITY EXCLUSION SIGNALS
# ─────────────────────────────────────────────────────────────────────────────

FIDUCIARY_SIGNALS = [
    "fiduciary.*primary", "erisa fiduciary",
    r"registered investment advi.*discretionary",
    "discretionary authority.*clients",
    "discretionary investment management.*primary",
    "act as trustee", "acting as trustee",
    r"trust company.*primary",
]

# Formal Exclusion B — v15: now includes taxation, auditing, succession planning
FINANCIAL_PLANNING_SIGNALS = [
    "retirement planning.*individuals", "estate planning.*individuals",
    "insurance planning",
    "cash flow planning.*individuals",
    "financial plan.*individuals", "personal financial planning",
    "comprehensive financial plan",
    "cfp.*financial planning",
    "financial planning firm.*individuals",
    "succession planning.*individuals",
    "tax planning.*individuals",
    "tax preparation.*individuals",
    "audit.*individuals.*primary",
    "taxation.*individuals.*primary",
]

PERSONAL_WEALTH_SIGNALS = [
    r"high.net.worth individuals.*primary",
    "hnw individuals.*clients",
    "personal wealth management",
    r"family wealth management.*individuals",
    "bespoke.*wealth", "concierge.*wealth",
    r"ultra high net worth.*clients",
    "wealth management.*individuals and families",
    r"serving.*individuals.*families.*wealth",
    "manage portfolios.*objectives of our clients",
    "manage portfolios.*objectives of clients",
    r"needs and goals of individuals.*families",
    "growth and preservation of.*assets.*estate.*clients",
    "customized investment programs.*families",
    "wealth advisory.*individuals.*families",
    r"helping.*families.*individuals.*manage.*wealth",
    "personalized financial advice.*individuals",
    "personalized financial planning.*individuals",
]

# Personal wealth override — if JD contains these institutional signals,
# the personal wealth pre-filter does NOT fire. The role is institutional
# even if the company also serves families.
PERSONAL_WEALTH_INSTITUTIONAL_OVERRIDE = [
    "private equity", "due diligence", "portfolio monitoring",
    "financial modelling", "financial modeling",
    "lp", "institutional investors", "endowment",
    "investment analyst", "pe analyst", "venture capital",
    "fund of funds", "co-investment", "co-invest",
]

TAXATION_SIGNALS = [
    "tax preparation.*primary", "tax compliance.*primary",
    "gosystem",
    "tax advisory.*primary", "tax planning.*primary",
    "tax return preparation", "tax strategy.*primary",
    "cpa.*tax.*primary", "income tax.*primary",
]


# ─────────────────────────────────────────────────────────────────────────────
# HELPER FUNCTIONS
# ─────────────────────────────────────────────────────────────────────────────

# ─────────────────────────────────────────────────────────────────────────────
# HELPER FUNCTIONS
# ─────────────────────────────────────────────────────────────────────────────

def _norm(text: str) -> str:
    return str(text).lower().strip()


def _matches_any(text: str, signals: list) -> Tuple[bool, str]:
    """Regex search — returns (matched, signal_that_matched)."""
    text_norm = _norm(text)
    for signal in signals:
        if re.search(signal, text_norm):
            return True, signal
    return False, ""


def _contains_any(text: str, keywords: list) -> bool:
    """Simple substring check."""
    text_norm = _norm(text)
    return any(kw in text_norm for kw in keywords)


def _normalise_company(name: str) -> str:
    """Strip punctuation and legal suffixes for name comparison."""
    name = _norm(name)
    name = re.sub(r"[^\w\s]", " ", name)
    for suffix in [r"\bllc\b", r"\binc\b", r"\bltd\b", r"\blp\b",
                   r"\bllp\b", r"\bcorp\b", r"\bcorporation\b"]:
        name = re.sub(suffix, "", name)
    return " ".join(name.split())


def _get_distinctive_tokens(name: str) -> set:
    """Tokens remaining after stripping generic financial words."""
    return set(_normalise_company(name).split()) - GENERIC_TOKENS


def _is_reit(company: str, jd: str) -> bool:
    """Returns True if any REIT signal is found in company name or JD."""
    combined = _norm(company) + " " + _norm(jd)
    return any(signal in combined for signal in REIT_SIGNALS)


def _has_lp_fund_capital(combined: str) -> bool:
    """Returns True if LP / institutional fund capital signal is present."""
    return any(s in combined for s in LP_FUND_OVERRIDE_SIGNALS)


# ─────────────────────────────────────────────────────────────────────────────
# SHORT / THIN JD DETECTION
# ─────────────────────────────────────────────────────────────────────────────

SHORT_JD_WORD_THRESHOLD = 60


def _jd_word_count(jd: str) -> int:
    """Count meaningful words in JD."""
    clean = jd.strip()
    if not clean or clean == "-":
        return 0
    return len(clean.split())


def _is_short_jd(jd: str) -> bool:
    """True if JD has insufficient content for reliable automated scoring."""
    return _jd_word_count(jd) < SHORT_JD_WORD_THRESHOLD


# ─────────────────────────────────────────────────────────────────────────────
# MAIN PRE-FILTER FUNCTION
# ─────────────────────────────────────────────────────────────────────────────

def pre_filter(company: str, title: str, jd: str, company_desc: str = "") -> Tuple[str, str]:
    """
    Returns (verdict, reason) where verdict is one of:
      "Not Viable" — clear exclusion, skip AI call
      "Review_AI"  — ambiguous or contention present, send to AI

    Parameters:
      company      : company name
      title        : job title
      jd           : job description (source of truth for role evaluation)
      company_desc : optional separate company description column from job_posts.xlsx
                     Used for company-type signals only (not role evaluation)

    ARCHITECTURE:
      - Role exclusions (7-18): checked against JD only
      - Company exclusions (1-6): checked against JD only
      - Company name: used for REIT detection, fuzzy exclusion list, crypto check
      - company_desc: used alongside JD for company-type signals (LP fund, REIT)
      - JD is always the source of truth for what the ROLE requires

    NOTE: This function NEVER returns "Viable".
          Only the AI enrichment layer can promote a lead to Viable.
    """
    company_norm    = _norm(company)
    title_norm      = _norm(title)
    jd_norm         = _norm(jd)
    desc_norm       = _norm(company_desc)

    # Combined company context — company name + separate description (NOT role JD)
    # Used only for company-type signal checks, never for role exclusions
    company_context = f"{company_norm} {desc_norm}"

    # jd_and_title — used for role-level checks
    jd_and_title = f"{title_norm} {jd_norm}"

    # ── STEP 0: REIT DETECTION ────────────────────────────────────────────
    # Check company name + description + JD — REIT can appear in any
    # If found, bypass ALL RE operator and lender exclusions
    is_reit = _is_reit(f"{company} {company_desc}", jd)

    # ── STEPS 1-3: TITLE-ONLY EXCLUSIONS — run BEFORE short JD check ─────
    # These fire on the title alone so even an empty JD cannot bypass them.
    # Intern/fellowship, HR/recruitment, strategic C-suite are always clear
    # from the title regardless of JD content.

    # Role Exclusion 7 — Intern / fellowship (title only)
    for signal in INTERN_TITLE_SIGNALS:
        if signal in title_norm:
            return "Not Viable", f"Role Exclusion 7 (intern/fellowship): '{signal}'"

    # Role Exclusion 8 — HR / recruitment (title only)
    for signal in HR_TITLE_SIGNALS:
        if signal in title_norm:
            return "Not Viable", f"Role Exclusion 8 (HR/recruitment): '{signal}'"

    # Role Exclusion 9 — Strategic C-suite (title only — NOT CFO)
    for signal in CSUITE_TITLE_SIGNALS:
        if signal in title_norm:
            return "Not Viable", f"Role Exclusion 9 (C-suite): '{signal}'"
    for pattern in CSUITE_ABBREV_PATTERNS:
        if re.search(pattern, title_norm):
            return "Not Viable", f"Role Exclusion 9 (C-suite abbrev): '{pattern}'"

    # ── COMPANY NAME EXCLUSION — Crypto firm (before short JD check) ─────
    # Crypto firms are excluded by default via company name alone.
    # This fires before the short JD check so empty JDs don't bypass it.
    # Only exception: genuine institutional capital (LP investors, AUM).
    is_crypto_company = _matches_any(company_context, CRYPTO_COMPANY_SIGNALS)[0]
    if is_crypto_company:
        has_institutional = _contains_any(
            f"{jd_norm} {desc_norm}", CRYPTO_INSTITUTIONAL_OVERRIDE
        )
        if not has_institutional:
            return "Not Viable", f"Exclusion 6 (crypto/Web3 firm): company name signal"

    # ── STEP 0.5: SHORT JD DETECTION ─────────────────────────────────────
    # JDs with fewer than 60 words cannot be reliably scored by rules or AI.
    # Send to human review — flagged as SHORT_JD in reason.
    # Title-only exclusions and crypto company check above have already fired
    # if applicable, so this only catches genuinely ambiguous thin JDs.
    if _is_short_jd(jd):
        word_count = _jd_word_count(jd)
        return "Review_AI", f"SHORT_JD ({word_count} words) — insufficient content for automated scoring, human review required"

    # ── STEP 4: Role Exclusion 10 — Sales as primary (JD only) ───────────
    matched, signal = _matches_any(jd_norm, SALES_PRIMARY_JD_SIGNALS)
    if matched:
        return "Not Viable", f"Role Exclusion 10 (sales/RM primary): '{signal}'"

    # ── STEP 5: Role Exclusion 11 — Physical / field (JD only) ───────────
    matched, signal = _matches_any(jd_norm, FIELD_JD_SIGNALS)
    if matched:
        return "Not Viable", f"Role Exclusion 11 (field/physical): '{signal}'"

    # ── STEP 6: Role Exclusion 12 — Trading as key function (JD only) ────
    matched, signal = _matches_any(jd_norm, TRADING_PRIMARY_JD_SIGNALS)
    if matched:
        return "Not Viable", f"Role Exclusion 12 (trading primary): '{signal}'"

    # ── STEP 7: Role Exclusion 13 — Brokerage ops primary (JD only) ──────
    matched, signal = _matches_any(jd_norm, BROKERAGE_OPS_JD_SIGNALS)
    if matched:
        return "Not Viable", f"Role Exclusion 13 (brokerage ops primary): '{signal}'"

    # ── STEP 8: Role Exclusion 14 — Tech implementation primary (JD only)
    matched, signal = _matches_any(jd_norm, TECH_IMPL_JD_SIGNALS)
    if matched:
        return "Not Viable", f"Role Exclusion 14 (tech implementation primary): '{signal}'"

    # ── STEP 9: Role Exclusion 15 — Compliance / legal primary (JD only) ─
    matched, signal = _matches_any(jd_norm, COMPLIANCE_PRIMARY_JD_SIGNALS)
    if matched:
        return "Not Viable", f"Role Exclusion 15 (compliance/legal primary): '{signal}'"

    # ── STEP 10: Role Exclusion 16 — Mortgage / loan execution (JD only) ─
    matched, signal = _matches_any(jd_norm, MORTGAGE_EXEC_JD_SIGNALS)
    if matched:
        return "Not Viable", f"Role Exclusion 16 (mortgage/loan execution): '{signal}'"

    # ── STEP 11: Role Exclusion 17 — Client servicing / RM primary (JD only)
    matched, signal = _matches_any(jd_norm, CLIENT_SERVICING_JD_SIGNALS)
    if matched:
        return "Not Viable", f"Role Exclusion 17 (client servicing/RM primary): '{signal}'"

    # ── STEP 12: Role Exclusion 18 — External representative (JD only) ───
    matched, signal = _matches_any(jd_norm, EXTERNAL_REP_JD_SIGNALS)
    if matched:
        return "Not Viable", f"Role Exclusion 18 (primary external representative): '{signal}'"

    # ── STEP 12b: REIT role exclusion — property-level execution ─────────
    # REITs pass company-level pre-filter automatically (never excluded at company level).
    # BUT the role is still assessed independently.
    # A REIT role is Not Viable when the JD describes property-level execution as primary:
    # lease administration, tenant communications, broker/legal coordination as primary contact.
    # A REIT role is Viable when: portfolio analytics, investor reporting, financial modelling,
    # FP&A, acquisition analysis, capital markets analytics.
    # Requires 2+ signal matches to avoid false positives — single signals can appear
    # in analytical roles as secondary context.
    if is_reit:
        reit_role_matches = [
            sig for sig in REIT_ROLE_EXCLUSION_SIGNALS
            if re.search(sig, jd_norm)
        ]
        if len(reit_role_matches) >= 2:
            return "Not Viable", f"REIT role exclusion (property-level execution): {reit_role_matches[:2]}"

    # ── STEP 13: Exclusion 1 — Direct competitor (JD only) ───────────────
    # Only exclusion where a single signal is sufficient regardless of role.
    # Checked against JD only — company name alone never triggers this.
    matched, signal = _matches_any(jd_norm, COMPETITOR_JD_SIGNALS)
    if matched:
        return "Not Viable", f"Exclusion 1 (direct competitor): '{signal}'"

    # ── STEP 14: Exclusion 2 — RE lender (JD only) ───────────────────────
    # Skip entirely if REIT detected.
    # LP fund capital in JD OR company description overrides this exclusion.
    if not is_reit:
        matched, signal = _matches_any(jd_norm, RE_LENDER_JD_SIGNALS)
        if matched:
            if not _has_lp_fund_capital(f"{jd_norm} {desc_norm}"):
                return "Not Viable", f"Exclusion 2 (RE/financial lender): '{signal}'"

    # ── STEP 15: Exclusion 2 — RE operator (JD only) ─────────────────────
    # Skip entirely if REIT detected.
    # LP fund capital in JD OR company description overrides this exclusion.
    if not is_reit:
        matched, signal = _matches_any(jd_norm, RE_OPERATOR_JD_SIGNALS)
        if matched:
            if not _has_lp_fund_capital(f"{jd_norm} {desc_norm}"):
                return "Not Viable", f"Exclusion 2 (RE operator/developer): '{signal}'"

    # ── STEP 16: Exclusion 3 — Retail bank / credit union (JD only) ──────
    matched, signal = _matches_any(jd_norm, RETAIL_BANK_SIGNALS)
    if matched:
        return "Not Viable", f"Exclusion 3 (retail bank/credit union): '{signal}'"

    # ── STEP 17: Exclusion 4 — Public sector / nonprofit (JD only) ───────
    # Only fires on explicit public sector company description in JD.
    # Public pension funds with finance/investment roles → pass through.
    matched, signal = _matches_any(jd_norm, PUBLIC_SECTOR_JD_SIGNALS)
    if matched:
        has_investment_role = _contains_any(jd_and_title, INVESTMENT_ROLE_OVERRIDE)
        if not has_investment_role:
            return "Not Viable", f"Exclusion 4 (public sector/nonprofit): '{signal}'"

    # ── STEP 18: Exclusion 5 — Non-financial / zero finance signal ────────
    # Check JD AND company description — company desc may have the clearest signal
    matched, signal = _matches_any(f"{jd_norm} {desc_norm}", NON_FINANCIAL_SIGNALS)
    if matched:
        has_finance_role = _contains_any(jd_and_title, NON_FINANCIAL_VIABLE_ROLE_SIGNALS)
        if not has_finance_role:
            return "Not Viable", f"Exclusion 5 (non-financial platform/media): '{signal}'"

    # ── STEP 18b: Tech platform exclusion — NO viable role override ───────
    # Fraud/AML/risk tech companies are not Company XYZ's client base
    # regardless of whether the role is FP&A or finance
    matched, signal = _matches_any(f"{jd_norm} {desc_norm}", TECH_PLATFORM_SIGNALS)
    if matched:
        return "Not Viable", f"Exclusion 5b (tech platform — not institutional finance): '{signal}'"

    # ── STEP 19: Exclusion 6 — Crypto / DeFi JD signals ─────────────────
    # Company name crypto check already ran before short JD detection.
    # This step catches crypto/DeFi language in the JD for non-crypto-named firms.
    matched_crypto_jd, crypto_signal = _matches_any(jd_norm, CRYPTO_JD_SIGNALS)
    if matched_crypto_jd:
        has_institutional = _contains_any(jd_norm, CRYPTO_INSTITUTIONAL_OVERRIDE)
        if not has_institutional:
            return "Not Viable", f"Exclusion 6 (crypto/DeFi): '{crypto_signal}'"

    # ── STEP 20: Broker-dealer exclusion ──────────────────────────────────
    # Investment banks often have affiliated broker-dealer entities for regulated
    # activities. IB roles (M&A, capital markets advisory, financial modelling)
    # are functionally distinct from broker-dealer activities.
    # "Registered broker-dealer" in a JD is typically a firm-level compliance
    # disclosure, not a role requirement.
    # ONLY exclude if role explicitly involves trading, sales & trading,
    # or execution of securities transactions.
    # Check JD AND company description for explicit BD ROLE signals only.
    matched, signal = _matches_any(f"{jd_norm} {desc_norm}", BROKER_DEALER_SIGNALS)
    if matched:
        return "Not Viable", f"Exclusion — broker-dealer role: '{signal}'"

    # ── STEP 21: Formal Activity Exclusion A — Fiduciary (JD only) ────────
    matched, signal = _matches_any(jd_norm, FIDUCIARY_SIGNALS)
    if matched:
        return "Not Viable", f"Formal Exclusion A (fiduciary activity): '{signal}'"

    # ── STEP 22: Formal Activity Exclusion B — Financial planning (JD only)
    matched, signal = _matches_any(jd_norm, FINANCIAL_PLANNING_SIGNALS)
    if matched:
        return "Not Viable", f"Formal Exclusion B (financial planning for individuals): '{signal}'"

    # ── STEP 23: Formal Activity Exclusion C — Personal wealth mgmt (JD only)
    matched, signal = _matches_any(jd_norm, PERSONAL_WEALTH_SIGNALS)
    if matched:
        # Override: if JD has institutional investment signals, the role is
        # institutional even if company also serves families/non-profits
        # e.g. Hirtle PE Investment Analyst doing PE due diligence for non-profits
        has_institutional_role = _contains_any(
            jd_and_title, PERSONAL_WEALTH_INSTITUTIONAL_OVERRIDE
        )
        if not has_institutional_role:
            return "Not Viable", f"Formal Exclusion C (personal wealth management): '{signal}'"

    # ── STEP 24: Formal Activity Exclusion D — Taxation primary (JD only) ─
    matched, signal = _matches_any(jd_norm, TAXATION_SIGNALS)
    if matched:
        return "Not Viable", f"Formal Exclusion D (taxation primary): '{signal}'"

    # ── STEP 25: Pass to AI ───────────────────────────────────────────────
    return "Review_AI", "No clear exclusion — send to AI for full evaluation"


# ─────────────────────────────────────────────────────────────────────────────
# COMPANY NAME MATCHING UTILITY
# Used by pipeline.py for exclusion list lookups
# ─────────────────────────────────────────────────────────────────────────────

def is_excluded_company(input_name: str, excluded_names: list) -> Tuple[bool, str]:
    """
    Returns (is_match, matched_name).

    Matching rules (v15):
      1. Exact normalised name match → always exclude
      2. Fuzzy score >= 92 AND at least one distinctive (non-generic) token
         shared → exclude
      3. Neither → no match

    Generic tokens list updated in v15:
      shore, ridge, summit, peak, bridge, point removed from generic list
      so they CAN now act as distinctive tokens.
    """
    norm_input = _normalise_company(input_name)
    distinctive_input = _get_distinctive_tokens(input_name)

    for excluded in excluded_names:
        norm_excluded = _normalise_company(excluded)

        # Exact normalised match
        if norm_input == norm_excluded:
            return True, excluded

        # Fuzzy match — only if distinctive token overlap exists
        distinctive_excluded = _get_distinctive_tokens(excluded)

        if not distinctive_input or not distinctive_excluded:
            continue

        if not (distinctive_input & distinctive_excluded):
            continue

        if _FUZZY_AVAILABLE:
            score = _fuzz.token_sort_ratio(norm_input, norm_excluded)
            if score >= 92:
                return True, excluded

    return False, ""


# ─────────────────────────────────────────────────────────────────────────────
# QUICK TEST
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    tests = [
        # Not Viable — RE lender
        ("Gelt Financial", "RE Analyst", "bridge loans construction loans mortgage products"),
        # Review_AI — REIT bypass
        ("Sabra Health Care REIT", "Director Investments", "healthcare reit publicly traded institutional investors"),
        # Not Viable — broker-dealer (v15 new rule)
        ("Gilder Gagnon Howe", "Research Analyst", "registered broker-dealer member finra research analyst"),
        # Not Viable — retail bank (no analytical override in v15)
        ("Everwise Credit Union", "Finance Investment Analyst", "alm modelling portfolio analysis credit union"),
        # Not Viable — relationship manager
        ("Tradable", "Relationship Manager", "relationship manager capital markets primary function"),
        # Not Viable — partnerships lead
        ("Slash", "Partnerships Lead PE", "partnership development external relationship management primary"),
        # Not Viable — fiduciary external rep
        ("Hiive", "VP Investments", "fiduciary ownership investment decision-making governance responsibility primary"),
        # Review_AI — public pension with investment analyst role
        ("IMRF", "Investment Analyst Private Markets", "public pension fund private markets analysis due diligence"),
        # Review_AI — RE developer but has LP fund capital
        ("PRG Real Estate", "Asset Management Analyst", "institutional investors lp capital financial modelling portfolio analysis"),
        # Not Viable — competitor
        ("Linnovate Partners", "Assistant Fund Accounting Manager", "fund administration services to clients outsourced operations"),
        # Review_AI — global AM, clearly viable
        ("Future Standard", "Research Associate", "global alternative asset manager 93 billion aum private equity credit"),
        # Not Viable — Ladenburg, relationship management/BD primary
        ("Ladenburg Thalmann", "Managing Director Investment Banking", "relationship management business development client relationships primary revenue targets"),
    ]

    print("=" * 70)
    print("pre_filter.py v15 — Test Results")
    print("=" * 70)
    for company, title, jd in tests:
        verdict, reason = pre_filter(company, title, jd)
        print(f"\n  Company : {company}")
        print(f"  Title   : {title}")
        print(f"  Verdict : {verdict}")
        print(f"  Reason  : {reason}")
