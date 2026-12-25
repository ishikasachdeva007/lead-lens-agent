"""
semantic_engine.py
------------------
Semantic similarity scoring using sentence-transformers.
Free, fully local, no API key needed.
Model downloads once (~80MB) and is cached automatically.
"""

import numpy as np
import logging
from typing import Dict, List, Tuple

logger = logging.getLogger(__name__)

_model = None
_SEMANTIC_AVAILABLE = None  # None = not yet tested, True/False after first check


def _check_semantic_available() -> bool:
    """Test if sentence-transformers is actually working, not just installed."""
    global _SEMANTIC_AVAILABLE
    if _SEMANTIC_AVAILABLE is not None:
        return _SEMANTIC_AVAILABLE
    try:
        from sentence_transformers import SentenceTransformer
        # Quick test embed — if this fails, semantic is not available
        m = SentenceTransformer("all-MiniLM-L6-v2")
        m.encode(["test"], convert_to_numpy=True)
        _SEMANTIC_AVAILABLE = True
        logger.info("✅ Semantic model loaded and working.")
    except Exception as e:
        _SEMANTIC_AVAILABLE = False
        logger.warning(
            f"⚠️ Semantic model unavailable ({e.__class__.__name__}: {str(e)[:80]}). "
            f"Running in keyword-only mode. "
            f"Fix: pip install --upgrade scipy scikit-learn sentence-transformers"
        )
    return _SEMANTIC_AVAILABLE


def get_model():
    global _model
    if _model is None:
        try:
            from sentence_transformers import SentenceTransformer
            logger.info("Loading semantic model (first run downloads ~80MB)...")
            _model = SentenceTransformer("all-MiniLM-L6-v2")
            logger.info("Semantic model ready.")
        except ImportError:
            raise ImportError(
                "\n\nsentence-transformers not installed.\n"
                "Run: pip install sentence-transformers\n"
            ) from None
    return _model


def embed(texts: List[str]) -> np.ndarray:
    """Convert text strings to embedding vectors."""
    return get_model().encode(
        texts,
        convert_to_numpy=True,
        show_progress_bar=False,
        batch_size=32,
    )


def cosine_sim(a: np.ndarray, b: np.ndarray) -> float:
    """Cosine similarity between two vectors (0.0 to 1.0)."""
    na, nb = np.linalg.norm(a), np.linalg.norm(b)
    if na == 0 or nb == 0:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def build_service_vectors(
    service_offerings: Dict[str, str],
    keywords: Dict[str, Dict[str, List[str]]],
) -> Dict[str, np.ndarray]:
    """
    Build one rich embedding vector per service line.
    Returns zero vectors if semantic model is unavailable —
    the pipeline will fall back to keyword-only scoring.
    """
    if not _check_semantic_available():
        logger.warning("Semantic model unavailable — using keyword-only scoring mode.")
        return {sl: np.zeros(384) for sl in service_offerings}

    vectors = {}
    for sl, description in service_offerings.items():
        kws = keywords.get(sl, {}).get("inclusion", [])
        enriched = description + " " + " ".join(kws)
        vectors[sl] = embed([enriched])[0]
    logger.info(f"Service vectors built: {list(vectors.keys())}")
    return vectors


def score_jd_semantically(
    jd_text: str,
    service_vectors: Dict[str, np.ndarray],
) -> Dict[str, float]:
    """
    Score JD against each service line by semantic similarity.
    Falls back to returning 0.5 (neutral) for all service lines
    if sentence-transformers is not working, so keyword scoring
    still drives the final score rather than zeroing everything out.
    """
    if not _check_semantic_available():
        # Return neutral scores so keyword scoring drives the result
        return {sl: 0.50 for sl in service_vectors}

    if not jd_text or len(jd_text.strip()) < 10:
        return {sl: 0.0 for sl in service_vectors}

    jd_vec = embed([jd_text])[0]
    return {sl: round(cosine_sim(jd_vec, vec), 4) for sl, vec in service_vectors.items()}


def check_exclusion_in_context(
    jd_text: str,
    exclusion_keywords: List[str],
    literal_weight: float,
    semantic_weight: float,
    sentence_threshold: float,
    combined_threshold: float,
) -> Tuple[float, List[str]]:
    """
    Context-aware exclusion keyword analysis.
    Returns (total_penalty, triggered_keywords).
    Does NOT hard-exclude — only reduces the score.
    """
    if not jd_text.strip() or not exclusion_keywords:
        return 0.0, []

    from utils import split_sentences
    sentences = split_sentences(jd_text)
    if not sentences:
        return 0.0, []

    primary_signals = [
        "responsible for", "will be responsible", "you will",
        "key responsibilities", "duties include", "your role",
        "primary focus", "manage", "lead", "oversee", "conduct",
        "perform", "execute", "handle", "drive", "own",
        "must have", "required", "experience in", "expertise in",
    ]
    negation_signals = [
        "no ", "not ", "without ", "avoid", "prevent", "mitigate",
        "ensure no", "flag", "so that", "to avoid", "free from",
        "minimise", "minimize", "reduce", "eliminate",
    ]

    try:
        sent_vecs = embed(sentences)
    except Exception:
        sent_vecs = None

    triggered = []
    total_score = 0.0

    for kw in exclusion_keywords:
        kw_lower = kw.lower().strip()
        literal_score = 0.0
        semantic_score = 0.0

        for sent in sentences:
            sent_lower = sent.lower()
            if kw_lower not in sent_lower:
                continue
            negated = any(neg in sent_lower for neg in negation_signals)
            is_primary = any(sig in sent_lower for sig in primary_signals)
            if negated:
                continue
            if is_primary:
                literal_score = 1.0
                break
            else:
                literal_score = max(literal_score, 0.4)

        if sent_vecs is not None and literal_score < 1.0:
            try:
                kw_vec = embed([kw_lower])[0]
                sims = [cosine_sim(sv, kw_vec) for sv in sent_vecs]
                max_idx = int(np.argmax(sims))
                max_sim = sims[max_idx]
                if max_sim >= sentence_threshold:
                    best = sentences[max_idx].lower()
                    if not any(neg in best for neg in negation_signals):
                        semantic_score = max_sim
            except Exception:
                pass

        combined = literal_score * literal_weight + semantic_score * semantic_weight
        if combined >= combined_threshold:
            triggered.append(kw)
            total_score += combined

    return total_score, triggered


def compute_company_type_boost(
    company_name: str,
    jd_text: str,
    high_signals: List[str],
    medium_signals: List[str],
    boost_high: float,
    boost_medium: float,
) -> Tuple[float, str]:
    """Returns (boost_amount, signal_label)."""
    combined = (company_name + " " + jd_text).lower()
    for signal in high_signals:
        if signal in combined:
            return boost_high, f"High-value: '{signal}'"
    for signal in medium_signals:
        if signal in combined:
            return boost_medium, f"Medium-value: '{signal}'"
    return 0.0, "Company type: unknown"
