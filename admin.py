import sqlite3
from datetime import datetime
from io import BytesIO
from secrets import compare_digest
from typing import Annotated, BinaryIO
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile

from defusedxml.common import DefusedXmlException
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates
from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import BaseModel, Field

from admin_password import AdminPasswordStore
from config import PROJECT_DIR, settings
from report_dates import parse_report_timestamp
from result_pdf import build_challenge_ranks_pdf, build_ranks_pdf, build_remarks_pdf
from sqlite_service import MINIMUM_RANK_PERCENTAGE, QUESTION_COLUMNS, quiz_store


PAGE_SIZE = 30
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_UNPACKED_BYTES = 100 * 1024 * 1024
MAX_QUESTION_ROWS = 50_000
XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
templates = Jinja2Templates(directory=PROJECT_DIR / "templates")
templates.env.globals["brand_name"] = settings.brand_name
basic_auth = HTTPBasic(realm="Assessment Admin")
password_store = AdminPasswordStore(quiz_store.database_file.with_suffix(".admin.sqlite3"))


def initial_admin_password() -> str:
    return settings.admin_password.get_secret_value() if settings.admin_password else ""


def require_admin(credentials: Annotated[HTTPBasicCredentials, Depends(basic_auth)]) -> None:
    record = password_store.read()
    initial_password = initial_admin_password()
    if record is None and not initial_password:
        raise HTTPException(status_code=503, detail="Admin access has not been configured.")
    username_matches = compare_digest(credentials.username.encode(), settings.admin_username.encode())
    if not (username_matches and password_store.verify(credentials.password, record, initial_password)):
        raise HTTPException(
            status_code=401, detail="Invalid admin credentials.",
            headers={"WWW-Authenticate": 'Basic realm="Assessment Admin"'},
        )


def require_admin_action(x_admin_action: Annotated[str | None, Header()] = None) -> None:
    # A cross-origin form cannot add this header, and the app does not allow cross-origin requests.
    if x_admin_action != "1":
        raise HTTPException(status_code=403, detail="Open the admin page to make this change.")


router = APIRouter(prefix="/admin", dependencies=[Depends(require_admin)])
write_dependencies = [Depends(require_admin_action)]


class SelectedQuestions(BaseModel):
    qids: list[str] = Field(min_length=1, max_length=50)


def read_questions(file: BinaryIO) -> list[tuple[str, ...]]:
    with ZipFile(file) as archive:
        if sum(entry.file_size for entry in archive.infolist()) > MAX_UNPACKED_BYTES:
            raise ValueError("The expanded workbook exceeds 100 MB.")
    file.seek(0)
    workbook = load_workbook(file, read_only=True, keep_links=False)
    try:
        if not workbook.worksheets:
            raise ValueError("The workbook has no worksheets.")
        sheet = next((sheet for sheet in workbook.worksheets if sheet.title.casefold() == "questions"), workbook.worksheets[0])
        if sheet.max_column and sheet.max_column > 100:
            raise ValueError("Keep the question worksheet to the listed columns.")
        if sheet.max_row and sheet.max_row > MAX_QUESTION_ROWS + 1:
            raise ValueError("A workbook can contain at most 50,000 question rows.")
        worksheet_rows = sheet.iter_rows()
        headers = [str(cell.value or "").strip().casefold() for cell in next(worksheet_rows, ())]
        while headers and not headers[-1]:
            headers.pop()
        expected = [column.casefold() for column in QUESTION_COLUMNS]
        if len(headers) != len(expected) or set(headers) != set(expected):
            raise ValueError("The first row must contain these columns: " + ", ".join(QUESTION_COLUMNS) + ".")
        indexes = [headers.index(column) for column in expected]
        rows = []
        seen_qids = set()
        for row_number, cells in enumerate(worksheet_rows, start=2):
            if not any(cell.value is not None for cell in cells):
                continue
            if len(rows) == MAX_QUESTION_ROWS:
                raise ValueError("A workbook can contain at most 50,000 questions.")
            values = []
            for index in indexes:
                cell = cells[index] if index < len(cells) else None
                if cell and cell.data_type in ("f", "e"):
                    raise ValueError(f"Row {row_number} contains a formula or an Excel error. Paste values instead.")
                values.append(str(cell.value).strip() if cell and cell.value is not None else "")
            qid, _, subject, question, *options, answer = values
            if not (qid and subject and question):
                raise ValueError(f"Row {row_number} needs a QID, Subject, and Question.")
            if qid in seen_qids:
                raise ValueError(f"Row {row_number} repeats a QID in the workbook.")
            answer = answer.upper()
            if answer not in ("A", "B", "C", "D") or not options["ABCD".index(answer)] or sum(bool(option) for option in options) < 2:
                raise ValueError(f"Row {row_number} needs at least two options and an Answer letter matching a filled option.")
            values[-1] = answer
            seen_qids.add(qid)
            rows.append(tuple(values))
        if not rows:
            raise ValueError("The workbook does not contain any questions.")
        return rows
    finally:
        workbook.close()


