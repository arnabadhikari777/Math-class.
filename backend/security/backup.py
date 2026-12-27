# -*- coding: utf-8 -*-
"""Secure, verifiable SQLite backups and safe restores (no new service, works on PythonAnywhere's free plan).

Backup  = SQLite online-backup API (consistent even while the site runs) -> PRAGMA integrity_check -> SHA-256 manifest ->
          optional encryption (Fernet / AES-128-CBC + HMAC from the `cryptography` package, key in BACKUP_ENCRYPTION_KEY) ->
          owner-only file permissions -> old backups pruned.
Verify  = recompute the checksum, decrypt (if needed) and run integrity_check on the copy.
Restore = verify first, keep a SAFETY copy of the current database, replace atomically, never without ``apply=True``.

Uploaded files (uploads/notes, uploads/chat) are NOT inside the database: copy those folders separately (see the guide).
"""
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from datetime import datetime

MANIFEST_SUFFIX = ".manifest.json"


class BackupError(Exception):
    """The message is safe to print."""


def make_key():
    from cryptography.fernet import Fernet
    return Fernet.generate_key().decode()


def _fernet(key):
    try:
        from cryptography.fernet import Fernet
    except ImportError as exc:
        raise BackupError("Encryption needs the 'cryptography' package (pip install cryptography).") from exc
    if not key:
        raise BackupError("Set BACKUP_ENCRYPTION_KEY (create one with: python scripts/secure_backup.py --make-key).")
    try:
        return Fernet(key.encode() if isinstance(key, str) else key)
    except Exception as exc:
        raise BackupError("BACKUP_ENCRYPTION_KEY is not a valid key.") from exc


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def integrity(db_path):
    """-> (ok: bool, detail: str). Opens read-only."""
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % db_path.replace("?", "%3f"), uri=True)
    except sqlite3.Error as exc:
        return False, "cannot open: %s" % exc
    try:
        res = [r[0] for r in conn.execute("PRAGMA integrity_check").fetchall()]
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        if res != ["ok"]:
            return False, "integrity_check: " + "; ".join(res[:3])
        return True, "ok" + ("" if not fk else " (%d foreign-key warning(s) already present in the data)" % len(fk))
    except sqlite3.Error as exc:
        return False, str(exc)
    finally:
        conn.close()


def _counts(db_path):
    out = {}
    conn = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
    try:
        for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"):
            out[name] = conn.execute('SELECT COUNT(*) FROM "%s"' % name.replace('"', '""')).fetchone()[0]
    finally:
        conn.close()
    return out


def _chmod(path):
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def create_backup(db_file, out_dir, encrypt=False, key=None, keep=10):
    """Returns the path of the finished backup file. Raises BackupError if the copy is not healthy."""
    if not os.path.isfile(db_file):
        raise BackupError("Database file not found: %s" % db_file)
    os.makedirs(out_dir, exist_ok=True)
    try:
        os.chmod(out_dir, 0o700)
    except OSError:
        pass
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    plain = os.path.join(out_dir, "database-%s.db" % stamp)
    src = sqlite3.connect(db_file, timeout=30)
    dst = sqlite3.connect(plain)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    ok, detail = integrity(plain)
    if not ok:
        os.remove(plain)
        raise BackupError("The backup copy failed the integrity check (%s). Nothing was kept." % detail)
    counts = _counts(plain)
    final = plain
    if encrypt:
        token = _fernet(key).encrypt(open(plain, "rb").read())
        final = plain + ".enc"
        with open(final, "wb") as fh:
            fh.write(token)
        os.remove(plain)
    _chmod(final)
    manifest = {"file": os.path.basename(final), "created_at": datetime.now().isoformat(timespec="seconds"),
                "sha256": sha256_file(final), "size": os.path.getsize(final), "encrypted": bool(encrypt),
                "integrity": detail, "row_counts": counts, "format": 1}
    mpath = final + MANIFEST_SUFFIX
    with open(mpath, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=1)
    _chmod(mpath)
    _prune(out_dir, keep)
    return final


