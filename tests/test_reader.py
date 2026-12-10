"""Orden de lectura y secciones con geometría sintética (sin PDFs). Ejecutar: python tests/test_reader.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reviewer.pdf_reader import BlockData, PageData, _reading_order, annotate_structure  # noqa: E402


def B(x0, y0, x1, y1, text, size=9.0, bold=False):
    return BlockData(text=text, bbox=(x0, y0, x1, y1), font_size=size, bold=bold)


def test_discussion_then_references_page():
    """Página de dos columnas donde 'References' aparece al pie de la columna izquierda y la derecha aún continúa
    la Discusión; debajo, la lista de referencias en 3 columnas."""
    W = 567
    blocks = [
        B(205, 23, 400, 34, "Journal running head"),
        B(100, 53, 301, 173, "Discussion text left column paragraph one. " * 8),
        B(100, 173, 301, 425, "Discussion text left column paragraph two. " * 20),
        B(100, 425, 301, 569, "Limitations of the study are discussed here. " * 10),
        B(100, 584, 141, 593, "References", size=9.0, bold=True),
        B(307, 53, 508, 257, "Discussion continues in the right column. " * 12),
        B(307, 257, 508, 425, "In summary, the genotype score adds little. " * 10),
        B(307, 424, 507, 505, "Supported by a contract from a funder. " * 8),
        B(307, 505, 507, 568, "Disclosure statements of the authors. " * 6),
        B(100, 595, 231, 631, "King H, Aubert RE. Global burden. 1998."),
        B(100, 631, 231, 667, "Gillies CL, Abrams KR. Prevention. 2007."),
        B(238, 595, 369, 613, "Second column reference one."),
        B(238, 613, 369, 667, "Second column reference two."),
        B(376, 595, 507, 631, "Third column reference one."),
        B(376, 631, 507, 667, "Third column reference two."),
    ]
    ordered = _reading_order(blocks, W)
    page = PageData(1, W, 756, ordered)
    annotate_structure([page])
    texts = [b.text[:20] for b in ordered]
    i_ref = next(i for i, b in enumerate(ordered) if b.text == "References")
    for b in ordered[:i_ref]:
        assert b.section != "References"
    right = [b for b in ordered if b.text.startswith(("Discussion continues", "In summary", "Supported", "Disclosure"))]
    assert all(ordered.index(b) < i_ref for b in right), texts
    assert all(b.section == "References" for b in ordered[i_ref:])
    # la columna izquierda se lee completa antes que la derecha
    assert ordered.index(blocks[3]) < ordered.index(blocks[5])


def test_table_rows_stay_in_row_order():
    W = 567
    rows = []
    for r in range(4):
        for c in range(5):
            rows.append(B(100 + c * 70, 100 + r * 12, 150 + c * 70, 110 + r * 12, f"r{r}c{c}"))
    ordered = _reading_order(rows, W)
    assert [b.text for b in ordered[:5]] == [f"r0c{c}" for c in range(5)]


def test_long_sentence_is_not_a_heading():
    W = 567
    body = [B(100, 100 + i * 30, 301, 125 + i * 30, "Ordinary body paragraph text here. " * 10, size=8.5) for i in range(5)]
    sent = B(100, 300, 301, 312, "A few other studies have examined the use of genotype scores for prediction", size=10.0)
    page = PageData(1, W, 756, _reading_order(body + [sent], W))
    annotate_structure([page])
    assert not sent.is_heading


if __name__ == "__main__":
    test_discussion_then_references_page()
    test_table_rows_stay_in_row_order()
    test_long_sentence_is_not_a_heading()
    print("OK: lector/secciones")