@router.get("", response_class=HTMLResponse)
def admin_page(
    request: Request,
    q: Annotated[str, Query(max_length=150)] = "",
    page: Annotated[int, Query(ge=1)] = 1,
    subject: str = "",
    board: str = "",
):
    search = q.strip()
    subject = subject.strip()
    board = board.strip()
    rows, total, page = quiz_store.list_questions(search, page, PAGE_SIZE, subject=subject, board=board)
    return templates.TemplateResponse(
        request=request, name="admin.html",
        context={
            "questions": rows, "total": total, "query": search,
            "subjects": quiz_store.get_available_subjects(), "subject": subject,
            "boards": quiz_store.get_available_boards(include_shared=True), "selected_board": board,
            "page": page, "pages": max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE),
        },
        headers={"Cache-Control": "no-store"},
    )


def ranked_subject(subject: str, subjects: list[str]) -> str:
    if not subject.strip():
        return subjects[0] if subjects else ""
    for candidate in subjects:
        if candidate.casefold() == subject.strip().casefold():
            return candidate
    raise HTTPException(status_code=404, detail="Subject not found.")


def ranks_for(subject: str) -> list[dict]:
    if not subject:
        return []
    return quiz_store.get_subject_ranks(subject, MINIMUM_RANK_PERCENTAGE)


@router.get("/ranks", response_class=HTMLResponse)
def ranks_page(request: Request, subject: str = ""):
    subjects = quiz_store.get_rank_subjects()
    selected_subject = ranked_subject(subject, subjects)
    return templates.TemplateResponse(
        request=request, name="ranks.html",
        context={
            "subjects": subjects, "subject": selected_subject, "ranks": ranks_for(selected_subject),
            "minimum_percentage": MINIMUM_RANK_PERCENTAGE,
        },
        headers={"Cache-Control": "no-store"},
    )


