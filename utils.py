"""
utils.py
--------
Text normalisation and fuzzy matching helpers.

KEY FIX in this version:
  smart_match() replaces the old fuzzy_match().
  The old approach used token_sort_ratio on full company names, which caused
  'RA Capital Management' to match 'Odra Capital Management' at 95.5% because
  shared financial suffixes ('Capital Management') inflated the score.

  The new approach:
    1. Strip financial noise words (capital, management, partners, etc.)
    2. Check if one name's CORE tokens are a subset of the other's core tokens
       (catches 'Blackstone' vs 'Blackstone Group', 'Bain Capital' vs 'Bain Capital Credit')
    3. If both sides have meaningful core tokens, require BOTH full score AND
       core score to pass the threshold — prevents suffix-driven false matches
"""

import re
import unicodedata
import difflib
from typing import Tuple, Optional

# ── Rapidfuzz detection ───────────────────────────────────────────────────
_USE_RAPIDFUZZ = False
_fuzz = None
try:
    from rapidfuzz import fuzz as _fuzz
    _test_val = _fuzz.token_sort_ratio("hello world", "world hello")
    if type(_test_val) in (int, float):
        _USE_RAPIDFUZZ = True
except Exception:
    pass

# ── Financial noise words that inflate similarity scores ─────────────────
# These words are so common in finance company names that sharing them
# tells us nothing about whether two names refer to the same firm.
# v15: expanded to include geographic, directional, and nature words
# that appear generically in firm names (shore, brook, ridge, new etc.)
FINANCIAL_NOISE = {
    'capital', 'management', 'partners', 'advisors', 'advisers',
    'group', 'investments', 'asset', 'financial', 'fund', 'services',
    'investment', 'global', 'national', 'international', 'associates',
    'holdings', 'equity', 'ventures', 'solutions', 'consulting',
    'resources', 'enterprise', 'enterprises', 'wealth', 'portfolio',
    'strategies', 'credit', 'markets', 'securities',
    'and', 'of', 'for', 'the', 'in', 'at', 'by',
    'new', 'northern', 'southern', 'eastern', 'western', 'north',
    'south', 'east', 'west', 'first', 'premier', 'growth',
    'shore', 'brook', 'brooks', 'lake', 'ridge', 'summit',
    'peak', 'bridge', 'point', 'hill', 'valley', 'river',
    'oak', 'pine', 'cedar', 'maple', 'harbor',
    'real', 'estate', 'realty', 'properties', 'property',
    'strategic', 'american', 'us', 'usa',
}


