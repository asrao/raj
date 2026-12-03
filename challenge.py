import json
import time
from contextlib import closing
from datetime import date, datetime, timezone
from hashlib import sha256
from random import sample
from uuid import UUID, uuid4

from fastapi import HTTPException

from report_dates import parse_report_timestamp
from models import AnswerRecord, ChallengeAnswer, ChallengeRegistration, ChallengeRemark, ChallengeResume, ChallengeRound, ChallengeSubmission, ContactLookup, ResultPdfRequest, TestSubmissionRequest
from sqlite_service import MINIMUM_RANK_PERCENTAGE, MINIMUM_RANK_SUBJECTS, SQLiteQuizStore, contact_lookup_key


QUESTIONS_PER_SUBJECT = 20
SUBJECT_DURATION_SECONDS = 15 * 60


def token_hash(token: UUID) -> str:
    return sha256(token.bytes).hexdigest()


def candidate_identity(username: str, phone: str) -> str:
    name = " ".join(username.casefold().split())
    phone = contact_lookup_key(phone)
    if len(phone) < 7:
        raise HTTPException(status_code=422, detail="Enter a valid contact number.")
    return sha256(f"{name}|{phone}".encode()).hexdigest()


def candidate_key(registration: ChallengeRegistration) -> str:
    return candidate_identity(registration.username, registration.contact_number)


def read_challenge(connection, token: UUID):
    hashed_token = token_hash(token)
    row = connection.execute(
        "SELECT * FROM registrations WHERE ChallengeTokenHash = ? OR ChallengeLookupTokenHash = ?",
        (hashed_token, hashed_token),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="This challenge session could not be found.")
    return row, json.loads(row["ChallengeProgress"])


