from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.graphics.shapes import Drawing, Line, PolyLine
from reportlab.platypus import HRFlowable, KeepInFrame, KeepTogether, LongTable, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from config import settings
from models import SUBJECTS, ResultPdfRequest
from report_dates import format_report_date


def result_mark(selected: str | None, is_correct: bool) -> Drawing:
    mark = Drawing(13, 12)
    if selected is None:
        mark.add(Line(3, 6, 10, 6, strokeColor=colors.HexColor("#64748b"), strokeWidth=1.5))
    elif is_correct:
        mark.add(PolyLine([1, 6, 5, 2, 12, 10], strokeColor=colors.HexColor("#166534"), strokeWidth=1.8))
    else:
        red = colors.HexColor("#b91c1c")
        mark.add(Line(2, 2, 11, 10, strokeColor=red, strokeWidth=1.8))
        mark.add(Line(2, 10, 11, 2, strokeColor=red, strokeWidth=1.8))
    return mark


def result_section(result: ResultPdfRequest, available_width: float, *, compact: bool) -> list:
    cell_style = ParagraphStyle("Result Cell", fontSize=10, leading=14)
    header_style = ParagraphStyle(
        "Result Table Header", parent=cell_style, fontName="Helvetica-Bold", textColor=colors.white,
    )

    attempted = sum(answer.selected_option is not None for answer in result.answers)
    correct = sum(answer.selected_option is not None and answer.is_correct for answer in result.answers)
    score = correct / len(result.answers) * 100
    summary = Paragraph(
        f"<nobr><b>Student Name:</b> {escape(result.student_name)}"
        f" &nbsp; | &nbsp; <b>Board:</b> {escape(result.board or 'Not recorded')}"
        f" &nbsp; | &nbsp; <b>Subject:</b> {escape(', '.join(result.subjects) or 'Not recorded')}"
        f" &nbsp; | &nbsp; <b>Questions Attempted:</b> {attempted} / {len(result.answers)}"
        f" &nbsp; | &nbsp; <b>Correct Answers:</b> {correct}"
        f" &nbsp; | &nbsp; <b>Score:</b> {score:.1f}%"
        f" &nbsp; | &nbsp; <b>Contact number:</b> {escape(result.contact_number or 'Not recorded')}</nobr>",
        cell_style,
    )
    rows = [[Paragraph(label, header_style) for label in ("Question", "Selected Option", "Correct Option", "Result")]]
    for index, answer in enumerate(result.answers, start=1):
        rows.append([
            Paragraph(f"<b>{index}.</b> {escape(answer.question)}", cell_style),
            Paragraph(escape(answer.selected_option or "Unanswered"), cell_style),
            Paragraph(escape(answer.correct_option or "Unavailable"), cell_style),
            result_mark(answer.selected_option, answer.is_correct),
        ])

    table = LongTable(
        rows,
        colWidths=[available_width * fraction for fraction in (0.46, 0.23, 0.23, 0.08)],
        repeatRows=1,
        splitInRow=1,
    )
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e3a5f")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (-1, 1), (-1, -1), "CENTER"),
        ("TOPPADDING", (0, 0), (-1, -1), 4 if compact else 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4 if compact else 7),
    ]))
    return [KeepInFrame(available_width, 18, [summary], mode="shrink"), Spacer(1, 14), table]


def draw_result_header(canvas, document) -> None:
    canvas.saveState()
    canvas.setFont("Helvetica-Bold", 20)
    canvas.drawString(document.leftMargin + 6, document.pagesize[1] - 24, settings.brand_name_sug)
    canvas.restoreState()


def build_results_pdf(results: list[ResultPdfRequest], *, subject_headings: bool = False) -> bytes:
    output = BytesIO()
    document = SimpleDocTemplate(
        output, pagesize=landscape(A4), title="Test Results" if subject_headings else "Test Result",
        leftMargin=30, rightMargin=30, topMargin=30, bottomMargin=30,
    )
    heading_style = ParagraphStyle("Subject Result Heading", fontName="Helvetica-Bold", fontSize=17, leading=22)
    content = []
    for index, result in enumerate(results):
        if index:
            content.append(PageBreak())
        if subject_headings:
            subject = ", ".join(result.subjects) or "Subject result"
            if result.test_date:
                subject += f" | {result.test_date:%d/%m/%Y}"
            content.extend((Paragraph(escape(subject), heading_style), Spacer(1, 8)))
        content.extend(result_section(result, document.width - 12, compact=subject_headings))
    document.build(content, onFirstPage=draw_result_header, onLaterPages=draw_result_header)
    return output.getvalue()


def build_result_pdf(result: ResultPdfRequest) -> bytes:
    return build_results_pdf([result])


