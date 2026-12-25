"""
skill_extractor.py
------------------
Keyword scoring and hard skill extraction.
"""

import re
import json
import logging
from typing import Dict, List, Tuple

logger = logging.getLogger(__name__)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower().strip())


def _contains(haystack: str, needle: str) -> bool:
    if needle in haystack:
        return True
    words = [w for w in needle.split() if len(w) > 3]
    return bool(words) and all(w in haystack for w in words)


def score_keywords(
    jd_text: str,
    inclusion_keywords: List[str],
) -> Tuple[float, List[str]]:
    """
    Match inclusion keywords against JD.
    Returns (score 0-1, matched keywords list).
    """
    if not jd_text.strip() or not inclusion_keywords:
        return 0.0, []

    jd_norm = _norm(jd_text)
    matched = []
    seen = set()

    for kw in inclusion_keywords:
        kw_norm = _norm(kw)
        if _contains(jd_norm, kw_norm):
            if kw_norm not in seen:
                seen.add(kw_norm)
                matched.append(kw.strip())

    score = len(matched) / len(inclusion_keywords) if inclusion_keywords else 0.0
    return round(score, 4), matched


def extract_hard_skills(
    jd_text: str,
    keywords_by_sl: Dict[str, Dict[str, List[str]]],
    is_short_jd: bool = False,
) -> Dict[str, List[str]]:
    """
    Extract hard skills per service line.

    KEY FIX: Most JDs in this dataset are company descriptions, not
    detailed job specs. They don't contain words like 'required' or
    'must have'. So we use a two-path approach:

    Path A — JD has requirement signal words:
    Keyword must appear near a requirement signal to count as hard skill.

    Path B — JD has NO requirement signal words (company description style):
    ANY matched keyword counts as a hard skill.
    Logic: if the company is hiring for a role and the keyword appears
    in their description, it implies the skill is relevant to the work.

    This prevents the false negative where 14 keywords match but
    0 skills are extracted because no 'required' language exists.
    """
    if not jd_text.strip():
        return {}

    jd_norm = _norm(jd_text)

    requirement_signals = [
        "required", "must have", "must possess", "strong", "proficient",
        "expertise", "experience with", "experience in", "proven",
        "advanced", "skilled in", "knowledge of", "background in",
        "ability to", "hands-on", "working knowledge", "familiar with",
        "demonstrated", "solid", "fluency", "minimum", "qualification",
        "you will", "you'll", "responsible for", "duties include",
    ]

    # Check if JD has ANY requirement signal words
    jd_has_req_signals = any(sig in jd_norm for sig in requirement_signals)

    # For short JDs OR JDs with no requirement signals — any match counts
    permissive_mode = is_short_jd or not jd_has_req_signals

    lines = [l.strip() for l in jd_text.split("\n") if l.strip()]
    result = {}

    for sl in ["RIS", "CFO", "DIG", "PSS"]:
        inc_kws = keywords_by_sl.get(sl, {}).get("inclusion", [])
        sl_skills = []
        seen = set()

        for kw in inc_kws:
            kw_norm = _norm(kw)
            if not _contains(jd_norm, kw_norm):
                continue

            # Permissive mode — any keyword match is a hard skill
            if permissive_mode:
                if kw_norm not in seen:
                    seen.add(kw_norm)
                    sl_skills.append(kw.strip())
                continue

            # Strict mode — keyword must appear in requirement context
            in_req_context = False
            for line in lines:
                ln = _norm(line)
                if not _contains(ln, kw_norm):
                    continue
                if (
                    line.startswith(("-", "•", "*", "·", "–", "○"))
                    or any(sig in ln for sig in requirement_signals)
                    or len(line.split()) <= 6
                ):
                    in_req_context = True
                    break

            if in_req_context and kw_norm not in seen:
                seen.add(kw_norm)
                sl_skills.append(kw.strip())

        if sl_skills:
            result[sl] = sl_skills

    return result


def count_hard_skills(skills_dict: Dict[str, List[str]]) -> int:
    seen = set()
    for skills in skills_dict.values():
        for s in skills:
            seen.add(_norm(s))
    return len(seen)


def skills_to_json(skills_dict: Dict[str, List[str]]) -> str:
    return json.dumps(skills_dict, ensure_ascii=False) if skills_dict else "{}"


def key_skills_flat(skills_dict: Dict[str, List[str]]) -> str:
    """Flat comma-separated list for the KeySkillsExtracted column."""
    all_skills = []
    for sl_skills in skills_dict.values():
        all_skills.extend(sl_skills)
    return ", ".join(all_skills) if all_skills else ""


def keywords_flat(matched_by_sl: Dict[str, List[str]]) -> str:
    all_kws = []
    for kws in matched_by_sl.values():
        all_kws.extend(kws)
    return ", ".join(all_kws) if all_kws else ""


def best_service_line(scores: Dict[str, float]) -> str:
    if not scores:
        return "N/A"
    return max(scores, key=scores.get)


def score_seniority(title: str, lvl5: list, lvl3: list, lvl2: list) -> int:
    t = _norm(title)
    for kw in lvl5:
        if re.search(r"\b" + re.escape(_norm(kw)) + r"\b", t):
            return 5
    for kw in lvl3:
        if re.search(r"\b" + re.escape(_norm(kw)) + r"\b", t):
            return 3
    for kw in lvl2:
        if re.search(r"\b" + re.escape(_norm(kw)) + r"\b", t):
            return 2
    return 1


def infer_pain_point(jd_text: str, best_sl: str) -> str:
    jd = jd_text.lower()
    patterns = [
        (["dcf", "lbo", "valuation", "financial model"],
         "Need for advanced financial modeling and valuation expertise"),
        (["portfolio", "monitoring", "performance", "irr", "moic"],
         "Optimizing portfolio monitoring and performance tracking"),
        (["fundraising", "investor relations", "lp", "capital raise"],
         "Supporting fundraising and investor relations"),
        (["due diligence", "m&a", "acquisition", "deal"],
         "Executing M&A due diligence and deal support"),
        (["accounting", "reconciliation", "month-end", "close"],
         "Streamlining accounting and financial close processes"),
        (["budget", "forecast", "fp&a", "variance"],
         "Improving budgeting, forecasting and FP&A capabilities"),
        (["data", "analytics", "dashboard", "sql", "bi"],
         "Building data infrastructure and analytics capabilities"),
        (["crm", "pitchbook", "capital iq", "preqin", "bloomberg"],
         "Managing deal pipeline and research data tools"),
    ]
    for keywords, pain in patterns:
        if any(kw in jd for kw in keywords):
            return pain
    return {
        "RIS": "Research and investment analysis support needed",
        "CFO": "Accounting and financial reporting gap",
        "DIG": "Data engineering and analytics capability gap",
        "PSS": "Backend data management support needed",
    }.get(best_sl, "Strategic operational gap identified")


def estimate_urgency(jd_text: str) -> int:
    jd = jd_text.lower()
    if any(p in jd for p in ["immediately", "urgent", "asap", "critical"]):
        return 5
    if any(p in jd for p in ["actively", "currently seeking", "now hiring"]):
        return 3
    return 2
