import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from config import PROJECT_DIR, settings
from models import SUBJECTS, TestSubmissionRequest


MINIMUM_RANK_SUBJECTS = 3
MINIMUM_RANK_PERCENTAGE = 50
QUESTION_COLUMNS = ("QID", "Board", "Subject", "Question", "OptionA", "OptionB", "OptionC", "OptionD", "Answer")
INSERT_QUESTION = (
    "INSERT INTO questions (QID, Board, Subject, Question, OptionA, OptionB, OptionC, OptionD, Answer) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
)

REMARKS_SCHEMA = """
CREATE TABLE IF NOT EXISTS remarks (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    contactnumber TEXT NOT NULL,
    remarks TEXT NOT NULL CHECK (length(remarks) BETWEEN 1 AND 1024),
    submission_date TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""

SCHEMA = (
    REMARKS_SCHEMA,
    """
    CREATE TABLE IF NOT EXISTS questions (
        QID TEXT PRIMARY KEY NOT NULL CHECK (length(trim(QID)) > 0),
        Board TEXT NOT NULL,
        Subject TEXT NOT NULL,
        Question TEXT NOT NULL,
        OptionA TEXT NOT NULL,
        OptionB TEXT NOT NULL,
        OptionC TEXT NOT NULL,
        OptionD TEXT NOT NULL,
        Answer TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS questions_subject_idx ON questions (Subject)",
    """
    CREATE TABLE IF NOT EXISTS registrations (
        TimestampUTC TEXT NOT NULL,
        fathername TEXT NOT NULL,
        Username TEXT NOT NULL,
        ContactNumber TEXT NOT NULL,
        school TEXT NOT NULL,
        Address TEXT NOT NULL,
        SelectedSubjects TEXT NOT NULL,
        Board TEXT,
        ChallengeTokenHash TEXT,
        ChallengeLookupTokenHash TEXT,
        ContactLookup TEXT,
        ChallengeCandidate TEXT,
        ChallengeProgress TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS testsubmissions (
        SubmissionID TEXT PRIMARY KEY NOT NULL,
        TimestampUTC TEXT NOT NULL,
        EmailID TEXT NOT NULL,
        Username TEXT NOT NULL,
        ContactNumber TEXT NOT NULL,
        Class TEXT NOT NULL,
        Address TEXT NOT NULL,
        SelectedSubjects TEXT NOT NULL,
        TotalQuestions INTEGER NOT NULL,
        AttemptedQuestions INTEGER NOT NULL,
        CorrectAnswers INTEGER NOT NULL,
        ScorePercentage REAL NOT NULL,
        TotalTimeTakenSeconds INTEGER NOT NULL,
        DetailedResponsesJSON TEXT NOT NULL,
        Board TEXT,
        ChallengeCandidate TEXT
    )
    """,
)


def contact_lookup_key(number: str) -> str:
    digits = "".join(char for char in number if "0" <= char <= "9")
    if len(digits) == 12 and digits.startswith("91"):
        return digits[2:]
    return digits


