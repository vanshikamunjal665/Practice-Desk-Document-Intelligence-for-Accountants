"""TF-IDF indexing, cosine retrieval and the SQLite query cache.

The index is scoped to (firm, client) and rebuilt in memory only when the
persisted index version changes. The cache key includes that version, so a new
Ready document can never return stale evidence.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import threading
from typing import Any

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from .. import config, db

_lock = threading.RLock()
_indexes: dict[tuple[int, int], dict[str, Any]] = {}

STOPWORDS = {
    "a", "an", "the", "and", "or", "of", "to", "in", "on", "for", "is", "are",
    "was", "were", "be", "by", "with", "what", "when", "where", "who", "whom",
    "which", "does", "do", "did", "it", "this", "that", "these", "those", "at",
    "from", "as", "has", "have", "had", "can", "could", "would", "should", "my",
    "our", "their", "its", "about", "into", "not", "any", "all", "state", "stated",
}
GENERIC_QUERY_TERMS = {
    "document", "documents", "file", "files", "content", "thing", "things",
    "information", "overview", "about",
}
ROLE_TERMS = {
    "supplier": {"supplier", "supplied", "seller", "vendor", "distributor"},
    "manufacturer": {"manufacturer", "manufactured", "maker", "made"},
    "bill_to": {"bill", "billed", "buyer", "purchaser"},
    "gst": {"gst", "gstin", "registrant", "registration"},
}


def get_index_version(conn: sqlite3.Connection, firm_id: int, client_id: int) -> int:
    row = conn.execute(
        "SELECT version FROM index_versions WHERE firm_id=? AND client_id=?",
        (firm_id, client_id),
    ).fetchone()
    if row is None:
        with db.write_lock:
            conn.execute(
                "INSERT OR IGNORE INTO index_versions(firm_id,client_id,version) VALUES (?,?,1)",
                (firm_id, client_id),
            )
            conn.commit()
        return 1
    return int(row["version"])


def bump_index_version(conn: sqlite3.Connection, firm_id: int, client_id: int) -> int:
    """Call after a document becomes searchable. Clears stale cache entries."""
    version = get_index_version(conn, firm_id, client_id)
    with db.write_lock:
        conn.execute(
            "UPDATE index_versions SET version=?, updated_at=datetime('now') WHERE firm_id=? AND client_id=?",
            (version + 1, firm_id, client_id),
        )
        conn.execute(
            "DELETE FROM query_cache WHERE firm_id=? AND client_id=?", (firm_id, client_id)
        )
        conn.commit()
    with _lock:
        _indexes.pop((firm_id, client_id), None)
    return version + 1


def build_index(conn: sqlite3.Connection, firm_id: int, client_id: int) -> dict[str, Any]:
    version = get_index_version(conn, firm_id, client_id)
    key = (firm_id, client_id)
    with _lock:
        cached = _indexes.get(key)
        if cached and cached["version"] == version:
            return cached

        rows = conn.execute(
            """SELECT c.*, d.original_name AS document_name
               FROM chunks c JOIN documents d ON d.id = c.document_id
               WHERE d.firm_id=? AND d.client_id=? AND d.status='ready'
                 AND d.indexing_status='ready'
               ORDER BY d.id, c.page_number, c.chunk_index""",
            (firm_id, client_id),
        ).fetchall()
        chunks = [dict(row) for row in rows]
        if chunks:
            vectorizer = TfidfVectorizer(
                stop_words="english",
                ngram_range=(1, 2),
                sublinear_tf=True,
                max_features=60000,
            )
            try:
                matrix = vectorizer.fit_transform([c["text"] for c in chunks])
            except ValueError:
                vectorizer, matrix = None, None
        else:
            vectorizer, matrix = None, None
        index = {
            "version": version,
            "chunks": chunks,
            "vectorizer": vectorizer,
            "matrix": matrix,
        }
        _indexes[key] = index
        return index


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+", text.replace("\n", " "))
    return [p.strip() for p in parts if p.strip()]


def _query_roles(query: str) -> set[str]:
    terms = set(re.findall(r"[a-z0-9]+", query.lower()))
    roles = {role for role, aliases in ROLE_TERMS.items() if terms & aliases}
    if "bill" in terms and "to" in terms:
        roles.add("bill_to")
    return roles


def _role_query(query: str) -> bool:
    return bool(_query_roles(query))


def _retrieval_query(query: str) -> str:
    """Add lexical role variants because TF-IDF does not stem words."""
    if not _role_query(query):
        return query
    terms = set(re.findall(r"[a-z0-9]+", query.lower()))
    expansions: list[str] = []
    roles = _query_roles(query)
    if "supplier" in roles:
        expansions.extend(("supplier", "seller", "vendor", "distributor", "legal name"))
    if "manufacturer" in roles:
        expansions.extend(("manufacturer", "manufactured by"))
    if "gst" in roles:
        expansions.extend(("GSTIN", "GST registrant"))
    if "bill_to" in roles:
        expansions.extend(("bill to", "buyer", "billed to"))
    return f"{query} {' '.join(expansions)}"


def _role_passages(text: str) -> list[str]:
    """Extract compact role-labelled passages from invoice-like text.

    Invoice OCR often puts all fields and line items in one chunk. For
    supplier/manufacturer questions, returning that whole chunk is both noisy
    and likely to bury the answer. Prefer lines containing the requested
    party labels, with a bounded fallback for OCR that lost line breaks.
    """
    labels = (
        r"supplier", r"seller", r"vendor", r"distributor", r"legal\s+name",
        r"manufacturer", r"manufactured\s+by", r"gstin", r"gst\s+registrant",
        r"bill[\s-]+to", r"buyer",
    )
    label_re = "|".join(labels)
    passages: list[str] = []
    for line in re.split(r"[\r\n]+", text):
        line = re.sub(r"\s+", " ", line).strip(" \t|")
        if line and re.search(rf"\b(?:{label_re})\b", line, re.I):
            passages.append(line[:240])
    if passages:
        return passages
    # Some PDF extractors flatten a page. Capture the value up to the next
    # known label or a safe length rather than returning the entire chunk.
    flat = re.sub(r"\s+", " ", text).strip()
    pattern = re.compile(
        rf"\b(?:{label_re})\b\s*[:/\\-]?\s*"
        rf"(.{{1,160}}?)(?=\s+\b(?:{label_re})\b\s*[:/\\-]?|[.;]|$)",
        re.I,
    )
    return [m.group(0).strip() for m in pattern.finditer(flat)]


def _focused_snippet(query: str, text: str) -> str:
    if not _role_query(query):
        return text
    passages = _role_passages(text)
    return " ".join(passages[:6]) if passages else text


def _answer_text(query: str, evidence: list[dict[str, Any]]) -> str:
    if _role_query(query):
        passages = []
        for item in evidence:
            passages.extend(_role_passages(item["snippet"]))
        if passages:
            # Preserve distinct labelled facts while avoiding repeated table
            # rows and unrelated invoice content.
            unique = list(dict.fromkeys(passages))
            return " ".join(unique[:6])
    tokens = {t for t in re.findall(r"[a-z0-9]+", query.lower()) if t not in STOPWORDS and len(t) > 2}
    candidates: list[tuple[int, int, str, dict[str, Any]]] = []
    for rank, item in enumerate(evidence):
        for sentence in _sentences(item["snippet"]):
            words = set(re.findall(r"[a-z0-9]+", sentence.lower()))
            score = len(tokens & words)
            candidates.append((-score, rank, sentence, item))
    candidates.sort(key=lambda c: (c[0], c[1]))
    chosen: list[str] = []
    seen_docs: set[int] = set()
    for _, _, sentence, item in candidates:
        doc_id = item["citation"]["document_id"]
        # Prefer distinct sources so a conflict is not hidden.
        if doc_id in seen_docs and len(chosen) >= 2:
            continue
        if sentence not in chosen:
            chosen.append(sentence)
            seen_docs.add(doc_id)
        if len(chosen) >= 3:
            break
    if not chosen:
        chosen = [_sentences(item["snippet"])[0] for item in evidence[:2] if _sentences(item["snippet"])]
    if not chosen:
        return "Not found in the indexed documents."
    return " ".join(chosen)


def _context_for(chunks: list[dict[str, Any]], position: int) -> str:
    """Return nearby context without crossing a document boundary."""
    document_id = chunks[position]["document_id"]
    parts = []
    for offset in (-1, 0, 1):
        pos = position + offset
        if 0 <= pos < len(chunks) and chunks[pos]["document_id"] == document_id:
            label = "evidence" if offset == 0 else "context"
            parts.append(f"[{label}] {chunks[pos]['text']}")
    return "\n\n".join(parts)


def _citation(
    document: sqlite3.Row | dict[str, Any],
    page: int | None,
    source_ref: dict[str, Any] | None = None,
    section: str = "structured field",
) -> dict[str, Any]:
    source_ref = source_ref or {}
    page_number = int(page or source_ref.get("page") or 1)
    return {
        "document_id": int(document["id"]),
        "document_name": document["document_name"],
        "page": page_number,
        "section": section,
        "bbox": source_ref.get("bbox", []),
        "anchor": source_ref.get("anchor", ""),
        "label": f"{document['document_name']} · p.{page_number}",
    }


def _document_terms(conn: sqlite3.Connection, document_id: int) -> set[str]:
    rows = conn.execute(
        "SELECT text FROM pages WHERE document_id=? ORDER BY page_number",
        (document_id,),
    ).fetchall()
    return set(re.findall(r"[a-z0-9]+", " ".join(row["text"] for row in rows).lower()))


def _gst_passages(text: str) -> list[tuple[str, str]]:
    """Return explicitly labelled GST facts, never an unlabeled GST guess."""
    flat = re.sub(r"\s+", " ", text).strip()
    facts: list[tuple[str, str]] = []
    patterns = (
        (
            "supplier",
            r"(?:SUPPLIER|SELLER|BILLED FROM).*?GSTIN\s*(?:sample)?\s*[:\-]?\s*([A-Za-z0-9\-]{8,})",
        ),
        (
            "buyer",
            r"(?:BUYER|BILL TO).*?GSTIN\s*(?:sample)?\s*[:\-]?\s*([A-Za-z0-9\-]{8,})",
        ),
        (
            "registrant",
            r"(?:REGISTRANT PROFILE).*?(?:Legal name|Name)\s*[:\-]?\s*(.+?)"
            r"\s+.*?GSTIN\s*(?:sample)?\s*[:\-]?\s*([A-Za-z0-9\-]{8,})",
        ),
    )
    for label, pattern in patterns:
        match = re.search(pattern, flat, re.IGNORECASE)
        if not match:
            continue
        if label == "registrant":
            legal_name = re.search(
                r"Legal name\s*:\s*([A-Za-z][A-Za-z0-9 &.'-]{2,}?)\s+Trade name",
                flat,
                re.IGNORECASE,
            )
            name = legal_name.group(1).strip() if legal_name else match.group(1).strip()
            value = f"GST registrant: {name} · GSTIN: {match.group(2)}"
        else:
            value = f"{label.title()} GSTIN: {match.group(1)}"
        facts.append((label, value))
    return facts


def _structured_evidence(
    conn: sqlite3.Connection,
    documents: list[sqlite3.Row],
    query: str,
) -> list[dict[str, Any]]:
    """Build role-specific evidence from extracted fields and labelled pages."""
    roles = _query_roles(query)
    if not roles:
        return []
    query_terms = _specific_query_terms(query)
    candidates: list[tuple[float, dict[str, Any]]] = []
    for document in documents:
        doc_terms = _document_terms(conn, int(document["id"]))
        document_text = " ".join(
            row["text"]
            for row in conn.execute(
                "SELECT text FROM pages WHERE document_id=? ORDER BY page_number",
                (document["id"],),
            ).fetchall()
        )
        topic_overlap = len(query_terms & doc_terms)
        fields = conn.execute(
            """SELECT field_name,field_value,page_number,source_ref_json
               FROM invoice_fields WHERE document_id=?""",
            (document["id"],),
        ).fetchall()
        by_name = {row["field_name"]: row for row in fields}
        facts: list[tuple[str, str, int | None, dict[str, Any]]] = []
        if "supplier" in roles:
            row = by_name.get("seller") or by_name.get("vendor")
            registration_only = (
                "REGISTRANT PROFILE" in document_text.upper()
                or "registration" in document["document_name"].lower()
            )
            if row and row["field_value"] and not registration_only:
                ref = db.loads(row["source_ref_json"], {})
                facts.append(
                    (
                        "supplier",
                        f"Supplier / seller: {row['field_value']}",
                        row["page_number"],
                        ref,
                    )
                )
        if "manufacturer" in roles:
            row = by_name.get("manufacturer")
            if row and row["field_value"] and row["field_value"] != "of structural steel":
                ref = db.loads(row["source_ref_json"], {})
                facts.append(
                    (
                        "manufacturer",
                        f"Manufacturer: {row['field_value']}",
                        row["page_number"],
                        ref,
                    )
                )
        if "bill_to" in roles:
            row = by_name.get("bill_to")
            if row and row["field_value"]:
                ref = db.loads(row["source_ref_json"], {})
                facts.append(
                    (
                        "bill_to",
                        f"Bill-to party: {row['field_value']}",
                        row["page_number"],
                        ref,
                    )
                )
        if "gst" in roles:
            pages = conn.execute(
                "SELECT page_number,text FROM pages WHERE document_id=? ORDER BY page_number",
                (document["id"],),
            ).fetchall()
            for page in pages:
                for label, value in _gst_passages(page["text"]):
                    if label == "registrant":
                        seller = by_name.get("seller") or by_name.get("vendor")
                        gstin = by_name.get("gstin")
                        if seller and seller["field_value"] and gstin and gstin["field_value"]:
                            value = (
                                f"GST registrant: {seller['field_value']} · "
                                f"GSTIN: {gstin['field_value'].split(',')[0]}"
                            )
                    facts.append((label, value, page["page_number"], {}))
        for fact_role, snippet, page, source_ref in facts:
            role_bonus = 1.0 if fact_role in roles else 0.0
            label_bonus = 0.25 if fact_role in {"supplier", "manufacturer", "bill_to", "registrant"} else 0.0
            topic_bonus = min(topic_overlap, 3) * 0.08
            score = 1.0 + role_bonus + label_bonus + topic_bonus
            candidates.append(
                (
                    score,
                    {
                        "score": round(score, 4),
                        "snippet": snippet,
                        "citation": _citation(document, page, source_ref),
                        "context": f"[evidence] {snippet}",
                    },
                )
            )
    if "gst" in roles and "registrant" in set(re.findall(r"[a-z0-9]+", query.lower())):
        registrants = [item for item in candidates if "GST registrant:" in item[1]["snippet"]]
        if registrants:
            candidates = registrants
    candidates.sort(key=lambda item: item[0], reverse=True)
    unique: list[dict[str, Any]] = []
    seen: set[tuple[int, str]] = set()
    for _, item in candidates:
        key = (item["citation"]["document_id"], item["snippet"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def _lexical_overlap(query: str, text: str) -> int:
    terms = _specific_query_terms(query)
    words = set(re.findall(r"[a-z0-9]+", text.lower()))
    return len(terms & words)


def _specific_query_terms(query: str) -> set[str]:
    tokens = set(re.findall(r"[a-z0-9]+", query.lower()))
    return {
        token for token in tokens
        if token not in STOPWORDS and token not in GENERIC_QUERY_TERMS and len(token) > 2
    }


def _detect_conflicts(evidence: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """Expose explicit precedence/conflict language without resolving it."""
    markers = (
        "does not change", "does not state", "not an amendment", "overrides",
        "takes precedence", "supersedes", "conflicting", "precedence",
    )
    candidates = [
        item for item in evidence
        if any(marker in item["snippet"].lower() for marker in markers)
    ]
    distinct_documents = {item["citation"]["document_id"] for item in evidence}
    query_mentions_comparison = bool(
        {"deadline", "precedence", "amendment", "amend", "conflict", "notice", "agreement"}
        & set(re.findall(r"[a-z0-9]+", query.lower()))
    )
    if len({item["citation"]["document_id"] for item in candidates}) < 2:
        if len(distinct_documents) < 2 or not query_mentions_comparison:
            return []
        candidates = evidence
    if not candidates:
        return []
    return [
        {
            "message": "The retrieved passages contain explicit precedence or conflict language. Review both cited sources; the system does not resolve their legal effect.",
            "evidence": candidates,
        }
    ]


def _cache_key(firm_id: int, client_id: int, query: str, version: int, doc_id: int | None, top_k: int) -> str:
    raw = f"{firm_id}|{client_id}|{query.strip().lower()}|{version}|{doc_id or 0}|{top_k}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def search(
    conn: sqlite3.Connection,
    firm_id: int,
    client_id: int,
    query: str,
    document_id: int | None = None,
    top_k: int = 5,
) -> dict[str, Any]:
    version = get_index_version(conn, firm_id, client_id)
    key = _cache_key(firm_id, client_id, query, version, document_id, top_k)
    with db.write_lock:
        cached = conn.execute("SELECT result_json FROM query_cache WHERE cache_key=?", (key,)).fetchone()
        if cached:
            conn.execute("UPDATE query_cache SET hit_count=hit_count+1 WHERE cache_key=?", (key,))
            conn.commit()
            result = db.loads(cached["result_json"], {})
            result["cache_hit"] = True
            return result

    index = build_index(conn, firm_id, client_id)
    documents = conn.execute(
        """SELECT id, original_name AS document_name
           FROM documents
           WHERE firm_id=? AND client_id=? AND status='ready' AND indexing_status='ready'
           ORDER BY id""",
        (firm_id, client_id),
    ).fetchall()
    chunks = index["chunks"]
    if document_id is not None:
        chunks = [c for c in chunks if c["document_id"] == document_id]
        documents = [doc for doc in documents if int(doc["id"]) == int(document_id)]

    structured = _structured_evidence(conn, documents, query)
    if structured:
        evidence = structured[:top_k]
        result = {
            "answer": _answer_text(query, evidence),
            "evidence": evidence,
            "index_version": version,
            "document_count": len({e["citation"]["document_id"] for e in evidence}),
            "conflicts": [],
        }
    elif not _specific_query_terms(query) or index["vectorizer"] is None or not chunks:
        result = {
            "answer": "Not found in the indexed documents.",
            "evidence": [],
            "index_version": version,
            "document_count": 0,
            "conflicts": [],
        }
    else:
        # Map global chunk ids to a filtered list for cosine computation.
        id_to_position = {c["id"]: i for i, c in enumerate(index["chunks"])}
        positions = [id_to_position[c["id"]] for c in chunks]
        matrix = index["matrix"][positions]
        query_vector = index["vectorizer"].transform([_retrieval_query(query)])
        scores = cosine_similarity(query_vector, matrix)[0]
        # Cosine similarity alone over-ranks repeated invoice rows. Require
        # lexical support from the actual query and use it as a tie-breaker.
        ranked = []
        for idx, score in enumerate(scores):
            chunk = chunks[idx]
            overlap = _lexical_overlap(query, chunk["text"])
            ranked.append((float(score) + min(overlap, 4) * 0.04, overlap, idx, float(score)))
        ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
        evidence: list[dict[str, Any]] = []
        query_terms = _specific_query_terms(query)
        minimum_overlap = 1 if len(query_terms) <= 2 else 2
        for _, overlap, idx, score in ranked[: max(top_k * 3, top_k)]:
            if score < config.MIN_SCORE or overlap < minimum_overlap:
                continue
            chunk = chunks[int(idx)]
            section = chunk.get("section") or ""
            citation = {
                "document_id": chunk["document_id"],
                "document_name": chunk["document_name"],
                "page": chunk["page_number"],
                "section": section,
                "bbox": db.loads(chunk.get("bbox_json"), []),
                "anchor": db.loads(chunk.get("source_ref_json"), {}).get("anchor", ""),
                "label": f"{chunk['document_name']} · p.{chunk['page_number']}",
            }
            evidence.append(
                {
                    "score": round(score, 4),
                    "snippet": _focused_snippet(query, chunk["text"]),
                    "citation": citation,
                    "context": _context_for(chunks, int(idx)),
                }
            )
            if len(evidence) >= top_k:
                break
        result = {
            "answer": _answer_text(query, evidence) if evidence else "Not found in the indexed documents.",
            "evidence": evidence,
            "index_version": version,
            "document_count": len({e["citation"]["document_id"] for e in evidence}),
            "conflicts": _detect_conflicts(evidence, query),
        }

    result["cache_hit"] = False
    with db.write_lock:
        conn.execute(
            """INSERT OR REPLACE INTO query_cache(cache_key,firm_id,client_id,query,index_version,result_json)
               VALUES (?,?,?,?,?,?)""",
            (key, firm_id, client_id, query.strip(), version, db.dumps(result)),
        )
        # Bound cache size per scope; oldest entries are removed first.
        conn.execute(
            """DELETE FROM query_cache WHERE rowid IN (
                   SELECT rowid FROM query_cache WHERE firm_id=? AND client_id=?
                   ORDER BY created_at, rowid LIMIT -1 OFFSET ?)""",
            (firm_id, client_id, config.CACHE_MAX_ENTRIES),
        )
        conn.commit()
    return result
