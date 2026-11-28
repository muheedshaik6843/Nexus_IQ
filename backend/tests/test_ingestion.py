from app.ingestion import extract, split_pages

def test_text_extraction_and_page_metadata():
    pages=extract("guide.txt",b"alpha\nbeta gamma")
    chunks=split_pages(pages,size=8,overlap=2)
    assert chunks
    assert all(c["page"] is None for c in chunks)
    assert "alpha" in " ".join(c["text"] for c in chunks)

def test_chunk_overlap_and_offsets():
    chunks=split_pages([(3,"one two three four five six seven")],size=15,overlap=5)
    assert len(chunks)>1
    assert all(c["page"]==3 and c["end_char"]>c["start_char"] for c in chunks)