def save_remark(store: SQLiteQuizStore, payload: ChallengeRemark) -> None:
    with closing(store.connect()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        registration, progress = read_challenge(connection, payload.token)
        if not progress["completed"]:
            raise HTTPException(status_code=409, detail="Submit a test before sending remarks.")
        connection.execute(
            "INSERT INTO remarks (name, contactnumber, remarks) VALUES (?, ?, ?)",
            (registration["Username"], registration["ContactNumber"], payload.remarks),
        )


def completed_reports(store: SQLiteQuizStore, token: UUID) -> list[ResultPdfRequest]:
    with closing(store.connect()) as connection:
        registration, progress = read_challenge(connection, token)
    reports = [
        ResultPdfRequest.model_validate({**attempt["result"]["report"], "contact_number": registration["ContactNumber"]})
        for attempt in progress["completed"].values()
    ]
    if not reports:
        raise HTTPException(status_code=404, detail="There are no submitted subject results to download.")
    return reports


def submission_history(
    store: SQLiteQuizStore, token: UUID, test_date: date | None = None,
) -> tuple[list[date], list[ResultPdfRequest]]:
    with closing(store.connect()) as connection, connection:
        connection.execute("BEGIN")
        registration, progress = read_challenge(connection, token)
        phone = contact_lookup_key(registration["ContactNumber"])
        submissions = connection.execute("""
            SELECT SubmissionID, TimestampUTC, Username, ContactNumber, Board, SelectedSubjects,
                   DetailedResponsesJSON, ChallengeCandidate
            FROM testsubmissions
            WHERE ChallengeCandidate = ?
               OR (ChallengeCandidate IS NULL AND trim(Username) = ? COLLATE NOCASE)
            ORDER BY TimestampUTC DESC, SubmissionID
        """, (registration["ChallengeCandidate"], registration["Username"].strip())).fetchall()
        snapshots = dict(progress.get("history_reports", {}))
        snapshots.update({entry["result"]["submission_id"]: entry["result"]["report"]
                          for entry in progress["completed"].values()})
        dates = set()
        reports = []
        for submission in submissions:
            if contact_lookup_key(submission["ContactNumber"]) != phone:
                continue
            timestamp = parse_report_timestamp(submission["TimestampUTC"])
            if timestamp is None:
                continue
            report = snapshots.get(submission["SubmissionID"])
            legacy_answers = json.loads(submission["DetailedResponsesJSON"]) if report is None else None
            if report is None and not legacy_answers:
                continue
            submission_date = timestamp.date()
            dates.add(submission_date)
            if submission_date != test_date:
                continue

            if report is None:
                report = {
                    "student_name": submission["Username"], "board": submission["Board"],
                    "subjects": [name.strip() for name in submission["SelectedSubjects"].split(",") if name.strip()],
                    "answers": [
                        {
                            "question": answer["question"], "selected_option": answer.get("selected_option"),
                            "correct_option": answer.get("correct_option"), "is_correct": answer.get("is_correct", False),
                        }
                        for answer in legacy_answers
                    ],
                }
            reports.append(ResultPdfRequest.model_validate({
                **report, "contact_number": submission["ContactNumber"], "test_date": submission_date,
            }))
    return sorted(dates, reverse=True), reports


def progress_status(progress: dict) -> dict:
    completed = progress["completed"]
    attempted_count = sum(attempt["attempted"] > 0 for attempt in completed.values())
    qualifying_count = sum(attempt["result"]["score_percentage"] >= MINIMUM_RANK_PERCENTAGE for attempt in completed.values())
    return {
        "completed_subjects": list(completed),
        "attempted_subjects": attempted_count,
        "qualifying_subjects": qualifying_count,
        "rank_requirement_met": qualifying_count >= MINIMUM_RANK_SUBJECTS,
    }


def active_subject(attempt: dict | None) -> dict | None:
    if attempt is None:
        return None
    return {
        "subject": attempt["subject"],
        "remaining_ms": max(0, round((attempt["started_at"] + SUBJECT_DURATION_SECONDS - time.time()) * 1000)),
        "questions": [
            {key: question[key] for key in ("id", "subject", "question", "options")} for question in attempt["questions"]
        ],
        "answers": attempt["answers"],
    }


def save_progress(connection, row, progress: dict) -> None:
    connection.execute(
        "UPDATE registrations SET ChallengeProgress = ?, SelectedSubjects = ? WHERE ChallengeCandidate = ?",
        (json.dumps(progress, ensure_ascii=False), ", ".join(progress["completed"]), row["ChallengeCandidate"]),
    )


def available_board(store: SQLiteQuizStore, requested: str | None) -> str:
    key = (requested or "").strip().casefold()
    if key == "telangana state":
        key = "ssc"
    board = next((value for value in store.get_available_boards() if value.casefold() == key), None)
    if board is None:
        raise HTTPException(status_code=422, detail="Choose an available board.")
    return board


def reset_challenge(connection, registration, progress: dict) -> UUID:
    archived = progress.setdefault("history_reports", {})
    for entry in progress["completed"].values():
        result = entry["result"]
        archived[result["submission_id"]] = result["report"]
    progress["completed"] = {}
    progress["active"] = None
    token = uuid4()
    connection.execute("""
        UPDATE registrations
        SET ChallengeTokenHash = NULL, ChallengeLookupTokenHash = ?, ChallengeProgress = ?, SelectedSubjects = ''
        WHERE ChallengeCandidate = ?
    """, (token_hash(token), json.dumps(progress, ensure_ascii=False), registration["ChallengeCandidate"]))
    return token


def restart_challenge(store: SQLiteQuizStore, token: UUID) -> dict:
    with closing(store.connect()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        registration, progress = read_challenge(connection, token)
        if progress["completed"] or progress["active"] is not None:
            token = reset_challenge(connection, registration, progress)
        return {"token": token.hex, "board": registration["Board"]}


def lookup_contact(store: SQLiteQuizStore, lookup: ContactLookup) -> dict:
    with closing(store.connect()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        matches = connection.execute("""
            SELECT rowid, Username, Board, ContactNumber, ChallengeCandidate, ChallengeProgress,
                   ChallengeTokenHash, ChallengeLookupTokenHash
            FROM registrations
            WHERE ContactLookup = ?
            ORDER BY ChallengeCandidate IS NOT NULL DESC, rowid DESC
        """, (lookup.contact_number,)).fetchall()
        if not matches:
            return {"registered": False}
        current_hash = token_hash(lookup.token) if lookup.token is not None else None
        row = next((match for match in matches if current_hash and current_hash in (
            match["ChallengeTokenHash"], match["ChallengeLookupTokenHash"],
        )), matches[0])
        progress = json.loads(row["ChallengeProgress"]) if row["ChallengeProgress"] else {"active": None, "completed": {}}
        if progress["completed"] or progress["active"] is not None:
            token = reset_challenge(connection, row, progress)
            return {"registered": True, "token": token.hex, "board": row["Board"], "fresh_session": True}

        if current_hash and current_hash in (row["ChallengeTokenHash"], row["ChallengeLookupTokenHash"]):
            token = lookup.token
        else:
            token = uuid4()
            candidate = row["ChallengeCandidate"] or candidate_identity(row["Username"], row["ContactNumber"])
            connection.execute("""
                UPDATE registrations
                SET ChallengeLookupTokenHash = ?, ChallengeCandidate = ?, ChallengeProgress = ?
                WHERE rowid = ?
            """, (token_hash(token), candidate, json.dumps(progress, ensure_ascii=False), row["rowid"]))
        return {"registered": True, "token": token.hex, "board": row["Board"], "fresh_session": False}


def resume_challenge(store: SQLiteQuizStore, request: ChallengeResume) -> dict:
    with closing(store.connect()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        row, progress = read_challenge(connection, request.token)
        board = row["Board"]
        if not board and request.board:
            board = available_board(store, request.board)
            connection.execute(
                "UPDATE registrations SET Board = ? WHERE ChallengeCandidate = ?", (board, row["ChallengeCandidate"]),
            )
        return {"board": board, "active": active_subject(progress["active"]), **progress_status(progress)}


def register_challenge(store: SQLiteQuizStore, registration: ChallengeRegistration) -> dict:
    requested_token = token_hash(registration.token)
    with closing(store.connect()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        registered = connection.execute(
            "SELECT Board, ChallengeProgress FROM registrations WHERE ChallengeTokenHash = ?", (requested_token,),
        ).fetchone()
        if registered is not None:
            progress = json.loads(registered["ChallengeProgress"])
            return {"board": registered["Board"], "active": active_subject(progress["active"]), **progress_status(progress)}
        board = available_board(store, registration.board)
        candidate = candidate_key(registration)
        if connection.execute("SELECT 1 FROM registrations WHERE ChallengeCandidate = ?", (candidate,)).fetchone():
            raise HTTPException(status_code=409, detail="This student already has a challenge session. Continue in the original browser tab.")
        progress = {"active": None, "completed": {}}
        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        connection.execute(
            """INSERT INTO registrations (TimestampUTC, fathername, Username, ContactNumber, school, Address,
               SelectedSubjects, Board, ChallengeTokenHash, ChallengeCandidate, ChallengeProgress, ContactLookup)
               VALUES (?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?, ?)""",
            (timestamp, registration.fathername, registration.username, registration.contact_number, registration.school,
             registration.address, board, requested_token, candidate, json.dumps(progress), contact_lookup_key(registration.contact_number)),
        )
        return {"board": board, "active": None, **progress_status(progress)}


def start_subject(store: SQLiteQuizStore, round_request: ChallengeRound) -> dict:
    with closing(store.connect()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        row, progress = read_challenge(connection, round_request.token)
        subject = round_request.subject
        if subject in progress["completed"]:
            raise HTTPException(status_code=409, detail="This subject has already been submitted.")
        attempt = progress["active"]
        if attempt is not None:
            if attempt["subject"] != subject:
                raise HTTPException(status_code=409, detail="Submit the current subject before starting another one.")
            return {"board": row["Board"], "active": active_subject(attempt), **progress_status(progress)}

        if not row["Board"]:
            raise HTTPException(status_code=422, detail="Select a board before starting the test.")
        bank = store.get_mcqs_by_subjects([subject], board=row["Board"])
        if len(bank) < QUESTIONS_PER_SUBJECT:
            raise HTTPException(status_code=422, detail=f"{subject} must have at least {QUESTIONS_PER_SUBJECT} questions for this board.")
        attempt = {
            "subject": subject, "started_at": time.time(), "submission_key": uuid4().hex,
            "questions": sample(bank, QUESTIONS_PER_SUBJECT), "answers": {},
        }
        progress["active"] = attempt
        save_progress(connection, row, progress)
        return {"board": row["Board"], "active": active_subject(attempt), **progress_status(progress)}


def record_answer(store: SQLiteQuizStore, answer: ChallengeAnswer, received_at: float) -> dict:
    with closing(store.connect()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        row, progress = read_challenge(connection, answer.token)
        attempt = progress["active"]
        if not attempt or attempt["subject"] != answer.subject:
            raise HTTPException(status_code=409, detail="This subject is no longer in progress.")
        if received_at >= attempt["started_at"] + SUBJECT_DURATION_SECONDS:
            return {"saved": False}
        question = next((item for item in attempt["questions"] if item["id"] == answer.question_id), None)
        if not question or not question["options"].get(answer.option):
            raise HTTPException(status_code=422, detail="This answer is not available for the subject test.")
        attempt["answers"][answer.question_id] = answer.option
        save_progress(connection, row, progress)
        return {"saved": True}


def submit_subject(store: SQLiteQuizStore, submission: ChallengeSubmission, received_at: float) -> dict:
    with closing(store.connect()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        row, progress = read_challenge(connection, submission.token)
        subject = submission.subject
        completed = progress["completed"].get(subject)
        if completed is not None:
            return {**completed["result"], **progress_status(progress)}

        attempt = progress["active"]
        if not attempt or attempt["subject"] != subject:
            raise HTTPException(status_code=409, detail="Start this subject before submitting it.")
        elapsed = max(0, int(received_at - attempt["started_at"]))
        time_spent = min(SUBJECT_DURATION_SECONDS, elapsed)
        selections = attempt["answers"] if elapsed >= SUBJECT_DURATION_SECONDS else submission.answers
        answers = []
        report_answers = []
        for question in attempt["questions"]:
            options = question["options"]
            selected = selections.get(question["id"])
            if selected is not None and not options.get(selected):
                selected = None
            correct = question["correct_option"]
            is_correct = selected is not None and selected == correct
            answers.append(AnswerRecord(
                question_id=question["id"], subject=subject, question=question["question"], selected_option=selected,
                correct_option=correct, is_correct=is_correct,
            ))
            report_answers.append({
                "question": question["question"],
                "selected_option": f"{selected}. {options[selected]}" if selected else None,
                "correct_option": f"{correct}. {options[correct]}" if options.get(correct) else correct or None,
                "is_correct": is_correct,
            })
        attempted = sum(answer.selected_option is not None for answer in answers)
        correct_count = sum(answer.is_correct for answer in answers)
        result = TestSubmissionRequest(
            submission_key=UUID(attempt["submission_key"]), board=row["Board"], username=row["Username"],
            contact_number=row["ContactNumber"], address=row["Address"], subjects=[subject],
            total_questions=QUESTIONS_PER_SUBJECT, attempted_questions=attempted, correct_answers=correct_count,
            score_percentage=correct_count * 100 / QUESTIONS_PER_SUBJECT, total_time_taken_seconds=time_spent, answers=answers,
        )
        submission_id = store.insert_test_submission(connection, result, candidate=row["ChallengeCandidate"])
        response = {
            "submission_id": submission_id, "subject": subject, "score_percentage": result.score_percentage,
            "correct_answers": correct_count, "total_questions": QUESTIONS_PER_SUBJECT, "total_time_taken_seconds": time_spent,
            "report": {"student_name": row["Username"], "board": row["Board"], "subjects": [subject], "answers": report_answers},
        }
        progress["completed"][subject] = {"attempted": attempted, "result": response}
        progress["active"] = None
        save_progress(connection, row, progress)
        return {**response, **progress_status(progress)}