"""Small python-docx helpers that apply the assignment's formatting rules.

Times New Roman, single spacing, 1-inch margins, US Letter, first-line indent
of 0.5 inch, headings 18/16/14 pt, header and footer on every page.
"""

from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

FONT = "Times New Roman"
MONO = "Courier New"
HEADER_FILL = "D9E2F3"


def _set_font(run, size: float | None = None, bold: bool | None = None, name: str = FONT) -> None:
    run.font.name = name
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold


def _field(paragraph, instr: str) -> None:
    """Insert a Word field (e.g. PAGE) that Word updates when the file opens."""
    run = paragraph.add_run()
    for tag, text in (("begin", None), ("instr", instr), ("separate", None), ("end", None)):
        if tag == "instr":
            el = OxmlElement("w:instrText")
            el.set(qn("xml:space"), "preserve")
            el.text = text
        else:
            el = OxmlElement("w:fldChar")
            el.set(qn("w:fldCharType"), tag)
        run._r.append(el)
        if tag == "separate":
            t = OxmlElement("w:t")
            t.text = "1"
            run._r.append(t)
    _set_font(run, 10)


def shade(cell, fill: str) -> None:
    """Background colour for a table cell."""
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    tc_pr.append(shd)


def set_widths(table, widths: list[float]) -> None:
    """Fixed column widths that both Word and LibreOffice respect (gridCol + cell widths)."""
    table.autofit = False
    for i, w in enumerate(widths):
        table.columns[i].width = Inches(w)
    for row in table.rows:
        for i, w in enumerate(widths):
            row.cells[i].width = Inches(w)


class Report:
    """Builder for the assignment report."""

    def __init__(self, header: str, footer: str) -> None:
        self.doc = Document()
        self.headings: list[tuple[str, int]] = []
        self._fig = 0
        self._tab = 0
        styles = self.doc.styles
        normal = styles["Normal"]
        normal.font.name = FONT
        normal.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
        normal.font.size = Pt(12)
        pf = normal.paragraph_format
        pf.line_spacing = 1.0
        pf.space_after = Pt(6)
        pf.space_before = Pt(0)
        for name, size in (("Heading 1", 18), ("Heading 2", 16), ("Heading 3", 14)):
            st = styles[name]
            st.font.name = FONT
            st.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
            st.font.size = Pt(size)
            st.font.bold = True
            st.font.color.rgb = RGBColor(0, 0, 0)
            st.paragraph_format.space_before = Pt(12 if name == "Heading 1" else 8)
            st.paragraph_format.space_after = Pt(6)
            st.paragraph_format.keep_with_next = True
        sec = self.doc.sections[0]
        sec.orientation = WD_ORIENT.PORTRAIT
        sec.page_width, sec.page_height = Inches(8.5), Inches(11)
        for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
            setattr(sec, side, Inches(1))
        sec.different_first_page_header_footer = False
        hp = sec.header.paragraphs[0]
        hp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _set_font(hp.add_run(header), 10)
        fp = sec.footer.paragraphs[0]
        fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _set_font(fp.add_run(footer + "    Page "), 10)
        _field(fp, "PAGE")
        _set_font(fp.add_run(" of "), 10)
        _field(fp, "NUMPAGES")

    # ------------------------------------------------------------- text
    def h1(self, text: str) -> None:
        self.headings.append((text, 1))
        self.doc.add_heading(text, level=1)

    def h2(self, text: str) -> None:
        self.headings.append((text, 2))
        self.doc.add_heading(text, level=2)

    def h3(self, text: str) -> None:
        self.doc.add_heading(text, level=3)

    def p(
        self,
        text: str,
        indent: bool = True,
        bold_lead: str | None = None,
        size: float = 12,
        align=WD_ALIGN_PARAGRAPH.JUSTIFY,
    ) -> None:
        """Body paragraph; ``bold_lead`` is printed in bold before the text."""
        para = self.doc.add_paragraph()
        para.alignment = align
        if indent:
            para.paragraph_format.first_line_indent = Inches(0.5)
        if bold_lead:
            _set_font(para.add_run(bold_lead + " "), size, True)
        _set_font(para.add_run(text), size)

    def bullets(self, items: list[str], style: str = "List Bullet") -> None:
        for item in items:
            para = self.doc.add_paragraph(style=style)
            para.paragraph_format.space_after = Pt(2)
            if item.startswith("**") and "**" in item[2:]:
                lead, rest = item[2:].split("**", 1)
                _set_font(para.add_run(lead), 12, True)
                _set_font(para.add_run(rest), 12)
            else:
                _set_font(para.add_run(item), 12)

    def numbered(self, items: list[str]) -> None:
        self.bullets(items, style="List Number")

    def code(self, text: str, caption: str | None = None) -> None:
        """Monospaced block in a shaded single-cell table."""
        table = self.doc.add_table(rows=1, cols=1)
        table.style = "Table Grid"
        cell = table.cell(0, 0)
        shade(cell, "F2F2F2")
        para = cell.paragraphs[0]
        para.paragraph_format.space_after = Pt(0)
        lines = text.rstrip("\n").split("\n")
        for i, line in enumerate(lines):
            run = para.add_run(line)
            _set_font(run, 7.5, name=MONO)
            if i < len(lines) - 1:
                run.add_break()
        if caption:
            self.caption(caption, kind="Listing")
        else:
            self.doc.add_paragraph().paragraph_format.space_after = Pt(2)

    def caption(self, text: str, kind: str = "Table") -> None:
        para = self.doc.add_paragraph()
        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        para.paragraph_format.space_after = Pt(8)
        _set_font(para.add_run(text), 10, False)
        para.runs[0].italic = True

    # ------------------------------------------------------------ tables
    def table(
        self,
        header: list[str],
        rows: list[list[object]],
        caption: str | None = None,
        widths: list[float] | None = None,
        size: float = 9,
    ) -> None:
        table = self.doc.add_table(rows=1, cols=len(header))
        table.style = "Table Grid"
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        for i, text in enumerate(header):
            cell = table.rows[0].cells[i]
            shade(cell, HEADER_FILL)
            cell.paragraphs[0].paragraph_format.space_after = Pt(0)
            _set_font(cell.paragraphs[0].add_run(str(text)), size, True)
        for row in rows:
            cells = table.add_row().cells
            for i, value in enumerate(row):
                para = cells[i].paragraphs[0]
                para.paragraph_format.space_after = Pt(0)
                text = "" if value is None else str(value)
                bold = text.startswith("**") and text.endswith("**")
                _set_font(para.add_run(text.strip("*") if bold else text), size, bold)
        rpr = table.rows[0]._tr.get_or_add_trPr()
        hdr = OxmlElement("w:tblHeader")
        hdr.set(qn("w:val"), "true")
        rpr.append(hdr)
        if widths:
            set_widths(table, widths)
        if caption:
            self._tab += 1
            self.caption(f"Table {self._tab}. {caption}")
        else:
            self.doc.add_paragraph().paragraph_format.space_after = Pt(2)

    def figure(self, path: Path, caption: str, width: float = 6.3) -> None:
        self.doc.add_picture(str(path), width=Inches(width))
        self.doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
        self._fig += 1
        self.caption(f"Figure {self._fig}. {caption}", kind="Figure")

    def page_break(self) -> None:
        self.doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    def centered(self, text: str, size: float = 12, bold: bool = False, space: float = 6) -> None:
        para = self.doc.add_paragraph()
        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        para.paragraph_format.space_after = Pt(space)
        _set_font(para.add_run(text), size, bold)

    def toc(self, entries: list[tuple[str, int, int]]) -> None:
        """Static contents list: (title, level, page). Pages come from a first-pass PDF."""
        for title, level, page in entries:
            para = self.doc.add_paragraph()
            para.paragraph_format.space_after = Pt(1)
            para.paragraph_format.left_indent = Inches(0.3 * (level - 1))
            para.paragraph_format.tab_stops.add_tab_stop(
                Inches(6.5), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS
            )
            _set_font(
                para.add_run(f"{title}\t{page if page else ''}"),
                11 if level > 1 else 12,
                level == 1,
            )

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.doc.save(str(path))