def build_ranks_pdf(subject: str, ranks: list[dict]) -> bytes:
    output = BytesIO()
    title = f"Ranks sheet of {subject}"
    document = SimpleDocTemplate(
        output, pagesize=A4, title=title,
        leftMargin=30, rightMargin=30, topMargin=30, bottomMargin=30,
    )
    width = document.width - 12
    title_style = ParagraphStyle("Ranks Title", fontName="Helvetica-Bold", fontSize=17, leading=22)
    cell_style = ParagraphStyle("Rank Cell", fontSize=10, leading=14)
    header_style = ParagraphStyle(
        "Rank Header", parent=cell_style, fontName="Helvetica-Bold", textColor=colors.white,
    )
    labels = ("Candidate name", "Father's name", "Email ID", "Contact number", "Rank")
    columns = ("candidate_name", "father_name", "email_id", "contact_number", "rank")
    rows = [[Paragraph(label, header_style) for label in labels]]
    sorted_ranks = sorted(ranks, key=lambda candidate: (candidate["candidate_name"].casefold(), candidate.get("father_name", "").casefold()))
    rows.extend([Paragraph(escape(str(candidate.get(column, ""))), cell_style) for column in columns] for candidate in sorted_ranks)
    table = LongTable(
        rows, colWidths=[width * fraction for fraction in (0.24, 0.22, 0.26, 0.19, 0.09)], repeatRows=1,
    )
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e3a5f")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    content = [Paragraph(escape(title), title_style), Spacer(1, 14), table]
    if not ranks:
        content.extend((Spacer(1, 10), Paragraph("No candidates qualified.", cell_style)))
    document.build(content)
    return output.getvalue()


def build_challenge_ranks_pdf(passed: list[dict], failed: list[dict]) -> bytes:
    output = BytesIO()
    document = SimpleDocTemplate(
        output, pagesize=landscape(A4), title="Challenge Rank Sheet",
        leftMargin=30, rightMargin=30, topMargin=30, bottomMargin=30,
    )
    title = ParagraphStyle("Challenge Rank Title", fontName="Helvetica-Bold", fontSize=20, leading=25)
    section = ParagraphStyle(
        "Challenge Rank Group", fontName="Helvetica-Bold", fontSize=13, leading=17, spaceBefore=10,
        spaceAfter=7, keepWithNext=True, textColor=colors.HexColor("#1e3a5f"),
    )
    candidate_style = ParagraphStyle("Rank Candidate", fontName="Helvetica-Bold", fontSize=11, leading=15)
    detail = ParagraphStyle("Rank Candidate Details", fontSize=10, leading=14)
    remaining = len(passed) + len(failed)
    content = [
        Paragraph("Challenge Rank Sheet", title),
        Spacer(1, 6),
        Paragraph(
            f"<b>Total students who took the test:</b> {remaining}"
            f" &nbsp; | &nbsp; <b>Passed candidates:</b> {len(passed)}"
            f" &nbsp; | &nbsp; <b>Failed candidates:</b> {len(failed)}", detail,
        ),
    ]
    for label, candidates in (("Passed candidates", passed), ("Failed candidates", failed)):
        content.append(Paragraph(label, section))
        if not candidates:
            content.append(Paragraph("No candidates.", detail))
        for candidate in candidates:
            remaining -= 1
            header = (
                f"{escape(candidate['candidate_name'])} &nbsp; | &nbsp; "
                f"Father's name: {escape(candidate['father_name'] or 'Not recorded')} &nbsp; | &nbsp; "
                f"Test date: {escape(format_report_date(candidate['test_date']))} &nbsp; | &nbsp; "
                f"Contact number: {escape(candidate.get('contact_number') or 'Not recorded')}"
            )
            cells = []
            for subject in SUBJECTS:
                score = candidate["scores"].get(subject)
                value = f"{score:g}%" if score is not None else "Not taken"
                cells.append(Paragraph(f"<b>{escape(subject)}:</b> {value}", detail))
            scores = Table([cells], colWidths=[(document.width - 12) / len(cells)] * len(cells))
            scores.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0)]))
            group = [Paragraph(header, candidate_style), scores]
            if remaining:
                group.append(HRFlowable(width="100%", color=colors.HexColor("#94a3b8"), thickness=0.5, spaceBefore=4, spaceAfter=6))
            content.append(KeepTogether(group))
    document.build(content)
    return output.getvalue()


def build_remarks_pdf(remarks) -> bytes:
    output = BytesIO()
    document = SimpleDocTemplate(
        output, pagesize=landscape(A4), title="Candidate Remarks",
        leftMargin=30, rightMargin=30, topMargin=30, bottomMargin=30,
    )
    title = ParagraphStyle("Remarks Title", fontName="Helvetica-Bold", fontSize=20, leading=24)
    body = ParagraphStyle("Remark Cell", fontSize=10, leading=14)
    header = ParagraphStyle("Remark Header", parent=body, fontName="Helvetica-Bold", textColor=colors.white)
    rows = [[Paragraph(label, header) for label in ("Name", "Contact number", "Submission date (UTC)", "Remarks")]]
    for remark in remarks:
        rows.append([
            Paragraph(escape(format_report_date(remark[column]) if column == "submission_date" else remark[column]).replace("\n", "<br/>"), body)
            for column in ("name", "contactnumber", "submission_date", "remarks")
        ])
    table = LongTable(
        rows, colWidths=[(document.width - 12) * fraction for fraction in (0.14, 0.12, 0.14, 0.60)],
        repeatRows=1, splitInRow=1,
    )
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e3a5f")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    content = [Paragraph("Candidate Remarks", title), Spacer(1, 14), table]
    if not remarks:
        content.extend((Spacer(1, 10), Paragraph("No remarks submitted.", body)))
    document.build(content)
    return output.getvalue()
