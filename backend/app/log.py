"""Logging setup. Phone numbers are masked in every log line (e.g. 91XXXXXX1234).

(Named `log.py` rather than `logging.py` so it can't be confused with Python's own
`logging` module.)
"""

import logging
import re

# 10–15 digit runs look like phone numbers / WhatsApp ids.
_PHONE_RE = re.compile(r"(?<!\d)(\d{2})(\d{4,9})(\d{4})(?!\d)")


def mask_phone(text: str) -> str:
    return _PHONE_RE.sub(lambda m: m.group(1) + "X" * len(m.group(2)) + m.group(3), text)


class MaskingFormatter(logging.Formatter):
    """Wraps another formatter and masks phone numbers in its finished output.

    Masking the final string (instead of editing the log record) works with any
    formatter, including uvicorn's access-log formatter.
    """

    def __init__(self, inner: logging.Formatter) -> None:
        super().__init__()
        self.inner = inner

    def format(self, record: logging.LogRecord) -> str:
        return mask_phone(self.inner.format(record))


def _wrap(handler: logging.Handler) -> None:
    if not isinstance(handler.formatter, MaskingFormatter):
        handler.setFormatter(MaskingFormatter(handler.formatter or logging.Formatter()))


def setup_logging(level: int = logging.INFO) -> None:
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root.addHandler(handler)
    root.setLevel(level)
    for h in root.handlers:
        _wrap(h)
    # uvicorn has its own handlers; mask those too.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        for h in logging.getLogger(name).handlers:
            _wrap(h)
    logging.getLogger("uvicorn.access").addFilter(_not_a_health_check)


def _not_a_health_check(record: logging.LogRecord) -> bool:
    """Successful GET /health calls (every few seconds) would bury the useful lines."""
    line = record.getMessage()
    return not ('"GET /health ' in line and line.endswith(" 200"))


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
