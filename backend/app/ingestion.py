import hashlib
import io
import logging
import math
import re
import uuid
from threading import Lock

from docx import Document as Docx
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader
from qdrant_client import QdrantClient, models

from .config import settings

log = logging.getLogger(__name__)
CHUNKER_VERSION = "v2"
_qdrant_client = None
_dense_model = None
_ocr_engine = None
_dense_lock = Lock()
_TOKEN_RE = re.compile(r"[\w'-]+", re.UNICODE)


def _ocr_text(image) -> str:
    """Run local OCR. OCR never sends document images to an external service."""
    if not settings.local_services:
        # RapidOCR's ONNX runtime can exceed Render's 512 MB free instance limit
        # when loaded alongside the embedding model. Keep production OCR in a
        # separate Tesseract process; local development keeps RapidOCR.
        import pytesseract
        from PIL import Image
        if isinstance(image, (bytes, bytearray)):
            with Image.open(io.BytesIO(image)) as source:
                converted = source.convert("RGB")
                try:
                    return pytesseract.image_to_string(converted)
                finally:
                    converted.close()
        converted = image.convert("RGB")
        try:
            return pytesseract.image_to_string(converted)
        finally:
            converted.close()
    global _ocr_engine
    from rapidocr import RapidOCR

    if _ocr_engine is None:
        _ocr_engine = RapidOCR()
    result = _ocr_engine(image)
    lines = getattr(result, "txts", None) or []
    return "\n".join(str(line).strip() for line in lines if str(line).strip())


def _pdf_ocr_page(pdf_document, page_index: int) -> str:
    try:
        scale = 2.0 if settings.local_services else 1.35
        rendered = pdf_document[page_index].render(scale=scale).to_pil()
        try:
            return _ocr_text(rendered)
        finally:
            rendered.close()
    except Exception as exc:
        log.warning("PDF OCR failed for page %s (%s)", page_index + 1, type(exc).__name__)
        return ""


def _iter_table_rows(table, table_no: int, prefix: str = ""):
    for row_no, row in enumerate(table.rows, start=1):
        cells = []
        nested = []
        for col_no, cell in enumerate(row.cells, start=1):
            value = re.sub(r"\s+", " ", cell.text).strip()
            if value:
                cells.append(f"Column {col_no}: {value}")
            for inner_no, inner_table in enumerate(cell.tables, start=1):
                nested.extend(_iter_table_rows(inner_table, table_no, f"{prefix} row {row_no} nested {inner_no}"))
        if cells:
            yield (None, " | ".join(cells), f"Table {table_no}{prefix}, row {row_no}")
        yield from nested


def _extract_docx(data: bytes):
    doc = Docx(io.BytesIO(data))
    out = []
    paragraph_no = table_no = 0
    for item in doc.iter_inner_content():
        if isinstance(item, Paragraph):
            paragraph_no += 1
            text = item.text.strip()
            if text:
                style = getattr(item.style, "name", "") or ""
                location = f"{style}: {text[:100]}" if style.lower().startswith("heading") else f"Paragraph {paragraph_no}"
                out.append((None, text, location))
        elif isinstance(item, Table):
            table_no += 1
            out.extend(_iter_table_rows(item, table_no))

    for section_no, section in enumerate(doc.sections, start=1):
        for part_name, part in (("Header", section.header), ("Footer", section.footer)):
            text = "\n".join(p.text.strip() for p in part.paragraphs if p.text.strip())
            if text:
                out.append((None, text, f"{part_name} {section_no}"))

    # DOCX figures and screenshots are separate media parts. Index recognized text
    # with a stable image location so chart labels and scanned inserts can be found.
    seen = set()
    image_no = 0
    for rel in doc.part.rels.values():
        if "image" not in rel.reltype or rel.rId in seen:
            continue
        seen.add(rel.rId)
        image_no += 1
        try:
            text = _ocr_text(rel.target_part.blob)
            if text:
                out.append((None, text, f"Image {image_no} OCR"))
        except Exception as exc:
            log.warning("DOCX image OCR failed for image %s (%s)", image_no, type(exc).__name__)
    return out


