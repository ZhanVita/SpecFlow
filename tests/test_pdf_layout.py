"""Layout cases the PDF parser must hold beyond one browser export."""

from __future__ import annotations

from fpdf import FPDF

from specflow.ingest.common import finalize
from specflow.ingest.pdf import parse_pdf
from specflow.models import BlockKind, IssueKind

LEFT = 15  # mm


def new_pdf() -> FPDF:
    pdf = FPDF(format="A4")
    pdf.set_margins(LEFT, 15, 15)
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    return pdf


def para(pdf: FPDF, text: str, h: float = 5.5, after: float = 5, x: float = LEFT, style: str = "") -> None:
    pdf.set_font("Helvetica", style, 11)
    pdf.set_x(x)
    pdf.multi_cell(0, h, text, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(after)


def heading(pdf: FPDF, text: str, size: int = 16) -> None:
    pdf.set_font("Helvetica", "B", size)
    pdf.multi_cell(0, 8, text, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)


def parse(pdf: FPDF):
    result = parse_pdf(bytes(pdf.output()), 50)
    return finalize(result.blocks), result


def texts(blocks, kind=None):
    return [b.text for b in blocks if kind is None or b.kind == kind]


def test_vector_bullets_split_items_without_vertical_gap():
    pdf = new_pdf()
    heading(pdf, "Rules")
    items = [
        "The operator can cancel an order while it has not been shipped, and every cancellation is logged with a reason.",
        "A shipped order cannot be cancelled.",
        "Refunds follow the original payment method.",
    ]
    pdf.set_font("Helvetica", "", 11)
    for item in items:
        y = pdf.get_y()
        pdf.circle(x=LEFT + 3, y=y + 2.75, radius=0.8, style="F")
        pdf.set_x(LEFT + 7)
        pdf.multi_cell(120, 5.5, item, new_x="LMARGIN", new_y="NEXT")
    blocks, _ = parse(pdf)
    assert texts(blocks, BlockKind.list_item) == items


def test_indented_numbers_are_items_but_flush_numbers_are_not():
    pdf = new_pdf()
    para(pdf, "Steps:", after=2)
    pdf.set_font("Helvetica", "", 11)
    for line in ("1. Check the session.", "2. Check the owner."):
        pdf.set_x(LEFT + 8)
        pdf.cell(0, 5.5, line, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(5)
    para(pdf, "200. The request succeeded and the response body carries the stored record.")
    blocks, _ = parse(pdf)
    assert texts(blocks, BlockKind.list_item) == ["1. Check the session.", "2. Check the owner."]
    assert "200. The request succeeded and the response body carries the stored record." in texts(blocks, BlockKind.paragraph)


def test_bold_body_size_line_is_a_heading_and_sections_nest():
    pdf = new_pdf()
    heading(pdf, "Service", 18)
    heading(pdf, "Limits", 14)
    para(pdf, "Daily totals", style="B", after=3)
    para(pdf, "The daily total is reset at midnight in the account's time zone.")
    blocks, _ = parse(pdf)
    h = [b for b in blocks if b.kind == BlockKind.heading]
    assert [(b.text, b.level) for b in h] == [("Service", 1), ("Limits", 2), ("Daily totals", 3)]
    body = blocks[-1]
    assert body.kind == BlockKind.paragraph
    assert body.section_path == ["Service", "Limits", "Daily totals"]


def test_monospace_lines_form_one_code_block():
    pdf = new_pdf()
    para(pdf, "Example response:")
    pdf.set_font("Courier", "", 10)
    for line in ('{"status": "ok",', ' "id": 7}'):
        pdf.cell(0, 4.5, line, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(5)
    para(pdf, "The identifier is assigned by the server.")
    blocks, _ = parse(pdf)
    code = [b for b in blocks if b.kind == BlockKind.code]
    assert len(code) == 1 and code[0].text == '{"status": "ok",\n"id": 7}'


def test_paragraph_crossing_a_page_break_is_one_block():
    pdf = new_pdf()
    pdf.set_y(262)
    long = " ".join(f"Clause {i} keeps the record for audit." for i in range(1, 15))
    para(pdf, long)
    blocks, _ = parse(pdf)
    joined = [b for b in blocks if b.text == long]
    assert len(joined) == 1
    assert joined[0].page == 1 and joined[0].page_end == 2


def test_table_continued_over_pages_keeps_one_id_and_skips_repeated_header():
    pdf = new_pdf()
    heading(pdf, "Codes")
    pdf.set_font("Helvetica", "", 10)
    with pdf.table() as table:  # fpdf2 repeats the heading row on each page
        header = table.row()
        header.cell("Code")
        header.cell("Meaning")
        for i in range(1, 71):
            row = table.row()
            row.cell(f"C{i:03d}")
            row.cell(f"Meaning number {i}")
    blocks, result = parse(pdf)
    assert len(result.pages) >= 2
    rows = [b for b in blocks if b.kind == BlockKind.table_row]
    assert {r.table_id for r in rows} == {"t1"}
    assert [r.row for r in rows] == list(range(71))
    assert sum(r.cells == ["Code", "Meaning"] for r in rows) == 1
    assert rows[-1].cells == ["C070", "Meaning number 70"]


def test_double_spaced_paragraph_stays_one_block():
    pdf = new_pdf()
    text_a = " ".join(["Every order keeps the time it was accepted and the operator who accepted it."] * 3)
    text_b = "A second paragraph follows after extra space."
    para(pdf, text_a, h=9, after=6)
    para(pdf, text_b, h=9)
    blocks, _ = parse(pdf)
    assert texts(blocks) == [text_a, text_b]


def test_single_line_paragraphs_without_spacing_are_separate():
    pdf = new_pdf()
    lines = ["The system stores orders.", "The system logs every change.", "An operator can export the log."]
    for line in lines:
        para(pdf, line, after=0)
    blocks, _ = parse(pdf)
    assert texts(blocks) == lines


def test_furniture_needs_small_font_and_body_text_at_the_top_survives():
    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=False)
    for number in (1, 2):
        pdf.add_page()
        pdf.set_font("Helvetica", "", 11)
        pdf.set_xy(LEFT, 8)
        pdf.cell(0, 5, "404")  # body-size text in the top band: content, not a page number
        pdf.set_xy(LEFT, 30)
        pdf.multi_cell(0, 5.5, f"Body text of page {number} with a full sentence in it.")
        pdf.set_font("Helvetica", "", 7)
        pdf.set_xy(LEFT, 288)
        pdf.cell(0, 4, f"{number}")
    blocks, result = parse(pdf)
    assert texts(blocks).count("404") == 2
    assert not any(t in ("1", "2") for t in texts(blocks))
    issue = next(i for i in result.issues if i.kind == IssueKind.furniture_removed)
    assert "2" in issue.message


def test_one_column_box_is_text_not_a_table():
    pdf = new_pdf()
    para(pdf, "Before the box.")
    pdf.set_font("Helvetica", "", 11)
    pdf.set_fill_color(230, 230, 230)
    pdf.multi_cell(150, 6, "A framed note inside a shaded box.", border=1, fill=True, new_x="LMARGIN", new_y="NEXT")
    blocks, _ = parse(pdf)
    assert not [b for b in blocks if b.kind == BlockKind.table_row]
    assert "A framed note inside a shaded box." in texts(blocks)
