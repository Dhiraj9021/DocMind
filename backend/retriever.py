# backend/retriever.py

import os
import chromadb
from embedder import embed_query
from config import VECTORSTORE_PATH, COLLECTION_NAME, TOP_K


def get_collection():
    """Get the ChromaDB collection (read mode)."""
    client = chromadb.PersistentClient(path=VECTORSTORE_PATH)
    # get_collection (not get_or_create) because at search time
    # the collection MUST already exist. If it doesn't →
    # user hasn't uploaded any docs yet → raise clear error.
    return client.get_collection(name=COLLECTION_NAME)


def _normalize_document_name(document_name: str) -> str:
    """
    Match the filename format written by ingest.py.

    Ingestion stores os.path.basename(file_path) in metadata["source"].
    The API may receive a filename or a path, so normalize both to the
    same basename before constructing the ChromaDB where filter.
    """
    return os.path.basename(document_name.strip().replace("\\", "/"))


# ─────────────────────────────────────────────────────────────────────
# CORE SEARCH FUNCTION
# ─────────────────────────────────────────────────────────────────────

def retrieve(
    query: str,
    top_k: int = TOP_K,
    document_name: str | None = None
) -> list[dict]:
    """Retrieve semantically relevant chunks, optionally from one PDF only."""
    if not query or not query.strip() or top_k <= 0:
        return []

    # A supplied document name must never silently become an all-documents
    # search. Normalize it exactly as ingest.py normalizes metadata["source"].
    where_filter = None
    if document_name is not None:
        normalized_name = _normalize_document_name(document_name)
        if not normalized_name:
            print("An empty document name was supplied; refusing an unfiltered search.")
            return []
        where_filter = {"source": normalized_name}
        print(f"   📄 Filtering by document: {normalized_name}")

    try:
        collection = get_collection()
    except Exception:
        print("No collection found. Upload a document first.")
        return []

    if collection.count() == 0:
        print("Collection is empty. Upload a document first.")
        return []

    print("   🔍 Embedding query...")
    query_vector = embed_query(query)

    results = collection.query(
        query_embeddings=[query_vector],
        n_results=min(top_k, collection.count()),
        where=where_filter,
        include=["documents", "metadatas", "distances"]
    )

    # ChromaDB can return empty result lists when the selected document
    # has no matching chunks. Handle that without indexing an empty list.
    documents = (results.get("documents") or [[]])[0] or []
    metadatas = (results.get("metadatas") or [[]])[0] or []
    distances = (results.get("distances") or [[]])[0] or []

    chunks = []
    for doc, meta, dist in zip(documents, metadatas, distances):
        similarity = round(1 - dist, 4)
        chunks.append({
            "text": doc,
            "source": meta.get("source", "unknown"),
            "page": meta.get("page", "?"),
            "chunk_id": meta.get("chunk_id", "?"),
            "similarity": similarity
        })

    chunks.sort(key=lambda x: x["similarity"], reverse=True)
    return chunks


# ─────────────────────────────────────────────────────────────────────
# FILTERED SEARCH — with quality threshold
# ─────────────────────────────────────────────────────────────────────

def retrieve_with_threshold(
    query: str,
    top_k: int = TOP_K,
    min_similarity: float = 0.15,
    document_name: str | None = None
) -> list[dict]:
    """Search with a minimum similarity threshold and optional file filter."""
    chunks = retrieve(
        query=query,
        top_k=top_k,
        document_name=document_name
    )
    filtered = [c for c in chunks if c["similarity"] >= min_similarity]

    removed = len(chunks) - len(filtered)
    if removed > 0:
        print(
            f"   Filtered out {removed} low-relevance chunks "
            f"(below {min_similarity} threshold)"
        )

    return filtered


# ─────────────────────────────────────────────────────────────────────
# FORMAT CONTEXT — prepare chunks for the LLM prompt
# ─────────────────────────────────────────────────────────────────────

def format_context(chunks: list[dict]) -> str:
    """Format retrieved chunks with source, page, and relevance metadata."""
    if not chunks:
        return "No relevant context found in the uploaded documents."

    parts = []
    for i, chunk in enumerate(chunks, 1):
        label = (
            f"[CONTEXT {i} | "
            f"Source: {chunk['source']} | "
            f"Page: {chunk['page']} | "
            f"Relevance: {chunk['similarity']*100:.0f}%]"
        )
        parts.append(f"{label}\n{chunk['text']}")

    return ("\n\n" + ("─" * 50) + "\n\n").join(parts)


# ─────────────────────────────────────────────────────────────────────
# TEST: python retriever.py "your search query here"
# ─────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys

    query = " ".join(sys.argv[1:]) if len(sys.argv) > 1 \\
        else "Python programming skills"

    print(f"\\n{'='*50}")
    print(" SEMANTIC SEARCH TEST")
    print(f"{'='*50}")
    print(f"Query: '{query}'\\n")

    chunks = retrieve_with_threshold(query)

    if not chunks:
        print("❌ No relevant chunks found above similarity threshold.")
        print("   Try a different query or lower the threshold.")
    else:
        print(f"✅ Found {len(chunks)} relevant chunk(s):\\n")
        for i, c in enumerate(chunks, 1):
            print(f"── Result {i} {'─'*35}")
            print(f"   Source:     {c['source']}, Page {c['page']}")
            print(f"   Similarity: {c['similarity']*100:.1f}%")
            print(f"   Preview:    {c['text'][:200].replace(chr(10), ' ')}...")
            print()

    print("\\n📋 FORMATTED CONTEXT (what LLM will see):")
    print(format_context(chunks[:2]))
