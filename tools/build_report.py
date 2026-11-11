"""Build the project report from its Markdown source and architecture image.

Requires python-docx. Rendering is a separate review step.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


ROOT = Path(__file__).resolve().parents[1]


def plain(text):
    return re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", text).replace("`", "").replace("**", "")


def table(doc, values, widths=None):
    result = doc.add_table(rows=1, cols=len(values[0]))
    result.autofit = False
    widths = widths or [6.5 / len(values[0])] * len(values[0])
    for column, width in zip(result.columns, widths):
        column.width = Inches(width)
    for row_index, data in enumerate(values):
        cells = result.rows[0].cells if row_index == 0 else result.add_row().cells
        for i, (cell, value) in enumerate(zip(cells, data)):
            cell.width = Inches(widths[i])
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            cell.text = str(value)
            properties = cell._tc.get_or_add_tcPr()
            shading = OxmlElement("w:shd")
            shading.set(qn("w:fill"), "244C5D" if row_index == 0 else ("F3F6F7" if row_index % 2 == 0 else "FFFFFF"))
            properties.append(shading)
            margins = OxmlElement("w:tcMar")
            for side in ("top", "left", "bottom", "right"):
                margin = OxmlElement(f"w:{side}")
                margin.set(qn("w:w"), "90")
                margin.set(qn("w:type"), "dxa")
                margins.append(margin)
            properties.append(margins)
            borders = OxmlElement("w:tcBorders")
            for side in ("top", "left", "bottom", "right"):
                border = OxmlElement(f"w:{side}")
                for name, val in (("val", "single"), ("sz", "4"), ("color", "D9D9D9")):
                    border.set(qn(f"w:{name}"), val)
                borders.append(border)
            properties.append(borders)
            for paragraph in cell.paragraphs:
                paragraph.paragraph_format.space_after = Pt(3)
                paragraph.paragraph_format.space_before = Pt(3)
                paragraph.paragraph_format.line_spacing = 1.05
                if i > 0 and len(str(value)) < 15:
                    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
                for run in paragraph.runs:
                    run.font.size = Pt(10.5)
                    run.bold = row_index == 0
                    run.font.color.rgb = RGBColor.from_string("FFFFFF" if row_index == 0 else "000000")
        if row_index == 0:
            flag = OxmlElement("w:tblHeader")
            result.rows[0]._tr.get_or_add_trPr().append(flag)
        no_split = OxmlElement("w:cantSplit")
        result.rows[row_index]._tr.get_or_add_trPr().append(no_split)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--diagram", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "deliverables" / "report.docx")
    args = parser.parse_args()
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Inches(8.5), Inches(11)
    section.top_margin = section.bottom_margin = Inches(0.8)
    section.left_margin = section.right_margin = Inches(1)
    section.different_first_page_header_footer = True
    for name in ("Normal", "Title", "Heading 1", "Heading 2"):
        style = doc.styles[name]
        style.font.name = "Times New Roman"
        style.font.color.rgb = RGBColor(0, 0, 0)
        style.font.size = Pt({"Normal": 12, "Title": 22, "Heading 1": 16, "Heading 2": 13}[name])
        for fonts in style._element.xpath(".//w:rFonts"):
            for attribute in list(fonts.attrib):
                if "theme" in attribute.lower():
                    del fonts.attrib[attribute]
        for border in style._element.xpath(".//w:pBdr"):
            border.getparent().remove(border)
    normal = doc.styles["Normal"].paragraph_format
    normal.line_spacing = 1.25
    normal.space_after = Pt(7)
    normal.widow_control = True
    for name in ("Heading 1", "Heading 2"):
        doc.styles[name].paragraph_format.keep_with_next = True
        doc.styles[name].paragraph_format.space_before = Pt(15)
        doc.styles[name].paragraph_format.space_after = Pt(8)
    for text in ("Проектная работа", "по дисциплине «Прогнозно-аналитические системы»", "Профиль «Управление данными»"):
        paragraph = doc.add_paragraph(text)
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph().paragraph_format.space_after = Pt(55)
    paragraph = doc.add_paragraph("Прогнозирование продаж\nв розничной торговле", "Title")
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph("Отчёт по разработке программного прототипа").alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph().paragraph_format.space_after = Pt(50)
    for text in ("Выполнил: Зайцев Платон Геннадьевич", "Группа ИНБО-22-23", "Старший преподаватель Приходько Н.А."):
        doc.add_paragraph(text).alignment = WD_ALIGN_PARAGRAPH.RIGHT
    doc.add_paragraph().paragraph_format.space_after = Pt(55)
    doc.add_paragraph("2026").alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_page_break()
    toc_title = doc.add_paragraph("Содержание")
    toc_title.runs[0].bold = True
    toc_title.runs[0].font.size = Pt(16)
    toc = doc.add_paragraph()
    for tag, value in (("begin", None), (None, 'TOC \\o "1-1" \\h \\z \\u'), ("separate", None), ("end", None)):
        run = OxmlElement("w:r")
        if tag:
            field = OxmlElement("w:fldChar")
            field.set(qn("w:fldCharType"), tag)
        else:
            field = OxmlElement("w:instrText")
            field.set(qn("xml:space"), "preserve")
            field.text = value
        run.append(field)
        toc._p.append(run)
    doc.add_page_break()
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)
    source = (ROOT / "docs" / "report.md").read_text(encoding="utf-8").splitlines()
    i = 0
    references_section = False
    while i < len(source):
        line = source[i].strip()
        i += 1
        if not line or line.startswith("# "):
            continue
        if line.startswith("## "):
            doc.add_heading(line[3:], level=1)
            references_section = line[3:] == "Источники"
        elif line.startswith("!["):
            image = args.diagram or ROOT / "docs" / "architecture.png"
            if image.exists():
                p = doc.add_paragraph()
                p.add_run().add_picture(str(image), width=Inches(6.5))
                p.paragraph_format.keep_with_next = True
                doc.add_paragraph("Рисунок 1. Основные компоненты и поток данных").alignment = WD_ALIGN_PARAGRAPH.CENTER
        elif line.startswith("|"):
            rows = [line]
            while i < len(source) and source[i].strip().startswith("|"):
                rows.append(source[i].strip())
                i += 1
            values = [[plain(cell.strip()) for cell in row.strip("|").split("|")] for row in rows
                      if not re.fullmatch(r"[| :\-]+", row)]
            if len(values[0]) == 6:
                widths = [1.5, 1.8, 0.75, 0.8, 0.85, 0.8]
            elif len(values[0]) == 2:
                widths = [2.4, 4.1]
            elif "Прогноз, шт." in values[0]:
                widths = [2.1, 1.5, 2.9]
            else:
                widths = [1.3, 3.1, 2.1]
            table(doc, values, widths)
        else:
            paragraph = doc.add_paragraph(plain(line))
            paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT if references_section else WD_ALIGN_PARAGRAPH.JUSTIFY
    doc.core_properties.title = "Прогнозирование продаж в розничной торговле"
    doc.core_properties.author = "Зайцев Платон Геннадьевич"
    doc.core_properties.subject = "Отчёт по дисциплине Прогнозно-аналитические системы"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    doc.save(args.output)
    print(args.output)


if __name__ == "__main__":
    main()
