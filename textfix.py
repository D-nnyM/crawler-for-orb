"""Reading page text in the right character set, and repairing text that was read in the wrong one."""

import re

_HEADER_CHARSET = re.compile(r"charset\s*=\s*[\"']?([\w.:-]+)", re.I)
_META_CHARSET = re.compile(rb"<meta[^>]+charset\s*=\s*[\"']?\s*([\w.:-]+)", re.I)
# the telltale pairs when UTF-8 text was read as Windows-1252 / Latin-1: "Ã©", "â€™", "Â " ...
_MOJIBAKE = re.compile("[ÂÃâ][\u0080-¿Œ-ƒ–-›€™]")


def _known(name):
    try:
        return __import__("codecs").lookup(name).name
    except LookupError:
        return None


def decode_body(body, content_type=""):
    """Page bytes to text: BOM, then the charset in the HTTP header, then the one in the page's <meta>, then UTF-8,
    then Windows-1252. A header that says Latin-1 over bytes that are valid UTF-8 is treated as a mislabel, which is
    what requests' default for headers without a charset would otherwise produce."""
    if body.startswith(b"\xef\xbb\xbf"):
        return body[3:].decode("utf-8", errors="replace")
    declared = None
    m = _HEADER_CHARSET.search(content_type or "")
    if m:
        declared = _known(m.group(1))
    if declared is None:
        m2 = _META_CHARSET.search(body[:4096])
        if m2:
            declared = _known(m2.group(1).decode("ascii", "ignore"))
    if declared and declared not in ("iso8859-1", "ascii"):
        return body.decode(declared, errors="replace")
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError:
        return body.decode(declared or "cp1252", errors="replace")


_SEQUENCE = re.compile(
    "[\u00c2-\u00f4][\u0080-\u00bf\u0152\u0153\u0160\u0161\u0178\u017d\u017e\u0192\u02c6\u02dc\u2013-\u203a\u20ac\u2122]{1,3}"
)


def _repair(m):
    for enc in ("cp1252", "latin-1"):
        try:
            return m.group(0).encode(enc).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
    return m.group(0)


def fix_mojibake(text):
    """Repair text that is UTF-8 read as Windows-1252 ("NimaÃ«l" -> "Nimaël"), one garbled sequence at a time, so a
    string that is only partly garbled, or was cut in the middle of a character, is still repaired where it can be.
    Text that is already fine is returned unchanged."""
    if not text or not _MOJIBAKE.search(text):
        return text
    return _SEQUENCE.sub(_repair, text)


EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


def redact_emails(text):
    """Replace e-mail addresses with [email]: the project stores public pages, never people's contact details."""
    return EMAIL_RE.sub("[email]", text) if isinstance(text, str) and "@" in text else text