class SQLiteQuizStore:
    def __init__(self, database_file: Path):
        self.database_file = (PROJECT_DIR / database_file).resolve()

    def connect(self, *, create=False) -> sqlite3.Connection:
        mode = "rwc" if create else "rw"
        connection = sqlite3.connect(f"{self.database_file.as_uri()}?mode={mode}", uri=True, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def import_questions(self, rows: list[list[str]]) -> int:
        if not rows:
            raise ValueError("The Questions worksheet has no data rows.")
        with closing(self.connect(create=True)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            for statement in SCHEMA:
                connection.execute(statement)
            if connection.execute("SELECT 1 FROM questions LIMIT 1").fetchone():
                raise ValueError("The database already contains questions. The import made no changes.")
            connection.executemany(
                INSERT_QUESTION,
                rows,
            )
        return len(rows)

    def add_questions(self, rows: list[tuple[str, ...]]) -> int:
        with closing(self.connect()) as connection, connection:
            connection.executemany(
                INSERT_QUESTION,
                rows,
            )
        return len(rows)

    def list_questions(
        self, search: str, page: int, page_size: int, *, subject: str = "", board: str = "",
    ) -> tuple[list[sqlite3.Row], int, int]:
        filters = []
        params = []
        if subject:
            filters.append("trim(Subject) = ?")
            params.append(subject)
        if board:
            filters.append("trim(Board) COLLATE NOCASE = ?")
            params.append(board)
        if search:
            filters.append("(instr(lower(QID), lower(?)) OR instr(lower(Subject), lower(?)) OR instr(lower(Question), lower(?)))")
            params.extend((search, search, search))
        condition = " WHERE " + " AND ".join(filters) if filters else ""
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN")
            total = connection.execute(f"SELECT count(*) FROM questions{condition}", params).fetchone()[0]
            page = min(page, max(1, (total + page_size - 1) // page_size))
            rows = connection.execute(
                f"SELECT QID, Board, Subject, Question, Answer FROM questions{condition} ORDER BY QID LIMIT ? OFFSET ?",
                (*params, page_size, (page - 1) * page_size),
            ).fetchall()
        return rows, total, page

    def delete_questions(self, qids: list[str]) -> int:
        placeholders = ", ".join("?" for _ in qids)
        with closing(self.connect()) as connection, connection:
            return connection.execute(f"DELETE FROM questions WHERE QID IN ({placeholders})", qids).rowcount

    def delete_all_questions(self) -> int:
        with closing(self.connect()) as connection, connection:
            return connection.execute("DELETE FROM questions").rowcount

    def get_rank_subjects(self) -> list[str]:
        subjects = self.get_available_subjects()
        with closing(self.connect()) as connection:
            history = connection.execute("""
                SELECT DISTINCT trim(SelectedSubjects) AS Subject
                FROM testsubmissions
                WHERE instr(SelectedSubjects, ', ') = 0 AND trim(SelectedSubjects) <> ''
            """).fetchall()
        names = {subject.casefold(): subject for subject in subjects}
        for row in history:
            names.setdefault(row["Subject"].casefold(), row["Subject"])
        return sorted(names.values(), key=str.casefold)

    def get_subject_ranks(self, subject: str, minimum_percentage: int) -> list[dict]:
        with closing(self.connect()) as connection:
            rows = connection.execute("""
                WITH qualified_candidates AS (
                    SELECT ChallengeCandidate
                    FROM testsubmissions
                    WHERE ChallengeCandidate IS NOT NULL AND TotalQuestions > 0
                      AND 100.0 * CorrectAnswers / TotalQuestions >= ?
                    GROUP BY ChallengeCandidate
                    HAVING count(DISTINCT trim(SelectedSubjects) COLLATE NOCASE) >= ?
                ), scores AS (
                    SELECT Username, EmailID, ContactNumber, TimestampUTC, SubmissionID, ChallengeCandidate,
                           100.0 * CorrectAnswers / TotalQuestions AS percentage
                    FROM testsubmissions
                    WHERE trim(SelectedSubjects) = ? COLLATE NOCASE AND TotalQuestions > 0
                      AND ChallengeCandidate IN (SELECT ChallengeCandidate FROM qualified_candidates)
                ), eligible_attempts AS (
                    SELECT *, row_number() OVER (
                        PARTITION BY ChallengeCandidate
                        ORDER BY percentage DESC, TimestampUTC, SubmissionID
                    ) AS candidate_attempt
                    FROM scores
                    WHERE percentage >= ?
                )
                SELECT attempts.Username AS candidate_name, attempts.EmailID AS email_id,
                       attempts.ContactNumber AS contact_number, coalesce(registrations.fathername, '') AS father_name,
                       rank() OVER (ORDER BY attempts.percentage DESC) AS rank
                FROM eligible_attempts AS attempts
                LEFT JOIN registrations USING (ChallengeCandidate)
                WHERE candidate_attempt = 1
                ORDER BY rank, attempts.Username COLLATE NOCASE, father_name COLLATE NOCASE, attempts.EmailID COLLATE NOCASE
            """, (minimum_percentage, MINIMUM_RANK_SUBJECTS, subject, minimum_percentage)).fetchall()
        return [dict(row) for row in rows]

    def get_challenge_report(self) -> tuple[list[dict], list[dict]]:
        with closing(self.connect()) as connection:
            rows = connection.execute("""
                SELECT t.ChallengeCandidate, coalesce(r.Username, t.Username) AS candidate_name,
                       coalesce(r.fathername, '') AS father_name,
                       coalesce(nullif(trim(r.ContactNumber), ''), t.ContactNumber) AS contact_number,
                       t.TimestampUTC, t.SelectedSubjects,
                       100.0 * t.CorrectAnswers / t.TotalQuestions AS percentage
                FROM testsubmissions AS t
                LEFT JOIN registrations AS r USING (ChallengeCandidate)
                WHERE t.ChallengeCandidate IS NOT NULL AND t.TotalQuestions > 0
                ORDER BY t.TimestampUTC DESC, t.SubmissionID
            """).fetchall()
        subject_names = {subject.casefold(): subject for subject in SUBJECTS}
        candidates = {}
        for row in rows:
            subject = subject_names.get(row["SelectedSubjects"].strip().casefold())
            if not subject:
                continue
            candidate = candidates.setdefault(row["ChallengeCandidate"], {
                "candidate_name": row["candidate_name"], "father_name": row["father_name"],
                "test_date": row["TimestampUTC"][:10], "contact_number": row["contact_number"], "scores": {},
            })
            scores = candidate["scores"]
            scores[subject] = max(scores.get(subject, 0), row["percentage"])

        passed, failed = [], []
        for candidate in sorted(candidates.values(), key=lambda row: (row["candidate_name"].casefold(), row["father_name"].casefold())):
            qualifying = sum(score >= MINIMUM_RANK_PERCENTAGE for score in candidate["scores"].values())
            (passed if qualifying >= MINIMUM_RANK_SUBJECTS else failed).append(candidate)
        return passed, failed

    def delete_all_records(self) -> tuple[int, int]:
        with closing(self.connect()) as connection, connection:
            registrations = connection.execute("DELETE FROM registrations").rowcount
            submissions = connection.execute("DELETE FROM testsubmissions").rowcount
        return registrations, submissions

    def export_records(self):
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN")
            registrations = connection.execute("SELECT TimestampUTC, fathername, Username, ContactNumber, school, Address, SelectedSubjects, Board FROM registrations ORDER BY rowid")
            submissions = connection.execute("SELECT SubmissionID, TimestampUTC, EmailID, Username, ContactNumber, Class, Address, SelectedSubjects, TotalQuestions, AttemptedQuestions, CorrectAnswers, ScorePercentage, TotalTimeTakenSeconds, DetailedResponsesJSON, Board FROM testsubmissions ORDER BY rowid")
            return [
                ("Registrations", [column[0] for column in registrations.description], registrations.fetchall()),
                ("TestSubmissions", [column[0] for column in submissions.description], submissions.fetchall()),
            ]

    def get_available_subjects(self) -> list[str]:
        with closing(self.connect()) as connection:
            rows = connection.execute("SELECT DISTINCT Subject FROM questions").fetchall()
        return sorted({row["Subject"].strip() for row in rows if row["Subject"].strip()})

    def get_available_boards(self, *, include_shared: bool = False) -> list[str]:
        with closing(self.connect()) as connection:
            rows = connection.execute("SELECT DISTINCT trim(Board) AS Board FROM questions").fetchall()
        boards = {row["Board"].casefold(): row["Board"] for row in rows if row["Board"]}
        if include_shared:
            return sorted(boards.values(), key=str.casefold)
        return sorted((name for key, name in boards.items() if key != "all"), key=str.casefold)

    def export_questions(self, board: str, subject: str) -> list[sqlite3.Row]:
        filters = []
        params = []
        if board:
            filters.append("trim(Board) COLLATE NOCASE = ?")
            params.append(board)
        if subject:
            filters.append("trim(Subject) = ?")
            params.append(subject)
        where = " WHERE " + " AND ".join(filters) if filters else ""
        columns = ", ".join(QUESTION_COLUMNS)
        with closing(self.connect()) as connection:
            return connection.execute(
                f"SELECT {columns} FROM questions{where} ORDER BY Board, Subject, QID",
                params,
            ).fetchall()

    def get_mcqs_by_subjects(self, subjects: list[str], *, board: str | None = None) -> list[dict]:
        if board and board.strip().casefold() == "all":
            return []
        normalized_subjects = {subject.strip().lower() for subject in subjects}
        with closing(self.connect()) as connection:
            subject_rows = connection.execute("SELECT DISTINCT Subject FROM questions").fetchall()
            matching_subjects = [row["Subject"] for row in subject_rows if row["Subject"].strip().lower() in normalized_subjects]
            if not matching_subjects:
                return []
            placeholders = ", ".join("?" for _ in matching_subjects)
            board_filter = " AND trim(Board) COLLATE NOCASE = ?" if board else ""
            question_board = "SSC" if board and board.strip().casefold() == "telangana state" else board
            params = (*matching_subjects, question_board) if board else matching_subjects
            rows = connection.execute(
                "SELECT QID, Subject, Question, OptionA, OptionB, OptionC, OptionD, Answer "
                f"FROM questions WHERE Subject IN ({placeholders}){board_filter}",
                params,
            ).fetchall()
        return [
            {
                "id": row["QID"],
                "subject": row["Subject"].strip(),
                "question": row["Question"].strip(),
                "options": {key: row[f"Option{key}"].strip() for key in "ABCD"},
                "correct_option": row["Answer"].strip().upper(),
            }
            for row in rows
        ]

    def migrate_registration_fields(self) -> None:
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            columns = {row["name"].casefold() for row in connection.execute("PRAGMA table_info(registrations)")}
            if "board" not in columns:
                connection.execute("ALTER TABLE registrations ADD COLUMN Board TEXT")
            if "emailid" in columns:
                connection.execute("ALTER TABLE registrations RENAME COLUMN EmailID TO fathername")
            if "class" in columns:
                connection.execute("ALTER TABLE registrations RENAME COLUMN Class TO school")

    def migrate_submission_board(self) -> int:
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            columns = {row["name"].casefold() for row in connection.execute("PRAGMA table_info(testsubmissions)")}
            if "board" in columns:
                return 0
            connection.execute("ALTER TABLE testsubmissions ADD COLUMN Board TEXT")
            return connection.execute("UPDATE testsubmissions SET Board = ?", ("Telangana State",)).rowcount

    def migrate_challenge_fields(self) -> None:
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            for table, missing in (
                ("registrations", ("ChallengeTokenHash", "ChallengeLookupTokenHash", "ContactLookup", "ChallengeCandidate", "ChallengeProgress")),
                ("testsubmissions", ("ChallengeCandidate",)),
            ):
                columns = {row["name"].casefold() for row in connection.execute(f"PRAGMA table_info({table})")}
                for column in missing:
                    if column.casefold() not in columns:
                        connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")
            unindexed = connection.execute(
                "SELECT rowid, ContactNumber FROM registrations WHERE ContactLookup IS NULL"
            ).fetchall()
            connection.executemany(
                "UPDATE registrations SET ContactLookup = ? WHERE rowid = ?",
                [(contact_lookup_key(row["ContactNumber"]), row["rowid"]) for row in unindexed],
            )
            connection.execute("CREATE INDEX IF NOT EXISTS registration_contact_idx ON registrations (ContactLookup)")
            connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS challenge_lookup_token_idx ON registrations (ChallengeLookupTokenHash)")
            connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS challenge_token_idx ON registrations (ChallengeTokenHash)")
            connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS challenge_candidate_idx ON registrations (ChallengeCandidate)")
            connection.execute("CREATE INDEX IF NOT EXISTS challenge_submissions_idx ON testsubmissions (ChallengeCandidate)")
            connection.execute(REMARKS_SCHEMA)

    def get_remarks_for_export(self) -> list[sqlite3.Row]:
        with closing(self.connect()) as connection:
            return connection.execute("""
                SELECT name, contactnumber, remarks, submission_date
                FROM remarks
                ORDER BY contactnumber, id
            """).fetchall()

    def save_test_submission(self, submission: TestSubmissionRequest) -> str:
        with closing(self.connect()) as connection, connection:
            return self.insert_test_submission(connection, submission)

    def insert_test_submission(
        self, connection: sqlite3.Connection, submission: TestSubmissionRequest, *, candidate: str | None = None,
    ) -> str:
        submission_id = (
            f"SUB-{submission.submission_key.hex.upper()}"
            if submission.submission_key else f"SUB-{uuid.uuid4().hex[:8].upper()}"
        )
        conflict_clause = " ON CONFLICT (SubmissionID) DO NOTHING" if submission.submission_key else ""
        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        row = (
            submission_id,
            timestamp,
            str(submission.email_id or ""),
            submission.username,
            submission.contact_number,
            submission.student_class or "",
            submission.address,
            ", ".join(submission.subjects),
            submission.total_questions,
            submission.attempted_questions,
            submission.correct_answers,
            round(submission.score_percentage, 2),
            submission.total_time_taken_seconds,
            json.dumps([answer.model_dump() for answer in submission.answers], ensure_ascii=False),
            submission.board,
            candidate,
        )
        connection.execute(
            "INSERT INTO testsubmissions (SubmissionID, TimestampUTC, EmailID, Username, ContactNumber, Class, "
            "Address, SelectedSubjects, TotalQuestions, AttemptedQuestions, CorrectAnswers, ScorePercentage, "
            "TotalTimeTakenSeconds, DetailedResponsesJSON, Board, ChallengeCandidate) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)" + conflict_clause,
            row,
        )
        return submission_id


quiz_store = SQLiteQuizStore(settings.sqlite_database_file)
