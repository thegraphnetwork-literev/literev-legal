import json
import logging
import random
import re
import time

from typing import Callable

from django.conf import settings
from openai import OpenAI
from pydantic import BaseModel, field_validator

logger = logging.getLogger("rag_notebook")
logger.setLevel(logging.DEBUG)


_openai_client = OpenAI(api_key=getattr(settings, "OPENAI_API_KEY", ""))


def mm_cache_key(raw_document_id: str, engine: str) -> str:
    return f"classify_doc_{raw_document_id}_{engine}"


SYSTEM_PROMPT = (
    "Tu es juriste. On te fournit des 'chunks' numérotés (CHUNK_i) d'un arrêt. "
    "Classe CHAQUE chunk en exactement UNE catégorie:\n"
    "- Majeure: règle de droit générale/applicable (loi, règlement, jurisprudence, standard, test, compétence, recevabilité).\n"
    "- Mineure: faits/circonstances de l'espèce, application de la règle aux faits, procédure concrète, montants/dates.\n"
    "Contraintes STRICTES:\n"
    '1) Sors UNIQUEMENT un JSON UTF-8 de la forme EXACTE: {"majeure": [...], "mineure": [...]}\n'
    '2) Utilise les clés au SINGULIER: "majeure" et "mineure" (pas de pluriel, pas d\'autres clés).\n'
    '3) Chaque ID CHUNK_i apparaît UNE seule fois: soit dans "majeure", soit dans "mineure".\n'
    "4) N'invente pas d'IDs, n'ajoute aucun commentaire ni méta.\n"
    "Ambigu: choisis la fonction dominante; hésitation -> 'majeure' si une norme/standard clair est énoncé, sinon 'mineure'."
)


def build_user_prompt(chunks: list[str]) -> str:
    n = len(chunks)
    lines = [
        f"Texte à classifier (ne pas modifier le texte). N={n}. "
        f"IDs valides: CHUNK_0 à CHUNK_{n - 1}. "
        f"Tu dois renvoyer exactement {n} IDs au total (majeure + mineure = {n}). "
        "Les SEULES clés autorisées sont «majeure» et «mineure» (singulier). "
        "Chaque ID doit apparaître une seule fois et au format exact «CHUNK_i» (chaîne)."
    ]
    for i, t in enumerate(chunks):
        lines.append(f"\nCHUNK_{i}:\n«{t}»")
    lines.append("\nRéponds UNIQUEMENT par le JSON demandé.")

    return "\n".join(lines)


_CHUNK_RX = re.compile(r"^CHUNK_(\d+)$")


def _ids_to_indices(ids: list[str]) -> list[int]:
    out: list[int] = []
    for cid in ids:
        m = _CHUNK_RX.match(cid)
        if not m:
            raise ValueError(f"ID invalide: {cid!r}")
        out.append(int(m.group(1)))
    return out


def expected_ids(n: int) -> list[str]:
    return [f"CHUNK_{i}" for i in range(n)]


def openai_llm_call(
    system_prompt: str,
    user_prompt: str,
    *,
    model: str = "gpt-4.1-mini",
    temperature: float = 0.0,
    max_tokens: int | None = None,
    json_only: bool = True,
    retries: int = 1,
    base_backoff: float = 0.8,
) -> str:
    """Call OpenAI Chat Completions with optional JSON mode.
    Parameters
    ----------
    system_prompt : str
        System message content.
    user_prompt : str
        User message content.
    model : str, default "gpt-4.1-mini"
        Model name.
    temperature : float, default 0.0
        Sampling temperature.
    max_tokens : int or None, optional
        Max output tokens.
    json_only : bool, default True
        If True, request JSON object format.
    retries : int, default 1
        Retry attempts on error.
    base_backoff : float, default 0.8
        Base backoff for retries.
    Returns
    -------
    str
        Model response text.
    """
    for attempt in range(retries + 1):
        try:
            kwargs: dict = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": temperature,
            }
            if max_tokens is not None:
                kwargs["max_tokens"] = max_tokens
            if json_only:
                kwargs["response_format"] = {"type": "json_object"}
            resp = _openai_client.chat.completions.create(**kwargs)
            return resp.choices[0].message.content or ""
        except Exception as e:
            if attempt >= retries:
                raise
            sleep_s = (
                base_backoff * (2**attempt) * (1 + 0.25 * random.random())
            )
            logger.info(
                f"[LLM] retry {attempt + 1}/{retries} after error: {e} (sleep={sleep_s:.2f}s)",
            )
            time.sleep(sleep_s)

    raise RuntimeError("OpenAI call exhausted retries without a response.")


# ---- helper: normalize plural keys if the model returns them ----
def _dbg_preview(s: str, n: int = 400) -> str:
    if s is None:
        return "None"
    s = str(s)
    return (s[:n] + " …[truncated]… " + s[-n:]) if len(s) > 2 * n else s