def extract(filename: str, data: bytes):
    ext = filename.lower().rsplit(".", 1)[-1]
    if ext == "pdf":
        reader = PdfReader(io.BytesIO(data), strict=False)
        pages = []
        pdfium_document = None
        try:
            for i, page in enumerate(reader.pages):
                text = page.extract_text() or ""
                if len(text.strip()) < 80:
                    if pdfium_document is None:
                        import pypdfium2 as pdfium
                        pdfium_document = pdfium.PdfDocument(data)
                    ocr = _pdf_ocr_page(pdfium_document, i)
                    if ocr:
                        text = (text.strip() + "\n" + ocr).strip()
                pages.append((i + 1, text, f"Page {i + 1}"))
        finally:
            if pdfium_document is not None:
                pdfium_document.close()
        return pages
    if ext == "docx":
        return _extract_docx(data)
    if ext in ("txt", "md"):
        return [(None, data.decode("utf-8-sig", errors="strict"), None)]
    raise ValueError("unsupported_file_type")


def split_pages(pages, size=1500, overlap=220):
    out = []
    for source in pages:
        if len(source) == 2:
            page, text = source
            location = f"Page {page}" if page else None
        else:
            page, text, location = source
        text = re.sub(r"[ \t]+", " ", str(text)).strip()
        start = 0
        while start < len(text):
            end = min(len(text), start + size)
            if end < len(text):
                floor = start + size // 2
                # Prefer a paragraph or sentence boundary; fall back to a word boundary.
                candidates = [text.rfind(mark, floor, end) + len(mark) for mark in ("\n", ". ", "? ", "! ", "; ")]
                candidates = [p for p in candidates if floor < p <= end]
                boundary = max(candidates) if candidates else text.rfind(" ", floor, end)
                if boundary > start:
                    end = boundary
            piece = text[start:end].strip()
            if piece:
                out.append({"text": piece, "page": page, "location": location,
                            "start_char": start, "end_char": end})
            if end >= len(text):
                break
            start = max(end - overlap, start + 1)
    return out


def embed(texts: list[str]) -> list[list[float]]:
    # Use the bundled FastEmbed model in local mode and as the production fallback
    # when no hosted Hugging Face inference token has been configured.
    if settings.local_services or not settings.hf_token:
        from fastembed import TextEmbedding
        global _dense_model
        with _dense_lock:
            if _dense_model is None:
                _dense_model = TextEmbedding(model_name=settings.hf_embed_model)
            return [v.tolist() for v in _dense_model.embed(texts)]
    import httpx
    r = httpx.post("https://router.huggingface.co/hf-inference/models/" + settings.hf_embed_model,
                   headers={"Authorization": "Bearer " + settings.hf_token},
                   json={"inputs": texts}, timeout=90)
    r.raise_for_status()
    data = r.json()
    if data and isinstance(data[0], (int, float)):
        data = [data]
    return data


def lexical_vector(text: str) -> models.SparseVector:
    """Build a deterministic sparse bag-of-words vector; Qdrant applies IDF."""
    frequencies: dict[int, int] = {}
    for token in _TOKEN_RE.findall(text.casefold()):
        token_id = int.from_bytes(hashlib.blake2s(token.encode("utf-8"), digest_size=4).digest(), "little") & 0x7FFFFFFF
        frequencies[token_id] = frequencies.get(token_id, 0) + 1
    indices = sorted(frequencies)
    return models.SparseVector(indices=indices, values=[math.log1p(frequencies[index]) for index in indices])


def qdrant():
    global _qdrant_client
    if _qdrant_client is None:
        if settings.local_services:
            from pathlib import Path
            path = Path(settings.local_data_dir) / "qdrant"
            path.mkdir(parents=True, exist_ok=True)
            _qdrant_client = QdrantClient(path=str(path))
        else:
            _qdrant_client = QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key)
    return _qdrant_client


def ensure_collection(dim=384):
    c = qdrant()
    try:
        if not c.collection_exists(settings.qdrant_collection):
            c.create_collection(settings.qdrant_collection,
                vectors_config={"dense": models.VectorParams(size=dim, distance=models.Distance.COSINE)},
                sparse_vectors_config={"lexical": models.SparseVectorParams(modifier=models.Modifier.IDF)})
            for field in ("org_id", "document_id", "status"):
                c.create_payload_index(settings.qdrant_collection, field, models.PayloadSchemaType.KEYWORD)
    except Exception as exc:
        log.exception("Qdrant collection setup failed: %s", exc)
        raise RuntimeError(f"Qdrant unavailable: {exc}")
    return c


def _existing_ids(client, org_id: str, doc_id: str):
    filt = models.Filter(must=[models.FieldCondition(key="org_id", match=models.MatchValue(value=org_id)),
                               models.FieldCondition(key="document_id", match=models.MatchValue(value=doc_id))])
    ids, offset = [], None
    while True:
        points, offset = client.scroll(settings.qdrant_collection, scroll_filter=filt, limit=256,
                                       offset=offset, with_payload=False, with_vectors=False)
        ids.extend(p.id for p in points)
        if offset is None:
            return ids


