# -*- coding: utf-8 -*-
"""Log redaction: secrets never reach a log file, whatever the caller forgot to strip."""
import logging
import re

_RULES = [
    (re.compile(r"(?i)(authorization\s*[:=]\s*)(bearer|basic)\s+[A-Za-z0-9._~+/=\-]+"), r"\1\2 [REDACTED]"),
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=\-]{12,}"), r"\1 [REDACTED]"),
    (re.compile(r"(?i)((?:pass(?:word|wd)?|secret|token|api[_-]?key|apikey|otp|csrf[_-]?token|session|cookie|jwt|private[_-]?key"
                r"|client[_-]?secret|access[_-]?key)[\w\-]*[\"']?\s*[:=]\s*[\"']?)([^\s\"'&,;}{]{1,})"), r"\1[REDACTED]"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"\b(?:ghp|gho|ghs|github_pat)_[A-Za-z0-9_]{20,}"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}"), "[REDACTED_SLACK_TOKEN]"),
    (re.compile(r"(?i)\b(mongodb(?:\+srv)?|postgres(?:ql)?|mysql|redis|cloudinary)://[^\s\"'<>]*@"), r"\1://[REDACTED]@"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}"), "[REDACTED_JWT]"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S), "[REDACTED_PRIVATE_KEY]"),
]
_EMAIL = re.compile(r"\b([A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]*@([A-Za-z0-9\-]+)\.([A-Za-z0-9.\-]+)\b")


def redact(text, mask_emails=True):
    """Return ``text`` with secrets removed. Always returns a str; never raises."""
    try:
        s = text if isinstance(text, str) else str(text)
        for rx, repl in _RULES:
            s = rx.sub(repl, s)
        if mask_emails:
            s = _EMAIL.sub(lambda m: "%s***@%s.%s" % (m.group(1), m.group(2)[:1] + "***", m.group(3).split(".")[-1]), s)
        return s
    except Exception:                                        # pragma: no cover
        return "[unprintable]"


def clean_value(value, limit=300):
    """One-line, length-limited, redacted text for a log field (also stops log-line injection via newlines)."""
    s = redact(value)
    s = re.sub(r"[\r\n\t\x00-\x08\x0b\x0c\x0e-\x1f]+", " ", s)
    return s[:limit]


class RedactingFilter(logging.Filter):
    """Attach to a handler: message AND arguments are redacted before they are formatted."""
    def filter(self, record):
        try:
            record.msg = redact(record.getMessage(), mask_emails=False)
            record.args = ()
            if record.exc_info:
                record.exc_text = redact(logging.Formatter().formatException(record.exc_info), mask_emails=False)
                record.exc_info = None
        except Exception:                                    # pragma: no cover
            pass
        return True
