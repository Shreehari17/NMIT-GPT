"""
Answer questions from circulars stored in unified_embeddings (source_type='circular').

1. Embed the question, vector-search circular chunks (RPC match_circulars).
2. Pick the best 1-2 circulars, then reload ALL their chunks in order, so the LLM sees the
   whole circular (e.g. General + Girls + Boys sections), not just the closest fragment.
3. Ask the LLM to answer strictly from that text.
"""
import os
from datetime import datetime

from .db import get_supabase_client
from .embedder import embed_query
from .llm_interface import client as answer_client, MODEL

MIN_SIM_FORCED = float(os.getenv("CIRCULAR_MIN_SIMILARITY", "0.25"))          # parser said "circular"
MIN_SIM_GENERAL = float(os.getenv("CIRCULAR_GENERAL_MIN_SIMILARITY", "0.40"))  # parser said "general"
CHUNK_CANDIDATES = 12
MAX_CIRCULARS = 2
SECOND_CIRCULAR_MARGIN = 0.08
MAX_CHARS_PER_CIRCULAR = 6000
NOT_FOUND = "NOT_IN_CIRCULARS"


def _search_text(query: str, chat_history: list) -> str:
    """Short follow-ups ("what about boys?") borrow the previous user question for retrieval."""
    if chat_history and len(query.split()) <= 6:
        for m in reversed(chat_history):
            if m.get("role") == "user" and m.get("content") != query:
                return f"{m['content'][:200]} {query}"
    return query


def _readable(iso):
    try:
        return datetime.strptime(iso, "%Y-%m-%d").strftime("%d %B %Y").lstrip("0")
    except (TypeError, ValueError):
        return ""



def find_circulars(query: str, chat_history: list = None, min_sim: float = MIN_SIM_FORCED) -> list:
    supabase = get_supabase_client()
    search_text = _search_text(query, chat_history or [])

    # Lightweight deployment: use Supabase keyword search instead of embeddings.
    if os.getenv("LITE_MODE", "false").lower() == "true":
        import re

        stopwords = {
            "the", "is", "are", "a", "an", "of", "for", "to", "in",
            "on", "at", "do", "does", "can", "could", "what", "where",
            "when", "how", "many", "much", "any", "there", "we",
            "students", "student", "college", "nmit"
        }

        terms = [
            word for word in re.findall(r"[a-zA-Z0-9]+", search_text.lower())
            if len(word) >= 3 and word not in stopwords
        ]

        # Small domain-specific expansions improve keyword recall.
        expansions = {
            "timings": ["timing", "hours", "opening"],
            "timing": ["timings", "hours", "opening"],
            "library": ["librarian"],
            "medical": ["health", "clinic", "first aid"],
            "facilities": ["facility", "infrastructure"],
            "facility": ["facilities", "infrastructure"],
            "attendance": ["shortage", "condonation"],
            "backlog": ["arrear", "supplementary"],
        }

        search_terms = list(dict.fromkeys(
            terms + [
                synonym
                for term in terms
                for synonym in expansions.get(term, [])
            ]
        ))

        matches = {}

        for term in search_terms[:8]:
            result = (
                supabase.table("unified_embeddings")
                .select("source_id, chunk_type, chunk_index, raw_text, metadata")
                .eq("source_type", "circular")
                .ilike("raw_text", f"%{term}%")
                .limit(100)
                .execute()
            )

            for row in result.data or []:
                cid = row.get("source_id")
                if not cid:
                    continue

                entry = matches.setdefault(cid, {"score": 0, "rows": {}})
                entry["score"] += 1
                entry["rows"][row.get("chunk_index")] = row

        ranked = sorted(
            matches.items(),
            key=lambda item: item[1]["score"],
            reverse=True
        )[:MAX_CIRCULARS]

        docs = []

        for cid, result in ranked:
            chunks = sorted(
                result["rows"].values(),
                key=lambda row: row.get("chunk_index") or 0
            )

            if not chunks:
                continue

            meta = chunks[0].get("metadata") or {}
            sections = []

            for row in chunks:
                if str(row.get("chunk_type", "")).startswith("00_"):
                    continue

                raw_text = row.get("raw_text") or ""
                body = raw_text.split("\n", 1)[1] if "\n" in raw_text else raw_text
                section = (row.get("metadata") or {}).get("section", "Section")
                sections.append(f"[{section}]\n{body}")

            docs.append({
                "circular_id": cid,
                "similarity": result["score"] / max(len(search_terms), 1),
                "meta": meta,
                "body": "\n\n".join(sections),
            })

        print("CIRCULAR KEYWORD RESULTS:", [
            (doc["circular_id"], doc["similarity"]) for doc in docs
        ])

        return docs

    # Normal deployment: preserve existing vector retrieval.
    emb = embed_query(search_text)
    hits = supabase.rpc(
        "match_circulars",
        {"query_embedding": emb, "match_count": CHUNK_CANDIDATES}
    ).execute().data or []

    if not hits:
        return []

    best = {}
    for hit in hits:
        best[hit["source_id"]] = max(
            best.get(hit["source_id"], 0.0),
            hit.get("similarity") or 0.0
        )

    ranked = sorted(best.items(), key=lambda item: -item[1])
    print("CIRCULAR SIMILARITY:", ranked[:3])

    top_sim = ranked[0][1]
    if top_sim < min_sim:
        return []

    ranked = [
        (cid, score)
        for cid, score in ranked
        if score >= top_sim - SECOND_CIRCULAR_MARGIN
    ][:MAX_CIRCULARS]

    ids = [cid for cid, _ in ranked]

    rows = (
        supabase.table("unified_embeddings")
        .select("source_id, chunk_type, chunk_index, raw_text, metadata")
        .eq("source_type", "circular")
        .in_("source_id", ids)
        .order("chunk_index")
        .execute()
        .data
    )

    docs = []
    for cid, sim in ranked:
        chunks = sorted(
            [row for row in rows if row["source_id"] == cid],
            key=lambda row: row["chunk_index"]
        )

        if not chunks:
            continue

        meta = chunks[0].get("metadata") or {}
        sections = []

        for row in chunks:
            if str(row["chunk_type"]).startswith("00_"):
                continue

            raw_text = row["raw_text"]
            body = raw_text.split("\n", 1)[1] if "\n" in raw_text else raw_text
            sections.append(
                f"[{(row.get('metadata') or {}).get('section', 'Section')}]\n{body}"
            )

        docs.append({
            "circular_id": cid,
            "similarity": sim,
            "meta": meta,
            "body": "\n\n".join(sections)
        })

    return docs