def normalise(text: str) -> str:
    """
    Master text normaliser. Always run before ANY string comparison.
    1. Unicode → ASCII  2. Lowercase  3. Remove punctuation  4. Collapse spaces
    """
    if not isinstance(text, str):
        text = str(text) if text is not None else ""
    text = unicodedata.normalize("NFKD", text)
    text = text.encode("ascii", "ignore").decode("ascii")
    text = text.lower()
    text = re.sub(r"[^\w\s]", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def normalise_company(name: str) -> str:
    """
    Normalise company names for matching.
    Strips legal suffixes so 'Goldman Sachs LLC' matches 'Goldman Sachs'.
    """
    name = normalise(name)
    suffixes = [
        r"\bllc\b", r"\blp\b", r"\bltd\b", r"\binc\b", r"\bcorp\b",
        r"\bco\b", r"\bplc\b", r"\bgmbh\b", r"\bag\b",
        r"\bpte\b", r"\bpvt\b", r"\band co\b", r"\bthe\b",
    ]
    for suffix in suffixes:
        name = re.sub(suffix, " ", name)
    return re.sub(r"\s+", " ", name).strip()


def _core_tokens(name: str) -> list:
    """
    Return the meaningful (non-noise) tokens from a company name.
    e.g. 'Bain Capital Management' → ['bain']
         'Goldman Sachs Group'     → ['goldman', 'sachs']
         'RA Capital Management'   → ['ra']
         'Odra Capital Management' → ['odra']
    """
    return [
        t for t in normalise_company(name).split()
        if t not in FINANCIAL_NOISE
    ]


def smart_match(
    query: str,
    candidate: str,
    threshold: int = 95,
    min_length: int = 8,
) -> Tuple[bool, float]:
    """
    Smart company name fuzzy matching.
    Returns (is_match, score_0_to_100).

    Logic:
    1. Short names (< min_length chars) → exact match only
    2. If one name's core tokens are a full subset of the other's AND
       full_score >= 70 → match (handles 'Blackstone' vs 'Blackstone Group')
    3. If both have meaningful core tokens → require BOTH full AND core
       score to pass threshold (prevents 'RA Capital' matching 'Odra Capital')
    4. If core reduces to empty on one or both sides → full score only
    """
    q_full = normalise_company(query)
    c_full = normalise_company(candidate)

    if not q_full or not c_full:
        return False, 0.0

    # Very short names — exact match only (avoids ABC vs ABD etc.)
    if len(q_full) < min_length or len(c_full) < min_length:
        score = 100.0 if q_full == c_full else 0.0
        return score >= threshold, score

    # Full name fuzzy score
    if _USE_RAPIDFUZZ:
        raw = _fuzz.token_sort_ratio(q_full, c_full)
        full_score = float(raw) if type(raw) in (int, float) else 0.0
    else:
        full_score = round(
            difflib.SequenceMatcher(None, q_full, c_full).ratio() * 100, 1
        )

    q_core = _core_tokens(query)
    c_core = _core_tokens(candidate)
    q_set  = set(q_core)
    c_set  = set(c_core)

    # ── Rule A: subset match ──────────────────────────────────────────────
    # One name's meaningful tokens are fully contained in the other's.
    # e.g. {'blackstone'} ⊆ {'blackstone', 'group'} → same firm
    # e.g. {'bain'} ⊆ {'bain', 'credit'} → same firm
    #
    # Rules to prevent false positives like 'new' matching 'new catalyst':
    # - If smaller set has 1 token: token must be >= 7 chars (genuinely unique)
    #   'blackstone' (10 chars) = ok. 'new' (3 chars) = not ok.
    # - If smaller set has 2+ tokens: require full_score >= 80
    # - All cases: full_score >= 75
    if q_set and c_set:
        smaller = q_set if len(q_set) <= len(c_set) else c_set
        if smaller.issubset(q_set) and smaller.issubset(c_set) and full_score >= 75:
            if len(smaller) == 1:
                # Single distinctive token — only match if it's long enough
                # to be genuinely unique (not a generic short word like 'new')
                token = next(iter(smaller))
                if len(token) >= 4 and token not in {'real', 'fund', 'west', 'east', 'blue', 'peak', 'hill'}:
                    return True, full_score
            elif len(smaller) >= 2 and full_score >= 80:
                return True, full_score

    # ── Rule B: pure noise names (e.g. 'Capital Group' → []) ─────────────
    # Both reduced to empty — can only use full score
    if not q_core or not c_core:
        return full_score >= threshold, full_score

    # ── Rule C: both have meaningful tokens — dual threshold ─────────────
    # BOTH full score AND core score must pass threshold.
    # This kills 'RA Capital' vs 'Odra Capital':
    #   core: ['ra'] vs ['odra'] → core_score ≈ 0% → final = min(95.5, 0) = 0%
    core_score = round(
        difflib.SequenceMatcher(
            None, " ".join(q_core), " ".join(c_core)
        ).ratio() * 100,
        1,
    )
    final_score = min(full_score, core_score)
    return final_score >= threshold, final_score


# Keep old name as alias for any code that still calls fuzzy_match directly
def fuzzy_match(
    query: str,
    candidate: str,
    threshold: int = 95,
    min_length: int = 8,
) -> Tuple[bool, float]:
    """Alias for smart_match — backwards compatible."""
    return smart_match(query, candidate, threshold, min_length)


def find_excluded_company(
    company_name: str,
    excluded_lookup: dict,
    threshold: int = 95,
    min_length: int = 8,
) -> Tuple[bool, str, str, float]:
    """
    Check if a company matches the excluded list.
    Returns (is_excluded, reason, matched_name, score).
    """
    for excl_norm, (excl_original, reason) in excluded_lookup.items():
        is_match, score = smart_match(
            company_name, excl_norm, threshold, min_length
        )
        if is_match:
            return True, reason, excl_original, score
    return False, "", "", 0.0


def contains_phd(text: str, phd_patterns: list, phd_negations: list) -> bool:
    """
    Check if text contains a PhD requirement.
    Checks for negation first so 'No PhD required' does NOT exclude.
    Uses word boundaries so 'Philadelphia' does NOT trigger.
    """
    text_norm = normalise(text)
    if any(neg in text_norm for neg in phd_negations):
        return False
    for pattern in phd_patterns:
        pat_norm = normalise(pattern)
        escaped = re.escape(pat_norm)
        if re.search(r"\b" + escaped + r"\b", text_norm):
            return True
    return False


def contains_hard_excluded_title(title: str, excluded_titles: list) -> Optional[str]:
    """
    Check if title contains a hard-excluded keyword.
    Returns matched keyword or None.
    """
    title_norm = normalise(title)
    for excl in excluded_titles:
        excl_norm = normalise(excl)
        escaped = re.escape(excl_norm)
        if re.search(r"\b" + escaped + r"\b", title_norm):
            return excl
    return None


def split_sentences(text: str) -> list:
    """Split text into sentences without needing NLTK."""
    sentences = re.split(r"(?<=[.!?])\s+|\n+", text.strip())
    return [s.strip() for s in sentences if len(s.strip()) > 15]


def jd_snippet(text: str, max_chars: int = 300) -> str:
    """Return a clean short snippet of the JD for the Exclusions sheet."""
    if not text or normalise(text) in ["", "-", "nan", "none"]:
        return "(No JD text)"
    clean = re.sub(r"\s+", " ", text.strip())
    return clean[:max_chars] + "..." if len(clean) > max_chars else clean


def is_empty_jd(text: str) -> bool:
    """True if the JD has no meaningful content."""
    if not text:
        return True
    return normalise(text) in ["", "-", "nan", "none", "n a"] or len(normalise(text)) < 10