@router.get("/ranks/results")
def rank_results(subject: Annotated[str, Query(min_length=1)]):
    selected_subject = ranked_subject(subject, quiz_store.get_rank_subjects())
    return JSONResponse(
        {"subject": selected_subject, "ranks": ranks_for(selected_subject)},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/remarks.pdf")
def download_remarks():
    return Response(
        build_remarks_pdf(quiz_store.get_remarks_for_export()),
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="remarks.pdf"', "Cache-Control": "no-store"},
    )


@router.get("/ranks/pdf")
def download_ranks(subject: Annotated[str | None, Query(min_length=1)] = None):
    if subject is None:
        pdf = build_challenge_ranks_pdf(*quiz_store.get_challenge_report())
    else:
        selected_subject = ranked_subject(subject, quiz_store.get_rank_subjects())
        if not selected_subject:
            raise HTTPException(status_code=404, detail="Subject not found.")
        pdf = build_ranks_pdf(selected_subject, ranks_for(selected_subject))
    return Response(
        pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="ranks.pdf"', "Cache-Control": "no-store"},
    )


@router.post("/password", dependencies=write_dependencies)
def change_admin_password(
    current_password: Annotated[str, Form()],
    new_password: Annotated[str, Form()],
    confirm_password: Annotated[str, Form()],
):
    if new_password != confirm_password:
        raise HTTPException(status_code=422, detail="The new passwords do not match.")
    if not 12 <= len(new_password) <= 128 or any(not " " <= char <= "~" for char in new_password):
        raise HTTPException(status_code=422, detail="Use 12 to 128 characters from a standard English keyboard.")
    record = password_store.read()
    if not password_store.verify(current_password, record, initial_admin_password()):
        raise HTTPException(status_code=403, detail="The current password is incorrect.")
    if compare_digest(current_password.encode(), new_password.encode()):
        raise HTTPException(status_code=422, detail="Choose a password different from the current one.")
    if not password_store.replace(record, new_password):
        raise HTTPException(status_code=409, detail="The password changed. Sign in again before retrying.")
    return {"message": "Password changed. Sign in with your new password."}


@router.post("/questions/upload", dependencies=write_dependencies)
def upload_questions(workbook: Annotated[UploadFile, File()]):
    if not (workbook.filename or "").lower().endswith(".xlsx"):
        raise HTTPException(status_code=422, detail="Choose an Excel .xlsx file.")
    if (workbook.size or 0) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Choose an Excel file under 20 MB.")
    try:
        rows = read_questions(workbook.file)
    except (BadZipFile, InvalidFileException, ParseError, DefusedXmlException, KeyError, IndexError) as exc:
        raise HTTPException(status_code=422, detail="Could not read the workbook. Save it as an Excel .xlsx file.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        return {"added": quiz_store.add_questions(rows)}
    except sqlite3.IntegrityError as exc:
        if exc.sqlite_errorcode != sqlite3.SQLITE_CONSTRAINT_PRIMARYKEY:
            raise
        raise HTTPException(
            status_code=409,
            detail="A QID in this workbook already exists. Use new QIDs or delete the existing questions first. No rows were added.",
        ) from exc


@router.post("/questions/delete", dependencies=write_dependencies)
def delete_selected_questions(selection: SelectedQuestions):
    return {"deleted": quiz_store.delete_questions(selection.qids)}


@router.post("/questions/delete-all", dependencies=write_dependencies)
def delete_all_questions():
    return {"deleted": quiz_store.delete_all_questions()}


@router.post("/records/delete-all", dependencies=write_dependencies)
def delete_all_records():
    registrations, submissions = quiz_store.delete_all_records()
    return {"registrations_deleted": registrations, "testsubmissions_deleted": submissions}


def append_excel_row(sheet, values) -> None:
    cells = []
    for value in values:
        cell = WriteOnlyCell(sheet, value=value)
        if isinstance(value, str):
            cell.data_type = "s"
        elif isinstance(value, datetime):
            cell.number_format = "dd/mm/yyyy"
        cells.append(cell)
    sheet.append(cells)


def excel_download(workbook: Workbook, filename: str) -> Response:
    output = BytesIO()
    workbook.save(output)
    return Response(
        output.getvalue(), media_type=XLSX_MEDIA_TYPE,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/questions/export.xlsx")
def download_questions(board: str = "", subject: str = ""):
    rows = quiz_store.export_questions(board.strip(), subject.strip())
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("Questions")
    sheet.freeze_panes = "A2"
    sheet.append(QUESTION_COLUMNS)
    for row in rows:
        append_excel_row(sheet, row)
    return excel_download(workbook, "questions.xlsx")


@router.get("/export.xlsx")
def export_admin_records():
    workbook = Workbook(write_only=True)
    for title, headers, rows in quiz_store.export_records():
        sheet = workbook.create_sheet(title)
        sheet.freeze_panes = "A2"
        # Keep long response logs intact when they exceed Excel's per-cell text limit.
        export_rows = []
        timestamp_column = headers.index("TimestampUTC")
        sheet.column_dimensions[get_column_letter(timestamp_column + 1)].width = 14
        responses_column = headers.index("DetailedResponsesJSON") if "DetailedResponsesJSON" in headers else None
        for row in rows:
            values = list(row)
            timestamp = values[timestamp_column]
            values[timestamp_column] = parse_report_timestamp(timestamp) or timestamp
            if responses_column is not None:
                responses = values[responses_column]
                if len(responses.encode("utf-16-le")) > 65_534:
                    values[responses_column] = responses[:16_000]
                    values.extend(responses[index:index + 16_000] for index in range(16_000, len(responses), 16_000))
            export_rows.append(values)
        extra_columns = max((len(row) - len(headers) for row in export_rows), default=0)
        sheet.append([*headers, *(f"DetailedResponsesJSON_{index + 2}" for index in range(extra_columns))])
        for row in export_rows:
            append_excel_row(sheet, row)
    return excel_download(workbook, "assessment-records.xlsx")
