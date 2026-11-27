"""Fixture documents generated in the test run. Neutral text only: nothing from
any document the agent is evaluated on."""

from __future__ import annotations

from pathlib import Path

import pytest
from fpdf import FPDF
from PIL import Image

from specflow.config import Settings


@pytest.fixture
def settings() -> Settings:
    return Settings(max_input_mb=5, max_pages=50, env={})


@pytest.fixture(autouse=True)
def _isolated_environment(monkeypatch, tmp_path):
    # Tests never read the developer's .env and never see a real key: every
    # SpecFlow and provider variable is removed from the process environment.
    import os

    from specflow.config import is_known

    for name in list(os.environ):
        if is_known(name):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SPECFLOW_ENV_FILE", str(tmp_path / "absent.env"))
    monkeypatch.setenv("SPECFLOW_RUN_DIR", str(tmp_path / "runs"))


def _pdf() -> FPDF:
    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    return pdf


def text_page(pdf: FPDF, items: list[tuple], header: str | None = None, footer: str | None = None) -> None:
    pdf.add_page()
    if header:
        pdf.set_font("Helvetica", size=8)
        pdf.set_xy(10, 5)
        pdf.cell(0, 4, header)
        pdf.set_xy(10, 20)
    for kind, payload in items:
        if kind == "h1":
            pdf.set_font("Helvetica", "B", 20)
            pdf.multi_cell(0, 10, payload, new_x="LMARGIN", new_y="NEXT")
            pdf.ln(4)
        elif kind == "h2":
            pdf.set_font("Helvetica", "B", 15)
            pdf.multi_cell(0, 8, payload, new_x="LMARGIN", new_y="NEXT")
            pdf.ln(3)
        elif kind == "p":
            pdf.set_font("Helvetica", size=11)
            pdf.multi_cell(0, 5.5, payload, new_x="LMARGIN", new_y="NEXT")
            pdf.ln(5)
        elif kind == "table":
            pdf.set_font("Helvetica", size=10)
            with pdf.table() as table:
                for row_data in payload:
                    row = table.row()
                    for value in row_data:
                        row.cell(value)
            pdf.ln(5)
    if footer:
        pdf.set_font("Helvetica", size=8)
        pdf.set_xy(10, 285)
        pdf.cell(0, 4, footer)


LONG = (
    "The service shall store each order together with the time it was accepted. "
    "An operator can cancel an order only while it has not been shipped, and the "
    "cancellation is recorded with the operator's name."
)


@pytest.fixture
def make_pdf(tmp_path):
    def build(name: str, pages: list[list[tuple]] | None = None, *, image_pages: tuple[int, ...] = (),
              blank_pages: tuple[int, ...] = (), encrypt: bool = False, furniture: bool = False) -> Path:
        pdf = _pdf()
        pages = pages or []
        total = len(pages) + len(image_pages) + len(blank_pages)
        text_iter = iter(pages)
        for number in range(1, total + 1):
            if number in image_pages:
                pdf.add_page()
                pdf.image(Image.new("RGB", (400, 300), (120, 120, 120)), x=20, y=20, w=150)
            elif number in blank_pages:
                pdf.add_page()
            else:
                items = next(text_iter)
                text_page(
                    pdf,
                    items,
                    header="Sample Corp - internal" if furniture else None,
                    footer=f"Page {number} of {total}" if furniture else None,
                )
        if encrypt:
            pdf.set_encryption(owner_password="owner", user_password="secret")
        path = tmp_path / name
        pdf.output(str(path))
        return path

    return build
