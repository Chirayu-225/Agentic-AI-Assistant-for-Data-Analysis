"""
pdf_text.py - the text of a PDF, and nothing else.

parse_document() runs parse_pdf() in its own process (pdf_limits.run_with_timeout). That process starts empty and loads
whatever the function's module imports, so this module imports only the PDF library. Keep it that way: when the function
lived in rag_engine, every upload spent 10-40 s loading torch, sentence-transformers and ChromaDB just to read text.
"""


def parse_pdf(file_bytes: bytes) -> str:
    """Extract text from a PDF byte stream."""
    try:
        from pypdf import PdfReader
    except ImportError:
        raise ImportError("pypdf not installed. Run: pip install pypdf")
    from io import BytesIO
    reader = PdfReader(BytesIO(file_bytes))
    pages = []
    for i, page in enumerate(reader.pages):
        text = page.extract_text() or ""
        if text.strip():
            pages.append(f"[Page {i + 1}]\n{text.strip()}")
    return "\n\n".join(pages)
