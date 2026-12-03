"""Import the configured Google Questions worksheet into a new SQLite question bank."""

import gspread
from google.oauth2.service_account import Credentials

from config import PROJECT_DIR, settings
from sqlite_service import QUESTION_COLUMNS, quiz_store


def import_questions() -> None:
    credentials = Credentials.from_service_account_file(
        str(PROJECT_DIR / settings.google_service_account_file),
        scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"],
    )
    spreadsheet = gspread.authorize(credentials).open_by_key(settings.google_spreadsheet_id)
    values = spreadsheet.worksheet(settings.questions_sheet_name).get_all_values()
    if not values or tuple(values[0]) != QUESTION_COLUMNS:
        raise ValueError(f"Expected question headers {QUESTION_COLUMNS}; got {tuple(values[0]) if values else ()}.")
    rows = [row for row in values[1:] if any(row)]
    imported = quiz_store.import_questions(rows)
    print(f"Imported {imported} questions into {quiz_store.database_file}")


if __name__ == "__main__":
    import_questions()
