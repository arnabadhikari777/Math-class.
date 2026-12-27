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


VIDEO_TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}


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
        from backend.services.note_storage import looks_like_pdf
        ok = looks_like_pdf(data)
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


def _mp4_ok(fh, size):
    """Walk the top-level boxes: a complete MP4/MOV has ftyp + moov (with a video track) and no box past the end."""
    pos, seen, video = 0, set(), False
    while pos + 8 <= size:
        fh.seek(pos)
        head = fh.read(16)
        length, kind = int.from_bytes(head[:4], "big"), head[4:8]
        header = 8
        if length == 1:
            length, header = int.from_bytes(head[8:16], "big"), 16
        elif length == 0:
            length = size - pos
        if length < header or pos + length > size:
            return False
        if kind == b"moov":
            if length > 32 * 1024 * 1024:
                return False
            fh.seek(pos)
            video = b"vide" in fh.read(length)
        seen.add(kind)
        pos += length
    return b"ftyp" in seen and video


def video_extension(filename):
    ext = os.path.splitext(secure_filename(os.path.basename(filename or "")) or "")[1].lower()
    return ext if ext in VIDEO_TYPES else None


def save_video(stream, filename, limit, folder=None):
    """Stream a video to the private folder, then check size and real content. Returns (stored, size, mime)."""
    ext = video_extension(filename)
    if not ext:
        raise FileError("Only MP4, MOV or WebM videos are allowed.")
    folder = folder or CHAT_FOLDER
    os.makedirs(folder, exist_ok=True)
    stored = uuid.uuid4().hex + ext
    final = os.path.join(folder, stored)
    tmp, size = final + ".part", 0
    try:
        with open(tmp, "xb") as out:
            for block in iter(lambda: stream.read(1 << 20), b""):
                size += len(block)
                if size > limit:
                    raise FileError("The video is larger than %d MB." % (limit // (1024 * 1024)))
                out.write(block)
        if not size:
            raise FileError("The file is empty.")
        with open(tmp, "rb") as fh:
            if ext == ".webm":
                head = fh.read(4096)
                ok = head[:4] == b"\x1a\x45\xdf\xa3" and b"webm" in head
            else:
                ok = _mp4_ok(fh, size)
        if not ok:
            raise FileError("This video looks damaged, incomplete or is not a real video file.")
        os.replace(tmp, final)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return stored, size, VIDEO_TYPES[ext]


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
    if not stored or os.path.basename(stored) != stored or "\\" in stored or "\x00" in stored or stored in (".", ".."):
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
