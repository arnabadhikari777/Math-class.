# -*- coding: utf-8 -*-
"""Files shared in student chat (PDF, Office, text). Images do NOT come here: they go to Cloudinary.

Files are kept in a PRIVATE folder (uploads/chat) and are only ever served through an authenticated route that
checks the reader belongs to the conversation (Cloudinary blocks PDF/ZIP delivery on new accounts by default and a
public link would have no access control anyway). Validation: whitelist of extensions, real file signature, size.
"""
import os
import uuid
import zipfile
from io import BytesIO

from werkzeug.utils import secure_filename

from backend.config import BASE_DIR
from backend.services import deletion_queue

CHAT_FOLDER = os.path.join(BASE_DIR, "uploads", "chat")
MAX_FILE_BYTES = 10 * 1024 * 1024
QUEUE_PREFIX = "chat:"      # deletion_queue only allows kind 'file' or 'cloudinary'; chat files are told apart by this prefix
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

TYPES = {        # extension -> (download mime type, kind of signature check)
    ".pdf": ("application/pdf", "pdf"),
    ".docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "word/"),
    ".xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xl/"),
    ".pptx": ("application/vnd.openxmlformats-officedocument.presentationml.presentation", "ppt/"),
    ".doc": ("application/msword", "ole"),
    ".xls": ("application/vnd.ms-excel", "ole"),
    ".ppt": ("application/vnd.ms-powerpoint", "ole"),
    ".txt": ("text/plain", "text"),
    ".csv": ("text/csv", "text"),
}


class FileError(ValueError):
    """The message is safe to show to the student."""


def allowed_label():
    return "PDF, Word, Excel, PowerPoint, TXT or CSV"


def validate(filename, data):
    """Returns (clean_name, extension, mime). Raises FileError."""
    name = secure_filename(os.path.basename(filename or "")) or ""
    ext = os.path.splitext(name)[1].lower()
    if ext not in TYPES:
        raise FileError("This file type is not allowed. You can send %s files or pictures." % allowed_label())
    if not data:
        raise FileError("The file is empty.")
    if len(data) > MAX_FILE_BYTES:
        raise FileError("The file is larger than %d MB." % (MAX_FILE_BYTES // (1024 * 1024)))
    mime, check = TYPES[ext]
    ok = False
    if check == "pdf":
        ok = b"%PDF-" in data[:1024]
    elif check == "ole":
        ok = data[:8] == OLE
    elif check == "text":
        ok = b"\x00" not in data[:8192]
        if ok:
            try:
                data[:200000].decode("utf-8")
            except UnicodeDecodeError as exc:
                ok = exc.start >= len(data[:200000]) - 4        # a cut inside a multi-byte character is fine
    else:                                                       # OOXML = zip with the right folder inside
        try:
            if data[:4] == b"PK\x03\x04" and zipfile.is_zipfile(BytesIO(data)):
                names = zipfile.ZipFile(BytesIO(data)).namelist()
                ok = "[Content_Types].xml" in names and any(n.startswith(check) for n in names)
        except (zipfile.BadZipFile, OSError):
            ok = False
    if not ok:
        raise FileError("This file looks damaged or is not a real %s file." % ext.lstrip(".").upper())
    return (name or "file" + ext), ext, mime


def save(data, ext, folder=None):
    """Atomic write under a random name; returns the stored name."""
    folder = folder or CHAT_FOLDER
    os.makedirs(folder, exist_ok=True)
    stored = uuid.uuid4().hex + ext
    final = os.path.join(folder, stored)
    tmp = final + ".part"
    with open(tmp, "xb") as fh:
        fh.write(data)
    os.replace(tmp, final)
    return stored


def path_of(stored, folder=None):
    folder = os.path.abspath(folder or CHAT_FOLDER)
    if not stored or os.path.basename(stored) != stored:
        raise ValueError("not a plain file name")
    return os.path.join(folder, stored)


def remove(stored, folder=None):
    p = path_of(stored, folder)
    if os.path.isfile(p):
        os.remove(p)


def discard(conn, stored, reason="chat file removed"):
    """Delete now; if that fails, keep a queue entry so it is retried (never silently orphaned)."""
    try:
        remove(stored)
    except OSError as exc:
        deletion_queue.enqueue(conn, "file", QUEUE_PREFIX + stored, "%s: %s" % (reason, exc))
