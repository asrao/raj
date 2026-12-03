from datetime import datetime


def parse_report_timestamp(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value.strip().removesuffix(" UTC")).replace(tzinfo=None)
    except ValueError:
        return None


def format_report_date(value: str) -> str:
    timestamp = parse_report_timestamp(value)
    return timestamp.strftime("%d/%m/%Y") if timestamp else value
