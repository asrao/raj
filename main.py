import asyncio
import logging
import sqlite3
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

import models
from admin import router as admin_router
import challenge
from config import settings
from report_dates import format_report_date
from result_pdf import build_result_pdf, build_results_pdf
from sqlite_service import quiz_store


logger = logging.getLogger(__name__)
SUBMISSION_RETRY_DELAYS = (0.15, 0.3, 0.6, 1.2)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await run_in_threadpool(quiz_store.migrate_submission_board)
    await run_in_threadpool(quiz_store.migrate_registration_fields)
    await run_in_threadpool(quiz_store.migrate_challenge_fields)
    app.state.submission_queue = asyncio.Lock()
    yield


app = FastAPI(title="MCQ Assessment Portal", version="1.0.0", lifespan=lifespan)

APP_DIR = Path(__file__).resolve().parent
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
templates = Jinja2Templates(directory=APP_DIR / "templates")
templates.env.globals["brand_name"] = settings.brand_name
app.include_router(admin_router)


def is_database_busy(exc: sqlite3.Error) -> bool:
    error_code = getattr(exc, "sqlite_errorcode", 0)
    return (error_code & 0xFF) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


@app.exception_handler(sqlite3.Error)
async def handle_database_error(request: Request, exc: sqlite3.Error):
    logger.error("SQLite operation failed for %s", request.url.path, exc_info=exc)
    if is_database_busy(exc):
        return JSONResponse(status_code=503, content={"detail": "The database is busy. Please try again."})
    return JSONResponse(status_code=500, content={"detail": "The test database could not complete the request."})


@app.get("/", response_class=HTMLResponse)
@app.get("/index.html", response_class=HTMLResponse)
def challenge_landing(request: Request):
    return templates.TemplateResponse(request=request, name="index.html")


@app.get("/register.html", response_class=HTMLResponse)
def registration_page(request: Request):
    return templates.TemplateResponse("register.html", {"request": request, "terms": settings.registration_terms})


@app.get("/test", response_class=HTMLResponse)
def test_page(request: Request):
    return templates.TemplateResponse(
        "test.html",
        {
            "request": request,
            "boards": quiz_store.get_available_boards(),
            "subjects": models.SUBJECTS,
        },
    )


async def save_queued_submission(save, *args):
    for delay in SUBMISSION_RETRY_DELAYS:
        try:
            return await run_in_threadpool(save, *args)
        except sqlite3.OperationalError as exc:
            if not is_database_busy(exc):
                raise
            await asyncio.sleep(delay)
    return await run_in_threadpool(save, *args)


@app.post("/api/submit-test")
async def submit_test(payload: models.TestSubmissionRequest, request: Request):
    async with request.app.state.submission_queue:
        submission_id = await save_queued_submission(quiz_store.save_test_submission, payload)

    return {
        "status": "success",
        "submission_id": submission_id,
        "message": "Test results saved successfully.",
    }


@app.post("/api/register")
@app.post("/api/challenge/session")
def challenge_session(payload: models.ChallengeRegistration):
    return challenge.register_challenge(quiz_store, payload)


@app.post("/api/challenge/contact")
def challenge_contact(payload: models.ContactLookup):
    return JSONResponse(challenge.lookup_contact(quiz_store, payload), headers={"Cache-Control": "no-store"})


@app.post("/api/challenge/resume")
def challenge_resume(payload: models.ChallengeResume):
    return JSONResponse(challenge.resume_challenge(quiz_store, payload), headers={"Cache-Control": "no-store"})


@app.post("/api/challenge/restart")
def challenge_restart(payload: models.ChallengeSession):
    return JSONResponse(challenge.restart_challenge(quiz_store, payload.token), headers={"Cache-Control": "no-store"})


@app.post("/api/challenge/start")
def challenge_start(payload: models.ChallengeRound):
    return challenge.start_subject(quiz_store, payload)


@app.post("/api/challenge/answer")
async def challenge_answer(payload: models.ChallengeAnswer):
    return await run_in_threadpool(challenge.record_answer, quiz_store, payload, time.time())


@app.post("/api/challenge/submit")
async def challenge_submit(payload: models.ChallengeSubmission, request: Request):
    received_at = time.time()
    async with request.app.state.submission_queue:
        return await save_queued_submission(challenge.submit_subject, quiz_store, payload, received_at)


@app.post("/api/challenge/remarks", status_code=201)
async def submit_remarks(payload: models.ChallengeRemark, request: Request):
    async with request.app.state.submission_queue:
        await save_queued_submission(challenge.save_remark, quiz_store, payload)
    return {"message": "Remarks saved successfully."}


@app.post("/api/challenge/history")
def challenge_history(payload: models.ChallengeSession):
    dates, _ = challenge.submission_history(quiz_store, payload.token)
    return JSONResponse(
        {"dates": [{"value": day.isoformat(), "label": format_report_date(day.isoformat())} for day in dates]},
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/challenge/history.pdf", response_class=Response)
def download_challenge_history(payload: models.ChallengeHistoryDownload):
    _, reports = challenge.submission_history(quiz_store, payload.token, payload.test_date)
    if not reports:
        raise HTTPException(status_code=404, detail="No test results are available for that date.")
    return Response(
        build_results_pdf(reports, subject_headings=True),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="test-results-{payload.test_date:%d-%m-%Y}.pdf"', "Cache-Control": "no-store"},
    )


@app.post("/api/challenge/results.pdf", response_class=Response)
def download_challenge_results(payload: models.ChallengeSession):
    return Response(
        build_results_pdf(challenge.completed_reports(quiz_store, payload.token), subject_headings=True),
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="test-results.pdf"', "Cache-Control": "no-store"},
    )


@app.post("/api/test-result.pdf", response_class=Response)
def download_test_result(payload: models.ResultPdfRequest):
    return Response(
        content=build_result_pdf(payload),
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="test-result.pdf"',
            "Cache-Control": "no-store",
        },
    )
