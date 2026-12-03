from typing import List, Dict, Literal, Optional
from datetime import date
from uuid import UUID
from pydantic import BaseModel, EmailStr, Field, field_validator


SUBJECTS = ("Biology", "Chemistry", "Maths", "Physics", "Social")
ChallengeSubject = Literal["Biology", "Chemistry", "Maths", "Physics", "Social"]
AnswerOption = Literal["A", "B", "C", "D"]


class CandidateDetails(BaseModel):
    board: str | None = None
    fathername: str = Field(min_length=2, max_length=100)
    username: str = Field(min_length=2, max_length=100)
    contact_number: str = Field(min_length=7, max_length=20)
    school: str = Field(min_length=1, max_length=50)
    address: str = Field(min_length=5, max_length=500)

    @field_validator("username", "contact_number", "fathername", "address", "school", mode="before")
    @classmethod
    def strip_fields(cls, value):
        return value.strip() if isinstance(value, str) else value


class ChallengeRegistration(CandidateDetails):
    token: UUID


class ChallengeSession(BaseModel):
    token: UUID


class ContactLookup(BaseModel):
    contact_number: str = Field(pattern=r"^[0-9]{10}$")
    token: UUID | None = None


class ChallengeHistoryDownload(ChallengeSession):
    test_date: date


class ChallengeResume(ChallengeSession):
    board: str | None = None


class ChallengeRemark(ChallengeSession):
    remarks: str = Field(min_length=1, max_length=1024)

    @field_validator("remarks")
    @classmethod
    def validate_remarks(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Enter a remark before submitting.")
        return value


class ChallengeRound(ChallengeSession):
    subject: ChallengeSubject


class ChallengeAnswer(ChallengeRound):
    question_id: str
    option: AnswerOption


class ChallengeSubmission(ChallengeRound):
    answers: dict[str, AnswerOption] = Field(max_length=20)


class QuestionItem(BaseModel):
    id: str
    subject: str
    question: str
    options: Dict[str, str]  # {"A": "...", "B": "...", "C": "...", "D": "..."}
    correct_option: Optional[str] = None


class AnswerRecord(BaseModel):
    question_id: str
    subject: str
    question: str
    selected_option: Optional[str] = None
    correct_option: Optional[str] = None
    is_correct: bool = False
    time_spent_seconds: int = 0


class TestSubmissionRequest(BaseModel):
    board: str | None = None
    submission_key: UUID | None = None
    email_id: EmailStr | None = None
    username: str
    contact_number: str
    student_class: str | None = None
    address: str
    subjects: List[str]
    total_questions: int
    attempted_questions: int
    correct_answers: int
    score_percentage: float
    total_time_taken_seconds: int
    answers: List[AnswerRecord]


class ResultPdfAnswer(BaseModel):
    question: str
    selected_option: str | None
    correct_option: str | None
    is_correct: bool


class ResultPdfRequest(BaseModel):
    test_date: date | None = None
    student_name: str = Field(min_length=1, max_length=100)
    contact_number: str | None = None
    board: str | None = None
    subjects: list[str] = Field(default_factory=list)
    answers: list[ResultPdfAnswer] = Field(min_length=1, max_length=60)