def _fix_mojibake(s: str) -> str:
    """Best-effort encoding repair."""
    rep = {
        # RIGHT SINGLE QUOTATION MARK
        "\u00e2\u0080\u0099": "\u2019",
        # EN DASH
        "\u00e2\u0080\u0093": "\u2013",
        # EM DASH
        "\u00e2\u0080\u0094": "\u2014",
        # LEFT DOUBLE QUOTATION MARK
        "\u00e2\u0080\u009c": "\u201c",
        # RIGHT DOUBLE QUOTATION MARK
        "\u00e2\u0080\u009d": "\u201d",
        # Latin-1 decoded UTF-8 sequences for French letters
        "\u00c3\u00a9": "\u00e9",  # e acute
        "\u00c3\u00a8": "\u00e8",  # e grave
        "\u00c3\u00aa": "\u00ea",  # e circumflex
        "\u00c3\u00ab": "\u00eb",  # e diaeresis
        "\u00c3": "\u00e0",  # a grave (common collapsed form)
        "\u00c3\u00a2": "\u00e2",  # a circumflex
        "\u00c3\u00a7": "\u00e7",  # c cedilla
        "\u00c3\u00ae": "\u00ee",  # i circumflex
        "\u00c3\u00b4": "\u00f4",  # o circumflex
        "\u00c3\u00bb": "\u00fb",  # u circumflex
        "\u00c3\u00bc": "\u00fc",  # u diaeresis
        "\u00c3\u00b6": "\u00f6",  # o diaeresis
    }
    for k, v in rep.items():
        s = s.replace(k, v)
    return s


def normalize_text(raw: str) -> str:
    """Clean and merge fragmented lines before sentence chunking."""
    s = raw or ""
    s = (
        s.replace("\\'", "'")
        .replace('\\"', '"')
        .replace("\\n", "\n")
        .replace("\\t", "\t")
    )
    s = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), s)
    s = _fix_mojibake(s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"[ \t]*\n[ \t]*", "\n", s).strip()

    lines = s.splitlines()
    merged: list[str] = []
    # Accept ASCII ), ", right guillemet, right single quote (via escapes)
    terminal_rx = re.compile(r'[.!?:;)"\u00BB\u2019]\s*$')

    for line in lines:
        if merged and not terminal_rx.search(merged[-1]):
            merged[-1] = f"{merged[-1]} {line.strip()}"
        else:
            merged.append(line.strip())

    s = " ".join(merged)
    s = re.sub(r"\s{2,}", " ", s).strip()
    return s


def _get_sentences(text):
    abreviaciones_legales = [
        "art",
        "Art",
        "al",
        "alinéa",
        "par",
        "§",
        "M",
        "Mme",
        "Mlle",
        "Dr",
        "Pr",
        "Av",
        "Not",
        "Mgr",
        "Me",
        "St",
        "etc",
        "cf",
        "ex",
        "i.e",
        "e.g",
        "op.cit",
        "loc.cit",
        "c.c",
        "c.p",
        "c.trav",
        "c.comm",
        "c.consom",
        "c.pen",
        "C.deC",
        "C.fam",
        "No",
        "n°",
        "vol",
        "fig",
        "p",
        "pp",
        "éd",
    ]

    PLACEHOLDER = "\ue000"

    escaped_abbrs = [re.escape(a) for a in abreviaciones_legales]
    abbr_regex = re.compile(
        r"\b(?:" + "|".join(escaped_abbrs) + r")\.", flags=re.UNICODE
    )

    enum_multilevel_trailing = re.compile(r"\b(\d+(?:\.\d+)+)\.(?=\s|$)")
    enum_single_trailing = re.compile(r"\b(\d+)\.(?=\s+[A-ZÀ-ÖØ-Ý])")
    decimal_or_internal = re.compile(r"(?<=\d)\.(?=\d)")

    def protect(text: str) -> str:
        text = abbr_regex.sub(lambda m: m.group(0)[:-1] + PLACEHOLDER, text)
        text = enum_multilevel_trailing.sub(
            lambda m: m.group(1) + PLACEHOLDER, text
        )
        text = enum_single_trailing.sub(
            lambda m: m.group(1) + PLACEHOLDER, text
        )
        text = decimal_or_internal.sub(PLACEHOLDER, text)
        return text

    def unprotect(text: str) -> str:
        return text.replace(PLACEHOLDER, ".")

    proteted_text = protect(text)

    pattern = r"(?<=[.?!])\s+(?=[A-ZÀ-ÖØ-Ý])|\n+"
    regex_sentences = [
        unprotect(s.strip())
        for s in re.split(pattern, proteted_text.strip())
        if s.strip()
    ]

    return regex_sentences


class Classification(BaseModel):
    majeure: list[str]
    mineure: list[str]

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