def has_active_document_index(org_id: str, doc_id: str) -> bool:
    """Return whether a document has a complete, currently searchable generation."""
    client = qdrant()
    if not client.collection_exists(settings.qdrant_collection):
        return False
    filt = models.Filter(must=[
        models.FieldCondition(key="org_id", match=models.MatchValue(value=org_id)),
        models.FieldCondition(key="document_id", match=models.MatchValue(value=doc_id)),
        models.FieldCondition(key="status", match=models.MatchValue(value="active")),
    ])
    points, _ = client.scroll(settings.qdrant_collection, scroll_filter=filt, limit=1,
                              with_payload=False, with_vectors=False)
    return bool(points)


def index_document(org_id: str, doc_id: str, filename: str, sha256: str, pages):
    chunks = split_pages(pages)
    if not chunks:
        raise ValueError("no_extractable_text")
    client = qdrant()
    # Smaller batches in production (Render free tier: 512 MB RAM) to avoid
    # OOM during embedding + Qdrant upload. Batch size 4 balances memory
    # safety with throughput — better than crashing, faster than 1.
    batch_size = 4 if not settings.local_services else 32
    first_batch = chunks[:batch_size]
    first_vectors = embed([x["text"] for x in first_batch])
    # The collection may not exist on the first upload. Create it before
    # scrolling for an older generation, otherwise Qdrant returns 404 here.
    collection = ensure_collection(len(first_vectors[0]))
    old_ids = _existing_ids(client, org_id, doc_id)
    new_ids = []
    # Each attempt gets fresh point IDs. Reusing IDs would replace the active
    # points with staging points before the new index was complete.
    generation = uuid.uuid4().hex
    for start in range(0, len(chunks), batch_size):
        batch_chunks = chunks[start:start + batch_size]
        vectors = first_vectors if start == 0 else embed([x["text"] for x in batch_chunks])
        points = []
        for offset, (chunk, dense) in enumerate(zip(batch_chunks, vectors)):
            i = start + offset
            point_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{doc_id}:{CHUNKER_VERSION}:{sha256}:{generation}:{i}"))
            new_ids.append(point_id)
            points.append(models.PointStruct(id=point_id,
                vector={"dense": dense, "lexical": lexical_vector(chunk["text"])},
                payload={"org_id": org_id, "document_id": doc_id, "filename": filename, "sha256": sha256,
                    "index_version": CHUNKER_VERSION, "chunk_index": i, "text": chunk["text"],
                    "page": chunk["page"], "location": chunk["location"], "start_char": chunk["start_char"],
                    "end_char": chunk["end_char"], "status": "staging"}))
        collection.upload_points(settings.qdrant_collection, points, wait=True)
    # Stage a complete new version, activate it, then remove old points. A failed
    # reindex therefore leaves the previous complete index available to retrieval.
    collection.set_payload(settings.qdrant_collection, payload={"status": "active"}, points=new_ids, wait=True)
    if old_ids:
        try:
            collection.delete(settings.qdrant_collection, points_selector=models.PointIdsList(points=old_ids), wait=True)
        except Exception:
            # The new complete version is already active. A stale version costs
            # storage, but must not turn a successful reindex into a failed one.
            log.exception("Could not remove obsolete Qdrant points for document %s", doc_id)
    page_numbers = [x[0] for x in pages if x[0] is not None]
    return len(chunks), max(page_numbers) if page_numbers else None


def retrieve(org_id: str, query: str, limit=16, document_ids=None):
    try:
        qv = embed([query])[0]
        sv = lexical_vector(query)
        must = [models.FieldCondition(key="org_id", match=models.MatchValue(value=org_id)),
                models.FieldCondition(key="status", match=models.MatchValue(value="active"))]
        if document_ids:
            must.append(models.FieldCondition(key="document_id", match=models.MatchAny(any=document_ids)))
        filt = models.Filter(must=must)
        result = qdrant().query_points(collection_name=settings.qdrant_collection,
            prefetch=[models.Prefetch(query=qv, using="dense", filter=filt, limit=80),
                      models.Prefetch(query=sv, using="lexical", filter=filt, limit=80)],
            query=models.FusionQuery(fusion=models.Fusion.RRF), limit=limit, with_payload=True)
        return [{**p.payload, "score": p.score} for p in result.points]
    except Exception as exc:
        log.exception("Qdrant retrieve failed: %s", exc)
        return []

