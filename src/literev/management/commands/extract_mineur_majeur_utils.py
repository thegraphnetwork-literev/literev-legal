from pydantic import BaseModel, field_validator
from typing import List



def _fix_mojibake(s: str) -> str:
    rep = {
        "â":"’","â":"–","â":"—","â":"“","â":"”",
        "Ã©":"é","Ã¨":"è","Ãª":"ê","Ã«":"ë","Ã":"à","Ã¢":"â",
        "Ã§":"ç","Ã®":"î","Ã´":"ô","Ã»":"û","Ã¼":"ü","Ã¶":"ö"  # noqa: RUF001
    }
    
    for k, v in rep.items():
        s = s.replace(k, v)
    return s


def normalize_text(raw: str) -> str:
    """
    Cleans and merges fragmented lines before sentence chunking.
    """
    s = raw or ""

    # --- Unescape escaped sequences ---
    s = (
        s.replace("\\'", "'")
         .replace('\\"', '"')
         .replace("\\n", "\n")
         .replace("\\t", "\t")
    )
    s = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), s)

    # --- Fix encoding mojibake ---
    # s = _ftfy(s)
    s = _fix_mojibake(s)

    # --- Normalize spacing ---
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"[ \t]*\n[ \t]*", "\n", s).strip()
    

    # --- Merge broken lines (core fix) ---
    # If a line does NOT end with punctuation or quote, merge with next line
    lines = s.splitlines()
    merged = []
    for line in lines:
        if merged and not re.search(r'[.!?:;)"»’]\s*$', merged[-1]):
            # previous line didn't end cleanly → join
            merged[-1] = f"{merged[-1]} {line.strip()}"
        else:
            merged.append(line.strip())
    s = " ".join(merged)

    # --- Final cleanup ---
    s = re.sub(r"\s{2,}", " ", s).strip()
    return s


def _get_sentences(texto):
    abreviaciones_legales = [
        "art", "Art", "al", "alinéa", "par", "§",
        "M", "Mme", "Mlle", "Dr", "Pr", "Av", "Not", "Mgr", "Me", "St",
        "etc", "cf", "ex", "i.e", "e.g", "op.cit", "loc.cit",
        "c.c", "c.p", "c.trav", "c.comm", "c.consom", "c.pen", "C.deC", "C.fam",
        "No", "n°", "vol", "fig", "p", "pp", "éd"
    ]

    PLACEHOLDER = "\ue000"

    escaped_abbrs = [re.escape(a) for a in abreviaciones_legales]
    abbr_regex = re.compile(r'\b(?:' + '|'.join(escaped_abbrs) + r')\.', flags=re.UNICODE)

    enum_multilevel_trailing = re.compile(r'\b(\d+(?:\.\d+)+)\.(?=\s|$)')
    enum_single_trailing = re.compile(r'\b(\d+)\.(?=\s+[A-ZÀ-ÖØ-Ý])')
    decimal_or_internal = re.compile(r'(?<=\d)\.(?=\d)')

    def protect(text: str) -> str:
        text = abbr_regex.sub(lambda m: m.group(0)[:-1] + PLACEHOLDER, text)
        text = enum_multilevel_trailing.sub(lambda m: m.group(1) + PLACEHOLDER, text)
        text = enum_single_trailing.sub(lambda m: m.group(1) + PLACEHOLDER, text)
        text = decimal_or_internal.sub(PLACEHOLDER, text)
        return text

    def unprotect(text: str) -> str:
        return text.replace(PLACEHOLDER, '.')

    texto_protegido = protect(texto)

    pattern = r'(?<=[.?!])\s+(?=[A-ZÀ-ÖØ-Ý])|\n+'
    regex_sentences = [unprotect(s.strip()) for s in re.split(pattern, texto_protegido.strip()) if s.strip()]

    return regex_sentences