def materialize_classification(
    result: Classification, chunks: list[str], order: str = "document"
) -> tuple[list[str], list[str]]:
    maj_idx = _ids_to_indices(result.majeure)
    min_idx = _ids_to_indices(result.mineure)
    if order == "document":
        maj_idx.sort()
        min_idx.sort()
    elif order != "model":
        raise ValueError("order must be 'document' or 'model'")
    n = len(chunks)
    for i in maj_idx + min_idx:
        if not (0 <= i < n):
            raise IndexError(f"Index hors limites: {i} (0..{n - 1})")
    return [chunks[i] for i in maj_idx], [chunks[i] for i in min_idx]


def _normalize_classif_payload(n: int, data: dict) -> dict:
    # 1) normalize keys (singular, lowercase)
    key_map = {
        "majeures": "majeure",
        "maj": "majeure",
        "majors": "majeure",
        "mineures": "mineure",
        "min": "mineure",
        "minors": "mineure",
    }
    fixed = {}
    for k, v in data.items():
        kk = key_map.get(k.strip().lower(), k.strip().lower())
        fixed[kk] = v

    # 2) coerce items to proper "CHUNK_i" strings
    def coerce(arr):
        out = []
        for x in arr or []:
            if isinstance(x, int) or (isinstance(x, str) and x.isdigit()):
                x = f"CHUNK_{int(x)}"  # bare numbers → CHUNK_i
            elif (
                isinstance(x, str)
                and not x.startswith("CHUNK_")
                and x.replace("CHUNK", "").strip().isdigit()
            ):
                # handles 'chunk 12' or 'Chunk_12' weirdness
                x = "CHUNK_" + re.sub(r"\D+", "", x)
            out.append(str(x))
        return out

    if "majeure" in fixed:
        fixed["majeure"] = coerce(fixed["majeure"])
    if "mineure" in fixed:
        fixed["mineure"] = coerce(fixed["mineure"])
    return fixed


def classify_chunks_llm(
    chunks: list[str],
    llm_call: Callable[[str, str], str],
) -> Classification:
    """Single-shot classification with set-based validation and fixes.
    Policy
    ------
    - Unknown IDs: drop (log).
    - Overlap: keep only in mineure (remove from majeure).
    - Missing: append to mineure (log).
    Parameters
    ----------
    chunks : list[str]
        Chunk texts.
    llm_call : Callable[[str, str], str]
        LLM calling function (system, user) -> str.
    Returns
    -------
    Classification
        Cleaned classification result.
    """
    sys_p = SYSTEM_PROMPT
    usr_p = build_user_prompt(chunks)

    logger.info(
        f"[MM] classify_chunks_llm: n_chunks={len(chunks)}, approx_chars={sum(len(c) for c in chunks)}"
    )
    logger.info(f"[MM] attempt 1/1 — sending prompt with {len(chunks)} CHUNKs")

    raw = llm_call(sys_p, usr_p) or ""
    raw = raw.strip()

    logger.info(f"[MM] attempt 1 — raw_len={len(raw)}")
    logger.info(f"[MM] attempt 1 — raw_head_tail={_dbg_preview(raw, 500)}")

    m = re.search(r"\{[\s\S]*\}\s*$", raw)
    body = m.group(0) if m else raw
    if not m:
        logger.info(
            "[MM] attempt 1 — no trailing JSON braces found; using full raw"
        )

    try:
        data = json.loads(body)
    except Exception as e:
        logger.info(f"[MM][PARSE] attempt 1 — exception={e!r}")
        logger.info(
            f"[MM][PARSE] attempt 1 — body_head_tail={_dbg_preview(body, 500)}"
        )
        raise ValueError(f"Invalid classification JSON: {e}")

    data = _normalize_classif_payload(len(chunks), data)
    logger.info(
        f"[MM] attempt 1 — parsed JSON keys={sorted(list(data.keys()))}",
    )

    if ("majeures" in data) or ("mineures" in data):
        logger.info(
            f"[MM][WARN] plural keys detected (expected 'majeure'/'mineure'): {sorted(list(data.keys()))}",
            sorted(list(data.keys())),
        )

    maj_raw = set(dict.fromkeys((data.get("majeure") or [])))
    min_raw = set(dict.fromkeys((data.get("mineure") or [])))

    expected = set(expected_ids(len(chunks)))
    got = maj_raw | min_raw

    unknown = got - expected
    missing = expected - got
    overlap = maj_raw & min_raw

    if unknown:
        logger.info(
            f"[MM][VALIDATOR] unknown={len(unknown)} sample={list(unknown)[:10]}",
        )
        maj_raw -= unknown
        min_raw -= unknown

    if overlap:
        logger.info(
            f"[MM][VALIDATOR] both={len(overlap)} sample={list(overlap)[:10]}",
        )
        maj_raw -= overlap
        min_raw |= overlap

    if missing:
        logger.info(
            f"[MM][VALIDATOR] missing={len(missing)} sample={list(missing)[:10]}",
        )
        min_raw |= missing

    logger.info(
        f"[MM] VALID (set-policy). majeure={len(maj_raw)} mineure={len(min_raw)}",
    )
    return Classification(majeure=list(maj_raw), mineure=list(min_raw))
