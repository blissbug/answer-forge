from app.services.chunking import chunk_pages
from app.services.parsing import ExtractedPage


def test_chunk_creation_order_and_overlap() -> None:
    text = "A" * 60 + "\n\n" + "B" * 60 + "\n\n" + "C" * 60
    chunks = chunk_pages([ExtractedPage(page_number=3, content=text, metadata={})], chunk_size=100, overlap=20)
    assert len(chunks) > 1
    assert [chunk.metadata["page_number"] for chunk in chunks] == [3] * len(chunks)
    assert chunks[0].metadata["end_offset"] > chunks[1].metadata["start_offset"]
    assert chunks[0].content[-20:] in chunks[1].content


def test_empty_input_has_no_chunks() -> None:
    assert chunk_pages([], chunk_size=100, overlap=10) == []


def test_structure_chunks_keep_headings_and_table_rows_together() -> None:
    text = (
        "---\ntitle: Rates\n---\n"
        "# Copperline Freight: Rates and Quotations\n\n"
        "Rates apply to business accounts.\n\n"
        "## Table\n\n"
        "| Plan | Price |\n| --- | --- |\n| A | $10 |\n| B | $20 |\n"
    )
    chunks = chunk_pages([ExtractedPage(page_number=1, content=text, metadata={})], chunk_size=120, overlap=20)
    assert chunks and all(len(chunk.content) <= 120 for chunk in chunks)
    assert all("title: Rates" not in chunk.content for chunk in chunks)
    table = next(chunk for chunk in chunks if "| A | $10 |" in chunk.content)
    assert "| B | $20 |" in table.content
    assert table.content.startswith("Copperline Freight: Rates and Quotations > Table")
    assert table.metadata["section_title"] == "Copperline Freight: Rates and Quotations > Table"
    assert {chunk.metadata["page_number"] for chunk in chunks} == {1}
    assert all(chunk.metadata["section_title"] for chunk in chunks)


def test_long_heading_and_repeated_content_are_not_truncated_and_offsets_are_page_relative() -> None:
    text = "---\ntitle: demo\n---\n# " + "H" * 160 + "\n" + "X" * 500 + "\n\n## Next\n" + "Y" * 70
    chunks = chunk_pages([ExtractedPage(page_number=1, content=text, metadata={})], chunk_size=100, overlap=10)
    assert all(len(chunk.content) <= 100 for chunk in chunks)
    assert sum(chunk.content.count("X") for chunk in chunks) >= 500
    for chunk in chunks:
        start, end = chunk.metadata["start_offset"], chunk.metadata["end_offset"]
        assert 0 <= start < end <= len(text)
        assert "X" in text[start:end] or "Y" in text[start:end]