def _cell_text(
    cell,
    text: str,
    size: float,
    bold: bool = False,
    color: str | None = None,
    align=WD_ALIGN_PARAGRAPH.LEFT,
) -> None:
    para = cell.paragraphs[0]
    para.alignment = align
    para.paragraph_format.space_after = Pt(1)
    for i, line in enumerate(text.split("\n")):
        if i:
            para = cell.add_paragraph()
            para.alignment = align
            para.paragraph_format.space_after = Pt(1)
        run = para.add_run(line)
        _set_font(run, size, bold)
        if color:
            run.font.color.rgb = RGBColor.from_string(color)


def _bottom_border(cell, color: str = "BFC8BC") -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    borders = OxmlElement("w:tcBorders")
    bottom = OxmlElement("w:bottom")
    for key, val in (("w:val", "single"), ("w:sz", "4"), ("w:color", color)):
        bottom.set(qn(key), val)
    borders.append(bottom)
    tc_pr.append(borders)


def cover_cards(report: Report, left: tuple[str, str], right: tuple[str, str]) -> None:
    """Two side-by-side shaded cards: (title, body) each."""
    table = report.doc.add_table(rows=1, cols=2)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_widths(table, [3.2, 3.2])
    for cell, (title, body) in zip(table.rows[0].cells, (left, right), strict=True):
        shade(cell, "EEF4EC")
        _cell_text(cell, title.upper(), 9, True, "2F6B3A")
        para = cell.add_paragraph()
        para.paragraph_format.space_after = Pt(1)
        _cell_text_append(para, body)
    report.doc.add_paragraph().paragraph_format.space_after = Pt(2)


def _cell_text_append(para, body: str) -> None:
    lines = body.split("\n")
    for i, line in enumerate(lines):
        bold = line.startswith("**")
        run = para.add_run(line.strip("*"))
        _set_font(run, 12 if bold else 11, bold)
        if i < len(lines) - 1:
            run.add_break()


def kv_list(report: Report, rows: list[tuple[str, str]]) -> None:
    """Borderless label/value list with thin rules, used on the cover."""
    table = report.doc.add_table(rows=0, cols=2)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    for label, value in rows:
        cells = table.add_row().cells
        _cell_text(cells[0], label, 10, True, "2F6B3A")
        _cell_text(cells[1], value, 11)
        for c in cells:
            _bottom_border(c)
    set_widths(table, [2.0, 4.4])