def _prune(out_dir, keep):
    files = sorted(f for f in os.listdir(out_dir) if f.startswith("database-") and (f.endswith(".db") or f.endswith(".db.enc")))
    for name in files[:-max(1, int(keep))]:
        for p in (os.path.join(out_dir, name), os.path.join(out_dir, name + MANIFEST_SUFFIX)):
            try:
                os.remove(p)
            except OSError:
                pass


def _load_manifest(path):
    mpath = path + MANIFEST_SUFFIX
    if not os.path.isfile(mpath):
        raise BackupError("No manifest next to the backup (%s). A backup without its manifest cannot be verified." % os.path.basename(mpath))
    try:
        return json.load(open(mpath, encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BackupError("The manifest is unreadable.") from exc


def _plain_copy(path, manifest, key, workdir):
    """Decrypt (when needed) into ``workdir`` and return the path of a plain SQLite file."""
    if not manifest.get("encrypted"):
        target = os.path.join(workdir, "verify.db")
        shutil.copyfile(path, target)
        return target
    from cryptography.fernet import InvalidToken
    try:
        data = _fernet(key).decrypt(open(path, "rb").read())
    except InvalidToken as exc:
        raise BackupError("Wrong BACKUP_ENCRYPTION_KEY, or the encrypted backup was modified.") from exc
    target = os.path.join(workdir, "verify.db")
    with open(target, "wb") as fh:
        fh.write(data)
    return target


def verify_backup(path, key=None):
    """-> dict(ok=True, ...). Raises BackupError with a plain explanation when anything is wrong."""
    if not os.path.isfile(path):
        raise BackupError("Backup file not found: %s" % path)
    manifest = _load_manifest(path)
    if sha256_file(path) != manifest.get("sha256"):
        raise BackupError("CHECKSUM MISMATCH: the backup file changed after it was made (damaged or tampered). Do not restore it.")
    with tempfile.TemporaryDirectory() as tmp:
        plain = _plain_copy(path, manifest, key, tmp)
        ok, detail = integrity(plain)
        if not ok:
            raise BackupError("The backup does not pass the SQLite integrity check: %s" % detail)
        counts = _counts(plain)
    if counts != manifest.get("row_counts", counts):
        raise BackupError("Row counts differ from the manifest.")
    return {"ok": True, "file": os.path.basename(path), "encrypted": manifest.get("encrypted", False),
            "created_at": manifest.get("created_at"), "tables": len(counts), "rows": sum(counts.values())}


def restore_backup(path, db_file, key=None, apply=False, safety_dir=None):
    """Verify, then (only with apply=True) replace ``db_file``. The current database is first copied to a safety backup.
    Returns a dict describing what happened. The web app must be stopped / reloaded around a real restore."""
    info = verify_backup(path, key)
    info["applied"] = False
    if not apply:
        info["note"] = "Verified only. Nothing was changed. Run again with --apply to restore."
        return info
    manifest = _load_manifest(path)
    safety = None
    if os.path.isfile(db_file):
        safety = create_backup(db_file, safety_dir or os.path.join(os.path.dirname(os.path.abspath(db_file)), "backups", "pre-restore"),
                               keep=20)
    folder = os.path.dirname(os.path.abspath(db_file)) or "."
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        plain = _plain_copy(path, manifest, key, tmp)
        staged = os.path.join(folder, ".restore-%d.tmp" % os.getpid())
        shutil.copyfile(plain, staged)
    ok, detail = integrity(staged)
    if not ok:
        os.remove(staged)
        raise BackupError("Restore stopped before replacing anything: %s" % detail)
    for suffix in ("-wal", "-shm"):
        try:
            os.remove(db_file + suffix)
        except OSError:
            pass
    os.replace(staged, db_file)
    _chmod(db_file)
    info.update(applied=True, safety_backup=safety,
                note="Restored. Reload the web app. To undo, restore the safety backup: %s" % (safety or "(there was no previous database)"))
    return info
