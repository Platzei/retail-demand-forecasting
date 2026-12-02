"""Build the report with its retained title page and department formatting.

Requires python-docx. Refresh Word fields and review the PDF after building.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import re
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION_START
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
TEXT_WIDTH_CM = 17
UNNUMBERED = {"Введение", "Заключение", "Список источников"}


def plain(text):
    return re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", text).replace("`", "").replace("**", "")


def element(tag, **attributes):
    node = OxmlElement(f"w:{tag}")
    for name, value in attributes.items():
        node.set(qn(f"w:{name}"), str(value))
    return node


def set_font(style, size, *, bold=False, italic=False):
    style.font.name = "Times New Roman"
    style.font.size = Pt(size)
    style.font.bold, style.font.italic = bold, italic
    style.font.color.rgb = RGBColor(0, 0, 0)
    style.font.all_caps = False
    for fonts in style._element.xpath(".//w:rFonts"):
        for attribute in list(fonts.attrib):
            if "theme" in attribute.lower():
                del fonts.attrib[attribute]
        for name in ("ascii", "hAnsi", "eastAsia", "cs"):
            fonts.set(qn(f"w:{name}"), "Times New Roman")
    for border in style._element.xpath(".//w:pBdr"):
        border.getparent().remove(border)


def make_style(doc, name, base="Normal"):
    if name not in doc.styles:
        style = doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
        style.base_style = doc.styles[base]
    return doc.styles[name]


def configure_styles(doc):
    set_font(doc.styles["Normal"], 14)
    normal = doc.styles["Normal"].paragraph_format
    normal.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    normal.first_line_indent = Cm(1.25)
    normal.left_indent = normal.right_indent = Cm(0)
    normal.line_spacing = 1.5
    normal.space_before = normal.space_after = Pt(0)
    normal.widow_control = True
    set_font(doc.styles["Title"], 16, bold=True)
    for level, size in ((1, 18), (2, 16)):
        style = doc.styles[f"Heading {level}"]
        set_font(style, size, bold=True)
        fmt = style.paragraph_format
        fmt.alignment = WD_ALIGN_PARAGRAPH.LEFT
        fmt.left_indent = Cm(1.25)
        fmt.first_line_indent = fmt.right_indent = Cm(0)
        fmt.space_before = Pt(0) if level == 1 else Cm(1.5)
        fmt.space_after = Cm(1)
        fmt.line_spacing = 1.5
        fmt.keep_with_next = fmt.widow_control = True
        fmt.page_break_before = level == 1
        ppr = style._element.get_or_add_pPr()
        for num in ppr.findall(qn("w:numPr")):
            ppr.remove(num)
        outline = ppr.find(qn("w:outlineLvl"))
        if outline is None:
            ppr.append(element("outlineLvl", val=level - 1))
        else:
            outline.set(qn("w:val"), str(level - 1))
        numbered = make_style(doc, f"Numbered Heading {level}", f"Heading {level}")
        set_font(numbered, size, bold=True)
    contents = make_style(doc, "Report Contents Title")
    set_font(contents, 18, bold=True)
    fmt = contents.paragraph_format
    fmt.alignment = WD_ALIGN_PARAGRAPH.CENTER
    fmt.first_line_indent = fmt.left_indent = Cm(0)
    fmt.space_before, fmt.space_after = Pt(0), Cm(1)
    fmt.keep_with_next = True
    for level in (1, 2):
        style = make_style(doc, f"toc {level}")
        style._element.set(qn("w:customStyle"), "0")
        set_font(style, 14)
        fmt = style.paragraph_format
        fmt.alignment = WD_ALIGN_PARAGRAPH.LEFT
        fmt.left_indent = fmt.first_line_indent = fmt.right_indent = Cm(0)
        fmt.space_before = fmt.space_after = Pt(0)
        fmt.line_spacing = 1.5
        fmt.keep_with_next = fmt.page_break_before = False
        fmt.tab_stops.clear_all()
        fmt.tab_stops.add_tab_stop(Cm(TEXT_WIDTH_CM), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
    for name, bold, italic, alignment, before, after in (
        ("Table Caption", False, True, WD_ALIGN_PARAGRAPH.LEFT, 17, 0),
        ("Figure Caption", True, False, WD_ALIGN_PARAGRAPH.CENTER, 0, 17),
        ("Report Figure", False, False, WD_ALIGN_PARAGRAPH.CENTER, 0, 0),
    ):
        style = make_style(doc, name)
        set_font(style, 12, bold=bold, italic=italic)
        fmt = style.paragraph_format
        fmt.alignment = alignment
        fmt.first_line_indent = fmt.left_indent = fmt.right_indent = Cm(0)
        fmt.space_before, fmt.space_after = Pt(before), Pt(after)
        fmt.line_spacing = 1
        fmt.keep_with_next = name != "Figure Caption"
    style = make_style(doc, "Report Reference")
    set_font(style, 14)
    fmt = style.paragraph_format
    fmt.alignment = WD_ALIGN_PARAGRAPH.LEFT
    fmt.left_indent, fmt.first_line_indent = Cm(1.25), Cm(-1.25)
    fmt.tab_stops.add_tab_stop(Cm(1.25))


def configure_numbering(doc):
    numbering = doc.part.numbering_part.element
    abstract_id = max((int(x.get(qn("w:abstractNumId"))) for x in numbering.findall(qn("w:abstractNum"))), default=-1) + 1
    num_id = max((int(x.get(qn("w:numId"))) for x in numbering.findall(qn("w:num"))), default=0) + 1
    abstract = element("abstractNum", abstractNumId=abstract_id)
    abstract.append(element("multiLevelType", val="multilevel"))
    for level in (0, 1):
        lvl = element("lvl", ilvl=level)
        for tag, value in (("start", 1), ("numFmt", "decimal"), ("pStyle", doc.styles[f"Numbered Heading {level + 1}"].style_id), ("suff", "space"), ("lvlText", "%1" if level == 0 else "%1.%2"), ("lvlJc", "left")):
            lvl.append(element(tag, val=value))
        ppr = element("pPr")
        ppr.append(element("ind", left=709, hanging=0))
        lvl.append(ppr)
        abstract.append(lvl)
    numbering.append(abstract)
    num = element("num", numId=num_id)
    num.append(element("abstractNumId", val=abstract_id))
    numbering.append(num)
    for level in (0, 1):
        ppr = doc.styles[f"Numbered Heading {level + 1}"]._element.get_or_add_pPr()
        for old in ppr.findall(qn("w:numPr")):
            ppr.remove(old)
        numpr = element("numPr")
        numpr.append(element("ilvl", val=level))
        numpr.append(element("numId", val=num_id))
        ppr.append(numpr)
    return num_id


def numbered_heading(doc, text, level, num_id):
    p = doc.add_paragraph(text, f"Numbered Heading {level}")
    numpr = element("numPr")
    numpr.append(element("ilvl", val=level - 1))
    numpr.append(element("numId", val=num_id))
    p._p.get_or_add_pPr().append(numpr)
    return p


def page_layout(section):
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.top_margin = section.bottom_margin = Cm(2)
    section.left_margin, section.right_margin = Cm(3), Cm(1)
    section.gutter, section.footer_distance = Cm(0), Cm(1)
    section.different_first_page_header_footer = False


def field(paragraph, instruction):
    for tag, value in (("begin", None), (None, instruction), ("separate", None), ("end", None)):
        run = OxmlElement("w:r")
        if tag:
            child = element("fldChar", fldCharType=tag)
        else:
            child = OxmlElement("w:instrText")
            child.set(qn("xml:space"), "preserve")
            child.text = value
        run.append(child)
        paragraph._p.append(run)


def table(doc, values, widths):
    result = doc.add_table(rows=1, cols=len(values[0]))
    result.alignment = WD_TABLE_ALIGNMENT.CENTER
    result.autofit = False
    for column, width in zip(result.columns, widths):
        column.width = Cm(width)
    for row_index, data in enumerate(values):
        row = result.rows[0] if row_index == 0 else result.add_row()
        for i, (cell, value) in enumerate(zip(row.cells, data)):
            cell.width = Cm(widths[i])
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            cell.text = str(value)
            properties = cell._tc.get_or_add_tcPr()
            margins = element("tcMar")
            for side in ("top", "bottom", "left", "right"):
                margins.append(element(side, w=55 if side in ("top", "bottom") else 75, type="dxa"))
            properties.append(margins)
            borders = element("tcBorders")
            for side in ("top", "left", "bottom", "right"):
                borders.append(element(side, val="single", sz=4, color="000000"))
            properties.append(borders)
            for p in cell.paragraphs:
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER if row_index == 0 or (i > 0 and len(str(value)) < 15) else WD_ALIGN_PARAGRAPH.LEFT
                fmt = p.paragraph_format
                fmt.first_line_indent = fmt.left_indent = fmt.right_indent = Cm(0)
                fmt.space_before = fmt.space_after = Pt(0)
                fmt.line_spacing = 1
                fmt.keep_with_next = row_index < len(values) - 1
                for run in p.runs:
                    run.font.name, run.font.size = "Times New Roman", Pt(11)
                    run.bold = row_index == 0
                    run.font.color.rgb = RGBColor(0, 0, 0)
        if row_index == 0:
            row._tr.get_or_add_trPr().append(element("tblHeader"))
        row._tr.get_or_add_trPr().append(element("cantSplit"))
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--diagram", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "deliverables" / "report.docx")
    args = parser.parse_args()
    doc = Document(ROOT / "docs" / "report-title.docx")
    configure_styles(doc)
    num_id = configure_numbering(doc)
    page_layout(doc.sections[0])
    section = doc.add_section(WD_SECTION_START.NEW_PAGE)
    page_layout(section)
    section.footer.is_linked_to_previous = False
    p = doc.add_paragraph("СОДЕРЖАНИЕ", "Report Contents Title")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.left_indent = Cm(0)
    p.paragraph_format.page_break_before = False
    p._p.get_or_add_pPr().append(element("outlineLvl", val=9))
    field(doc.add_paragraph(), 'TOC \\o "1-2" \\h \\z \\u')
    section = doc.add_section(WD_SECTION_START.NEW_PAGE)
    page_layout(section)
    section.footer.is_linked_to_previous = False
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer.paragraph_format.first_line_indent = Cm(0)
    footer.paragraph_format.line_spacing = 1
    for run in footer.runs:
        run.text = ""
    field(footer, "PAGE")
    for r in footer._p.findall(qn("w:r")):
        rpr = element("rPr")
        rpr.append(element("rFonts", ascii="Times New Roman", hAnsi="Times New Roman"))
        rpr.append(element("sz", val=22))
        r.insert(0, rpr)
    source = (ROOT / "docs" / "report.md").read_text(encoding="utf-8").splitlines()
    i, references, after_table = 0, False, False
    while i < len(source):
        line = source[i].strip()
        i += 1
        if not line or line.startswith("# "):
            continue
        if line.startswith("### "):
            numbered_heading(doc, line[4:], 2, num_id)
        elif line.startswith("## "):
            title = line[3:]
            p = doc.add_paragraph(title.upper(), "Heading 1") if title in UNNUMBERED else numbered_heading(doc, title.upper(), 1, num_id)
            references = title == "Список источников"
            if title == "Введение":
                p.paragraph_format.page_break_before = False
            if title == "Список источников":
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p.paragraph_format.left_indent = Cm(0)
        elif re.match(r"^Таблица \d+\.\d+ — ", line):
            doc.add_paragraph(line, "Table Caption")
        elif line.startswith("!["):
            image = args.diagram or ROOT / "docs" / "architecture.png"
            if not image.exists():
                raise FileNotFoundError(image)
            p = doc.add_paragraph(style="Report Figure")
            p.add_run().add_picture(str(image), width=Cm(TEXT_WIDTH_CM))
            doc.add_paragraph("Рисунок 1.1 — Основные компоненты и поток данных", "Figure Caption")
        elif line.startswith("|"):
            rows = [line]
            while i < len(source) and source[i].strip().startswith("|"):
                rows.append(source[i].strip())
                i += 1
            values = [[plain(cell.strip()) for cell in row.strip("|").split("|")] for row in rows if not re.fullmatch(r"[| :\-]+", row)]
            if len(values[0]) == 6:
                widths = [3.0, 4.0, 2.1, 2.1, 2.7, 3.1]
            elif len(values[0]) == 4:
                widths = [5.5, 3.7, 3.7, 4.1]
            elif len(values[0]) == 2:
                widths = [9, 8]
            elif "Прогноз, шт." in values[0]:
                widths = [5.5, 4.0, 7.5]
            else:
                widths = [3.4, 7.9, 5.7]
            table(doc, values, widths)
            after_table = True
        else:
            if references:
                line = re.sub(r"^(\d+)\. ", r"\1.\t", plain(line))
            p = doc.add_paragraph(plain(line), "Report Reference" if references else "Normal")
            if after_table:
                p.paragraph_format.space_before = Pt(17)
                after_table = False
    doc.settings.element.append(element("updateFields", val="true"))
    doc.core_properties.title = "Итоговый отчёт по проекту Прогнозирование продаж в розничной торговле"
    doc.core_properties.created = datetime.now(timezone.utc)
    doc.core_properties.author = "Зайцев Платон Геннадьевич"
    doc.core_properties.subject = "Прогнозно-аналитические системы"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    doc.save(args.output)
    print(args.output)


if __name__ == "__main__":
    main()
