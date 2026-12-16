#!/usr/bin/env python3
"""Test double for an engine. FAKE_MODE selects a (mis)behaviour so the Go Engine Manager's failure handling can be tested.

normal | noisy_start | crash_on_health | hang_on_health | bad_response | wrong_id | wrong_name | degraded | ignore_shutdown
| answer_then_exit (answers the health request, then exits at once: the answer must never be lost)
| crash_once   (first process life: crash on the first request; later lives behave normally; FAKE_STATE_FILE marks the crash)
"""
import json, os, sys, time

MODE = os.environ.get("FAKE_MODE", "normal")
NAME = os.environ.get("FAKE_NAME", "fake-engine")
STATE = os.environ.get("FAKE_STATE_FILE", "")
T0 = time.monotonic()


def resp(rid, ok=True, data=None, err=None, name=None):
    return {"protocol_version": "2", "request_id": rid, "engine": {"name": name or NAME, "version": "0.0.1", "language": "python"},
            "ok": ok, "status": "succeeded" if ok else "failed", "data": data if ok else None, "error": None if ok else err}


def out(o):
    sys.stdout.write((o if isinstance(o, str) else json.dumps(o)) + "\n")
    sys.stdout.flush()


if MODE == "noisy_start":
    out(resp("req-unsolicited", data={"hello": True}))

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    req = json.loads(line)
    rid, op = req["request_id"], req["operation"]
    if STATE and MODE == "crash_once" and not os.path.exists(STATE):
        open(STATE, "w").write("crashed")
        os._exit(3)
    if op == "system.shutdown":
        if MODE == "ignore_shutdown":
            time.sleep(3600)
        out(resp(rid, data={"stopping": True}))
        break
    if op == "system.health":
        if MODE == "crash_on_health":
            os._exit(2)
        if MODE == "hang_on_health":
            time.sleep(3600)
        if MODE == "bad_response":
            out("this is not json")
            continue
        state = "degraded" if MODE == "degraded" else "ready"
        out(resp(rid, data={"state": state, "uptime_ms": int((time.monotonic() - T0) * 1000), "phase": 1, "details": {}}))
        if MODE == "answer_then_exit":
            os._exit(0)
        continue
    if MODE == "wrong_id":
        out(resp("req-someoneelse", data={"pong": True}))
        continue
    if MODE == "wrong_name":
        out(resp(rid, data={"pong": True}, name="impostor"))
        continue
    if op == "system.ping":
        out(resp(rid, data={"pong": True}))
    elif op == "system.describe":
        out(resp(rid, data={"name": NAME}))
    else:
        out(resp(rid, ok=False, err={"code": "unsupported_operation", "message": "nope", "retryable": False}))