class Classification(BaseModel):
    majeure: List[str]
    mineure: List[str]

    @field_validator("majeure", "mineure", mode="before")
    def _dedup(cls, v):
        if not isinstance(v, list):
            raise TypeError("Expected a list of chunk IDs.")
        seen = set()
        cleaned = []
        for item in v:
            if not isinstance(item, str) or not item.startswith("CHUNK_"):
                raise ValueError(f"Invalid chunk ID format: {item}")
            if item not in seen:
                seen.add(item)
                cleaned.append(item)
        return cleaned


def classify_chunks_llm(chunks: List[str], llm_call: Callable[[str, str], str]) -> Classification:
    """
    Single-shot classifier:
      - No retries.
      - Unknown IDs are dropped (logged).
      - Overlaps are resolved to MINEURE (removed from MAJEURE).
      - Missing IDs are appended to MINEURE (logged).
    """
    sys_p = SYSTEM_PROMPT
    usr_p = build_user_prompt(chunks)
    schema = Classification.model_json_schema()

    # Wrapper to pass the schema when available
    def _call(u: str) -> str:
        return openai_llm_call(
            sys_p, u,
            json_only=False,                 # accept raw, then extract JSON tail
            max_tokens=32768,
            model="gpt-4.1-mini",
            response_format_schema=schema    # structured-output hint
        )

    logger.debug(
        "[MM] classify_chunks_llm: n_chunks=%d, approx_chars=%d",
        len(chunks), sum(len(c) for c in chunks)
    )
    logger.debug("[MM] attempt 1/1 — sending prompt with %d CHUNKs", len(chunks))

    # ---- Single LLM call
    raw = _call(usr_p) if 'response_format_schema' in openai_llm_call.__code__.co_varnames else llm_call(sys_p, usr_p)
    raw = (raw or "").strip()

    logger.debug("[MM] attempt 1 — raw_len=%d", len(raw))
    logger.debug("[MM] attempt 1 — raw_head_tail=%s", _dbg_preview(raw, 500))

    # Extract JSON from tail if the model added any prose
    m = re.search(r"\{[\s\S]*\}\s*$", raw)
    body = m.group(0) if m else raw
    if not m:
        logger.debug("[MM] attempt 1 — no trailing JSON braces found; using full raw")

    # ---- Parse & normalize
    try:
        data = json.loads(body)
    except Exception as e:
        logger.debug("[MM][PARSE] attempt 1 — exception=%s", repr(e))
        logger.debug("[MM][PARSE] attempt 1 — body_head_tail=%s", _dbg_preview(body, 500))
        raise ValueError(f"Classification JSON invalide: {e}")

    data = _normalize_classif_payload(len(chunks), data)
    logger.debug("[MM] attempt 1 — parsed JSON keys=%s", sorted(list(data.keys())))

    # Soft warning for plural keys (kept for observability)
    if ("majeures" in data) or ("mineures" in data):
        logger.debug("[MM][WARN] attempt 1 — plural keys detected (expected 'majeure'/'mineure'): %s",
                     sorted(list(data.keys())))

    maj_raw = set(dict.fromkeys((data.get("majeure") or [])))
    min_raw = set(dict.fromkeys((data.get("mineure") or [])))
    
    expected = set(expected_ids(len(chunks)))
    got = maj_raw | min_raw
    
    unknown = got - expected
    missing = expected - got
    overlap = maj_raw & min_raw
    
    if unknown:
        logger.debug("[MM][VALIDATOR] unknown=%d sample=%s",
                     len(unknown), list(unknown)[:10])
        maj_raw -= unknown
        min_raw -= unknown
    
    if overlap:
        logger.debug("[MM][VALIDATOR] both=%d sample=%s",
                     len(overlap), list(overlap)[:10])
        maj_raw -= overlap
        min_raw |= overlap  # ensure included
    
    if missing:
        logger.debug("[MM][VALIDATOR] missing=%d sample=%s",
                     len(missing), list(missing)[:10])
        min_raw |= missing
    
    logger.debug("[MM] VALID (set-policy). majeure=%d mineure=%d",
                 len(maj_raw), len(min_raw))
    
    return Classification(majeure=list(maj_raw), mineure=list(min_raw))