def _build_context(docs: list) -> str:
    parts = []
    for i, d in enumerate(docs, 1):
        m = d["meta"]
        body = d["body"][:MAX_CHARS_PER_CIRCULAR]
        parts.append(
            f"=== CIRCULAR {i} ===\n"
            f"Title: {m.get('title', '')}\n"
            f"Number: {m.get('circular_no') or 'n/a'}\n"
            f"Date: {_readable(m.get('circular_date')) or 'n/a'}\n"
            f"Issued by: {m.get('issued_by') or 'n/a'}\n"
            f"Applies to: {m.get('applies_to') or 'n/a'}\n"
            f"Text:\n{body}"
        )
    return "\n\n".join(parts)


SYSTEM_PROMPT = """You are NMIT-GPT, the assistant of Nitte Meenakshi Institute of Technology (NMIT).
Answer the student's question using ONLY the circulars provided. Today's date is {today}.

Rules:
- Use only what the circular text says. Never add rules, exceptions or advice that are not written there.
- Keep every number, length, time, date and amount exactly as written.
- If the question is about one group (girls, boys, faculty, hostellers...), give that group's rules AND any
  rules that apply to everyone (e.g. a "General Guidelines" section). Do not mix in the other group's rules.
- If the question is broad ("what is the dress code"), cover every group in the circular.
- If two circulars conflict, follow the one with the later date and say which one.
- Be concise: a short list for rules, one sentence for a simple fact.
- Finish with one line: "Source: <title>, Circular No. <number>, dated <date>" (skip parts that are n/a).
- If the circulars do not contain the answer, reply with exactly: NOT_IN_CIRCULARS"""


def answer_from_circulars(query: str, chat_history: list = None, force: bool = False):
    """Returns the answer dict, or None when the question is not about a circular
    (so the caller can fall back to the normal pipeline). force=True means the parser
    already decided it's a circular question, so a 'not found' message is returned instead of None."""
    chat_history = chat_history or []
    docs = find_circulars(query, chat_history, MIN_SIM_FORCED if force else MIN_SIM_GENERAL)
    not_found = {
        "query": query,
        "answer": "I couldn't find anything about that in the circulars uploaded so far.",
        "chunks_used": [],
    }
    if not docs:
        return not_found if force else None

    messages = [{"role": "system", "content": SYSTEM_PROMPT.format(today=datetime.now().strftime("%A, %d %B %Y"))}]
    messages += [{"role": m["role"], "content": m["content"][:500]} for m in chat_history[-4:]]
    messages.append({"role": "user", "content": f"[Circulars]\n{_build_context(docs)}\n\n[Question]\n{query}"})

    resp = answer_client.chat.completions.create(model=MODEL, max_tokens=900, temperature=0, messages=messages)
    answer = (resp.choices[0].message.content or "").strip()

    if NOT_FOUND in answer:
        return not_found if force else None

    return {
        "query": query,
        "answer": answer,
        "chunks_used": [
            {"content": d["body"], "metadata": d["meta"], "similarity": d["similarity"]} for d in docs
        ],
    }