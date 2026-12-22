# -*- coding: utf-8 -*-
"""Clear Chat, deletion lifecycles, backup, teacher restore and permanent deletion.

Rules
  * Clear Chat never deletes anything. It stores a per-student watermark: "I no longer see messages up to id N".
  * When BOTH students have cleared a message, it joins a deletion lifecycle (batch). The retention timer starts.
  * A batch is backed up outside the database and the project folder. Nothing is purged without a verified backup.
  * The teacher can restore a pending batch. After the retention period the worker removes rows, files and the backup.
"""
import hashlib
import json
import logging
import os
import shutil
import time
import urllib.error
import urllib.request
import uuid
from datetime import timedelta

from flask import request

from backend import config
from backend.core import app
from backend.db.connection import get_db
from backend.services import chat_files, image_service, image_store

log = logging.getLogger(__name__)
_FMT = "%Y-%m-%dT%H:%M:%S.%f"
_last_run = 0.0


class RecoveryError(Exception):
    """The message is safe to show to the teacher."""


def _now_dt():
    from backend.services.chat_service import _utcnow
    return _utcnow()


def _now():
    return _now_dt().strftime(_FMT)


# A message is cleared for student S when it is at or below S's watermark, unless a restore happened after that clear.
# ``{m}`` = table/alias of chat_messages, ``{s}`` = SQL expression for the student id.
def cleared_sql(m, s):
    return ("EXISTS (SELECT 1 FROM chat_clears cc WHERE cc.conversation_id={m}.conversation_id AND cc.student_id={s} "
            "AND {m}.id<=cc.upto_id AND NOT EXISTS (SELECT 1 FROM chat_deletion_items di JOIN chat_deletion_batches db "
            "ON db.id=di.batch_id WHERE di.message_id={m}.id AND db.state='restored' AND db.restored_at>=cc.cleared_at))"
            ).format(m=m, s=s)


def state_for(conn, cid, me):
    """What a browser needs to keep its local cache honest: the watermark and an ``epoch`` that changes on clear/restore."""
    row = conn.execute("SELECT upto_id, cleared_at FROM chat_clears WHERE conversation_id=? AND student_id=?",
                       (cid, me)).fetchone()
    restored = conn.execute("SELECT MAX(restored_at) FROM chat_deletion_batches WHERE conversation_id=?",
                            (cid,)).fetchone()[0]
    return {"cleared_upto": row["upto_id"] if row else 0,
            "epoch": "%s|%s" % (row["cleared_at"] if row else "", restored or "")}


# ------------------------------------------------------------------ clear
def clear(me, cid, upto=None):
    """Clear the chat for ONE student. Returns {cleared_upto, epoch, pending}."""
    from backend.services.chat_service import _member
    stamp = _now()
    batch_id = None
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conv = _member(conn, me, cid)
        top = conn.execute("SELECT COALESCE(MAX(id),0) FROM chat_messages WHERE conversation_id=?", (cid,)).fetchone()[0]
        # ``upto`` = newest message the student had on screen: something that arrives while the dialog is open survives.
        upto = top if upto is None else max(0, min(int(upto), top))
        conn.execute("INSERT INTO chat_clears (conversation_id, student_id, upto_id, cleared_at) VALUES (?,?,?,?) "
                     "ON CONFLICT(conversation_id, student_id) DO UPDATE SET "
                     "upto_id=MAX(upto_id, excluded.upto_id), cleared_at=excluded.cleared_at", (cid, me, upto, stamp))
        low, high = conv["user_low"], conv["user_high"]
        # cleared by both and not already waiting in a lifecycle
        ids = [r[0] for r in conn.execute(
            "SELECT m.id FROM chat_messages m WHERE m.conversation_id=? AND " + cleared_sql("m", "?") + " AND "
            + cleared_sql("m", "?") + " AND NOT EXISTS (SELECT 1 FROM chat_deletion_items i JOIN chat_deletion_batches b "
            "ON b.id=i.batch_id WHERE i.message_id=m.id AND b.state!='restored')", (cid, low, high))]
        if ids:
            first = conn.execute("SELECT MIN(cleared_at) FROM chat_clears WHERE conversation_id=?", (cid,)).fetchone()[0]
            purge_after = (_now_dt() + timedelta(days=config.CHAT_CLEAR_RETENTION_DAYS)).strftime(_FMT)
            batch_id = conn.execute(
                "INSERT INTO chat_deletion_batches (conversation_id, user_low, user_high, first_cleared_at, pending_at, "
                "purge_after) VALUES (?,?,?,?,?,?)", (cid, low, high, first, stamp, purge_after)).lastrowid
            conn.executemany("INSERT INTO chat_deletion_items (batch_id, message_id) VALUES (?,?)",
                             [(batch_id, i) for i in ids])
        result = state_for(conn, cid, me)
        conn.commit()
    result["pending"] = bool(batch_id)
    result["batch_id"] = batch_id                      # the caller backs it up; the worker retries if that fails
    return result


# ------------------------------------------------------------------ backup
def backup_root():
    return os.path.abspath(config.CHAT_BACKUP_DIR)


def _sha_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def fetch_image(url):
    """Bytes of one of our own Cloudinary pictures (never any other host)."""
    if not url.startswith("https://res.cloudinary.com/"):
        raise RecoveryError("Unexpected picture address.")
    with urllib.request.urlopen(url, timeout=20) as resp:  # noqa: S310 - fixed https host, checked above
        data = resp.read(30 * 1024 * 1024 + 1)
    if not data or len(data) > 30 * 1024 * 1024:
        raise RecoveryError("The picture could not be read completely.")
    return data


def _rows(conn, sql, ids):
    out = []
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        out += [dict(r) for r in conn.execute(sql % ",".join("?" * len(part)), part)]
    return out


def ensure_backup(batch_id):
    """Create the backup of a pending batch if it does not exist yet. Returns True when a verified backup exists."""
    try:
        with get_db() as conn:
            batch = conn.execute("SELECT * FROM chat_deletion_batches WHERE id=?", (batch_id,)).fetchone()
            if batch is None or batch["state"] != "pending":
                return False
            if batch["backup_name"]:
                return True
            ids = [r[0] for r in conn.execute("SELECT message_id FROM chat_deletion_items WHERE batch_id=?", (batch_id,))]
            messages = _rows(conn, "SELECT * FROM chat_messages WHERE id IN (%s) ORDER BY id", ids)
            edits = _rows(conn, "SELECT * FROM chat_message_edits WHERE message_id IN (%s)", ids)
            hidden = _rows(conn, "SELECT * FROM chat_message_hidden WHERE message_id IN (%s)", ids)
        root = backup_root()
        # the time part keeps names unique even if the database is ever restored from an older copy
        name = "batch-%d-%s" % (batch_id, batch["pending_at"].replace(":", "").replace(".", ""))
        tmp, final = os.path.join(root, "%s.%s.tmp" % (name, uuid.uuid4().hex)), os.path.join(root, name)
        os.makedirs(os.path.join(tmp, "files"), mode=0o700)
        files = []
        for m in messages:
            if m["deleted_for_all"]:
                continue
            if m["attachment_file"]:
                entry, stored = "files/" + m["attachment_file"], m["attachment_file"]
                shutil.copyfile(chat_files.path_of(stored), os.path.join(tmp, entry))
                files.append({"message_id": m["id"], "type": "file", "path": entry, "stored": stored})
            elif m["attachment_url"]:
                entry = "files/image-%d" % m["id"]
                with open(os.path.join(tmp, entry), "wb") as fh:
                    fh.write(fetch_image(m["attachment_url"]))
                files.append({"message_id": m["id"], "type": "image", "path": entry})
        for f in files:
            full = os.path.join(tmp, f["path"])
            f["size"], f["sha256"] = os.path.getsize(full), _sha_file(full)
        manifest = {"version": 1, "batch_id": batch_id, "conversation_id": batch["conversation_id"],
                    "user_ids": [batch["user_low"], batch["user_high"]], "message_ids": ids,
                    "messages": messages, "edits": edits, "hidden": hidden, "files": files}
        raw = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")
        with open(os.path.join(tmp, "manifest.json"), "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        shutil.rmtree(final, ignore_errors=True)
        os.replace(tmp, final)
        digest = hashlib.sha256(raw).hexdigest()
        verify_backup(name, digest, [m["id"] for m in messages])   # rows of a deleted account are already gone
        with get_db() as conn:
            saved = conn.execute("UPDATE chat_deletion_batches SET backup_name=?, backup_sha256=?, backup_error=NULL "
                                 "WHERE id=? AND state='pending'", (name, digest, batch_id)).rowcount
            conn.commit()
        return bool(saved)
    except Exception as exc:
        log.error("chat backup of batch %s failed: %s", batch_id, type(exc).__name__)
        try:
            with get_db() as conn:
                conn.execute("UPDATE chat_deletion_batches SET backup_error=? WHERE id=?",
                             (type(exc).__name__, batch_id))
                conn.commit()
        except Exception:
            log.exception("could not record the backup error")
        return False


def verify_backup(name, digest, ids):
    """Return the manifest, or raise RecoveryError if anything is missing or changed."""
    broken = RecoveryError("The backup is missing or damaged. Nothing was restored.")
    if not name or os.path.basename(name) != name:
        raise broken
    folder = os.path.join(backup_root(), name)
    try:
        with open(os.path.join(folder, "manifest.json"), "rb") as fh:
            raw = fh.read()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise broken
        manifest = json.loads(raw.decode("utf-8"))
        have = {m["id"] for m in manifest["messages"]}
        if not set(ids) <= have:
            raise broken
        for f in manifest["files"]:
            full = os.path.join(folder, f["path"])
            if os.path.getsize(full) != f["size"] or _sha_file(full) != f["sha256"]:
                raise broken
    except (OSError, ValueError, KeyError, TypeError):
        raise broken
    return manifest


def _drop_backup(name):
    if name and os.path.basename(name) == name:
        shutil.rmtree(os.path.join(backup_root(), name), ignore_errors=True)


# ------------------------------------------------------------------ teacher: list + restore
def recovery_list():
    with get_db() as conn:
        rows = conn.execute(
            "SELECT b.*, a.name AS name_a, z.name AS name_b, "
            "(SELECT COUNT(*) FROM chat_deletion_items i WHERE i.batch_id=b.id) AS messages "
            "FROM chat_deletion_batches b LEFT JOIN students a ON a.id=b.user_low "
            "LEFT JOIN students z ON z.id=b.user_high WHERE b.state='pending' AND b.purge_after>? "
            "ORDER BY b.pending_at DESC, b.id DESC", (_now(),)).fetchall()
    out = []
    for r in rows:
        left = (_parse(r["purge_after"]) - _now_dt()).total_seconds()
        out.append({"id": r["id"], "name_a": r["name_a"] or "Deleted account", "name_b": r["name_b"] or "Deleted account",
                    "cleared_at": r["first_cleared_at"], "pending_at": r["pending_at"], "messages": r["messages"],
                    "days_left": max(1, int(-(-left // 86400))), "backup_ok": bool(r["backup_name"])})
    return out


def _parse(value):
    from datetime import datetime
    return datetime.strptime(value, _FMT)


def restore(batch_id):
    """Restore one pending lifecycle. Returns "restored" or "already" (safe to press twice)."""
    with get_db() as conn:
        batch = conn.execute("SELECT * FROM chat_deletion_batches WHERE id=?", (batch_id,)).fetchone()
    if batch is None:
        raise RecoveryError("This chat is no longer available for recovery.")
    if batch["state"] == "restored":
        return "already"
    if batch["state"] != "pending" or batch["purge_after"] <= _now():
        raise RecoveryError("The retention period is over. This chat can no longer be restored.")
    if not batch["backup_name"] and not ensure_backup(batch_id):
        raise RecoveryError("The backup is not complete yet, so this chat cannot be restored safely.")
    with get_db() as conn:
        batch = conn.execute("SELECT * FROM chat_deletion_batches WHERE id=?", (batch_id,)).fetchone()
        ids = [r[0] for r in conn.execute("SELECT message_id FROM chat_deletion_items WHERE batch_id=?", (batch_id,))]
    manifest = verify_backup(batch["backup_name"], batch["backup_sha256"], ids)
    folder = os.path.join(backup_root(), batch["backup_name"])
    images = {}
    for f in manifest["files"]:                    # put back anything that was lost since the backup was made
        source = os.path.join(folder, f["path"])
        if f["type"] == "file":
            target = chat_files.path_of(f["stored"])
            if not os.path.isfile(target) or _sha_file(target) != f["sha256"]:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.copyfile(source, target + ".part")
                os.replace(target + ".part", target)
        else:
            msg = next(m for m in manifest["messages"] if m["id"] == f["message_id"])
            try:
                fetch_image(msg["attachment_url"])
            except urllib.error.HTTPError as exc:
                if exc.code != 404:
                    raise RecoveryError("Cloudinary could not be reached. Please try again later.")
                with open(source, "rb") as fh:
                    data = fh.read()
                kind = image_store.detect_type(data[:16]) or "jpeg"
                try:
                    images[f["message_id"]] = image_store.upload("restored.%s" % ("jpg" if kind == "jpeg" else kind),
                                                                 data, "chat", limit=30 * 1024 * 1024)
                except image_store.ImageStoreError:
                    raise RecoveryError("A picture could not be uploaded again. Please try again later.")
            except OSError:
                raise RecoveryError("Cloudinary could not be reached. Please try again later.")
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("UPDATE chat_deletion_batches SET state='restored', restored_at=? "
                            "WHERE id=? AND state='pending'", (_now(), batch_id)).rowcount:
            conn.rollback()
            return "already"
        if conn.execute("SELECT 1 FROM chat_conversations WHERE id=?", (batch["conversation_id"],)).fetchone() is None:
            conn.rollback()
            raise RecoveryError("One of these accounts no longer exists, so the chat cannot be restored.")
        for table, rows in (("chat_messages", manifest["messages"]), ("chat_message_edits", manifest["edits"]),
                            ("chat_message_hidden", manifest["hidden"])):
            cols_now = {r[1] for r in conn.execute("PRAGMA table_info(%s)" % table)}
            for row in rows:
                cols = [c for c in row if c in cols_now]
                conn.execute("INSERT OR IGNORE INTO %s (%s) VALUES (%s)"
                             % (table, ",".join(cols), ",".join("?" * len(cols))), [row[c] for c in cols])
        for mid, info in images.items():
            conn.execute("UPDATE chat_messages SET attachment_url=?, attachment_public_id=? WHERE id=?",
                         (info["url"], info["public_id"], mid))
        conn.commit()
    _drop_backup(batch["backup_name"])             # the chat is live again; keeping a copy would outlive its purpose
    return "restored"


# ------------------------------------------------------------------ permanent deletion
def _purge(batch_id):
    """Remove rows first (one transaction, remembering the files), then files, pictures and the backup, then the record.
    A crash at any point leaves a 'purging' batch that the next run finishes."""
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        batch = conn.execute("SELECT * FROM chat_deletion_batches WHERE id=?", (batch_id,)).fetchone()
        if batch is None or batch["state"] == "restored":
            conn.rollback()
            return False
        if batch["state"] == "pending":
            ids = [r[0] for r in conn.execute("SELECT message_id FROM chat_deletion_items WHERE batch_id=?", (batch_id,))]
            rows = _rows(conn, "SELECT attachment_file, attachment_public_id FROM chat_messages WHERE id IN (%s)", ids)
            refs = {"files": [r["attachment_file"] for r in rows if r["attachment_file"]],
                    "images": [r["attachment_public_id"] for r in rows if r["attachment_public_id"]]}
            conn.execute("UPDATE chat_deletion_batches SET state='purging', purge_refs=? WHERE id=?",
                         (json.dumps(refs), batch_id))
            for mid in ids:
                conn.execute("DELETE FROM chat_message_edits WHERE message_id=?", (mid,))
                conn.execute("DELETE FROM chat_message_hidden WHERE message_id=?", (mid,))
                conn.execute("DELETE FROM chat_messages WHERE id=?", (mid,))
                conn.execute("DELETE FROM chat_deletion_items WHERE message_id=? AND batch_id!=?", (mid, batch_id))
        else:
            refs = json.loads(batch["purge_refs"] or "{}")
        conn.commit()
    for stored in refs.get("files", []):
        with get_db() as conn:
            chat_files.discard(conn, stored, "chat retention period ended")
            conn.commit()
    for public_id in refs.get("images", []):
        image_service.discard_orphan(public_id, "chat retention period ended")
    _drop_backup(batch["backup_name"])
    with get_db() as conn:
        conn.execute("DELETE FROM chat_deletion_items WHERE batch_id=?", (batch_id,))
        conn.execute("DELETE FROM chat_deletion_batches WHERE id=?", (batch_id,))
        # restored records that no longer cover any message are finished too
        conn.execute("DELETE FROM chat_deletion_batches WHERE state='restored' AND id NOT IN "
                     "(SELECT batch_id FROM chat_deletion_items)")
        conn.commit()
    return True


def run_due(limit=20):
    """Retry missing backups and purge expired lifecycles. Safe to run any number of times. Never raises."""
    done = {"backed_up": 0, "purged": 0, "failed": 0}
    try:
        root = backup_root()                       # half-written backups left by a crash
        for name in os.listdir(root) if os.path.isdir(root) else []:
            path = os.path.join(root, name)
            if name.endswith(".tmp") and time.time() - os.path.getmtime(path) > 86400:
                shutil.rmtree(path, ignore_errors=True)
        with get_db() as conn:
            missing = [r[0] for r in conn.execute("SELECT id FROM chat_deletion_batches WHERE state='pending' "
                                                  "AND backup_name IS NULL ORDER BY id LIMIT ?", (limit,))]
        for bid in missing:
            done["backed_up" if ensure_backup(bid) else "failed"] += 1
        with get_db() as conn:
            due = [r[0] for r in conn.execute(
                "SELECT id FROM chat_deletion_batches WHERE state='purging' OR (state='pending' AND purge_after<=? "
                "AND backup_name IS NOT NULL) ORDER BY purge_after LIMIT ?", (_now(), limit))]
        for bid in due:
            try:
                done["purged"] += 1 if _purge(bid) else 0
            except Exception:
                done["failed"] += 1
                log.exception("chat purge of batch %s failed; it will be retried", bid)
    except Exception:
        log.exception("chat retention worker failed")
    return done


@app.after_request
def _inline_worker(response):
    """PythonAnywhere free has no dependable scheduler: run at most hourly, after a response has been sent."""
    global _last_run
    if not app.config.get("TESTING") and request.endpoint != "static" and time.time() - _last_run >= 3600:
        _last_run = time.time()
        response.call_on_close(run_due)
    return response
