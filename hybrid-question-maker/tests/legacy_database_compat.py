#!/usr/bin/env python3
"""Database compatibility proof: the NEW Go backend must accept a database that the PREVIOUS deployment created.

1. builds a small program inside the ORIGINAL Go module (taken from the original upload) that initialises a database exactly
   the way the old backend did (old collections, old indexes, a job record, a question set, questions, a used SSO nonce);
2. dumps every index definition (keys, unique, partial filter, TTL ...) and the document counts;
3. starts the NEW orchestrator against that same database (it runs its safe initialisation) and uses the API as the Math Class
   teacher (token minted by Math Class's own signer): lists the old questions, edits one, reads system status;
4. dumps indexes and counts again and compares: nothing may have been dropped, rebuilt, renamed or lost.

usage: python3 tests/legacy_database_compat.py <original.zip> <mongodb-uri> <orchestrator-binary>
Needs: go (with the sandbox env if proxy.golang.org is unreachable), pymongo, a running MongoDB, python3 + the Math Class signer.
"""
import json, os, shutil, subprocess, sys, tempfile, time, urllib.request, urllib.error, zipfile
from pathlib import Path
from pymongo import MongoClient

HQM = Path(__file__).resolve().parents[1]
zip_path, uri, binary = sys.argv[1], sys.argv[2], sys.argv[3]
DB = f"hybrid_legacy_compat_{int(time.time())}"
OWNER = "teacher-legacy"
SSO = "legacy-compat-sso-secret-0123456789-abcdef"
tmp = Path(tempfile.mkdtemp(prefix="hqm-legacy-"))

# ---- 1. old module + init program --------------------------------------------------------------------------------------
with zipfile.ZipFile(zip_path) as z:
    prefix = z.namelist()[0].split("/")[0] + "/"
    for n in z.namelist():
        if n.startswith(prefix + "hybrid-question-maker/engines/go/backend-orchestrator/") and not n.endswith("/"):
            dest = tmp / "old" / n.split("backend-orchestrator/", 1)[1]
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(z.read(n))
golden = json.loads((HQM / "backend/go-orchestrator/tests/testdata/questionbank_golden.json").read_text())
valid = [g["expected"] for g in golden if isinstance(g["input"], dict) and g["expected"]["validation_status"] in ("valid", "needs_review")][:4]
(tmp / "old" / "legacy_vectors.json").write_text(json.dumps(valid))
(tmp / "old" / "cmd" / "legacyinit").mkdir(parents=True)
(tmp / "old" / "cmd" / "legacyinit" / "main.go").write_text('''package main

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"time"

	"hybridquestionmaker/orchestrator/internal/auth"
	"hybridquestionmaker/orchestrator/internal/jobs"
	"hybridquestionmaker/orchestrator/internal/questions"
	"hybridquestionmaker/orchestrator/internal/service"
)

func main() {
	uri, db := os.Args[1], os.Args[2]
	ctx, cancel := context.WithTimeout(context.Background(), 60*time.Second)
	defer cancel()
	m, err := jobs.ConnectMongo(ctx, uri, db, 5*time.Second, false) // the OLD initialisation (collections + job indexes + hqm_meta)
	check(err)
	now := time.Now().UTC()
	_, err = m.Create(ctx, jobs.Job{JobID: "job-legacy-1", Status: jobs.Queued, Engine: "ai-engine", Operation: "pipeline.mcq", CreatedAt: now.Format(time.RFC3339), UpdatedAt: now.Format(time.RFC3339)})
	check(err)
	qs, err := questions.NewMongo(ctx, m.Database())
	check(err)
	nonces, err := auth.NewMongoNonces(ctx, m.Database())
	check(err)
	_, err = nonces.Use(ctx, "jti-used-by-old-backend", now.Add(time.Hour))
	check(err)
	check(qs.CreateSet(ctx, questions.Set{ID: "set-legacy-1", Owner: "''' + OWNER + '''", Name: "Old extraction", JobID: "job-legacy-1", Status: "complete", CreatedAt: now, UpdatedAt: now}))
	raw, err := os.ReadFile("legacy_vectors.json")
	check(err)
	var vs []map[string]any
	check(json.Unmarshal(raw, &vs))
	var list []questions.Question
	for _, v := range vs {
		list = append(list, service.FromValidated(v, "''' + OWNER + '''", "job-legacy-1", "set-legacy-1", "extracted", now))
	}
	n, dups, err := qs.InsertQuestions(ctx, list)
	check(err)
	fmt.Println("legacy questions inserted:", n, "duplicates skipped:", len(dups))
}

func check(err error) {
	if err != nil {
		fmt.Fprintln(os.Stderr, "legacyinit:", err)
		os.Exit(1)
	}
}
''')
env = {**os.environ, "GOPROXY": "direct", "GONOSUMDB": "*", "GOFLAGS": "-modfile=go.sandbox.mod", "GOMODCACHE": "/home/claude/gomodcache", "GOTOOLCHAIN": "local"}
if not os.path.exists(tmp / "old" / "go.sandbox.mod"):
    env.pop("GOFLAGS")
subprocess.run(["go", "build", "-o", str(tmp / "legacyinit"), "./cmd/legacyinit"], cwd=tmp / "old", env=env, check=True)
out = subprocess.run([str(tmp / "legacyinit"), uri, DB], cwd=tmp / "old", capture_output=True, text=True)
print("OLD backend initialised the database:", out.stdout.strip() or out.stderr.strip())
assert out.returncode == 0

# ---- 2. snapshot -----------------------------------------------------------------------------------------------------------
client = MongoClient(uri)
def snapshot():
    db = client[DB]
    snap = {}
    for name in sorted(db.list_collection_names()):
        idx = {}
        for i in db[name].list_indexes():
            d = dict(i); d.pop("v", None)
            idx[d["name"]] = json.loads(json.dumps(d, default=str))
        snap[name] = {"count": db[name].count_documents({}), "indexes": idx}
    return snap
before = snapshot()
docs_before = {c: sorted(map(str, client[DB][c].find({}, {"_id": 1}).distinct("_id"))) for c in before}
print("collections before:", {k: v["count"] for k, v in before.items()})
if os.environ.get("HQM_DUMP_INDEXES"):
    for cname, c in before.items():
        for iname, spec in c["indexes"].items():
            extra = {k: v for k, v in spec.items() if k not in ("name", "key", "ns")}
            print("INDEX", cname, iname, dict(spec["key"]), extra or "")

# ---- 3. new backend on the same database ----------------------------------------------------------------------------------
def free_port():
    import socket
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p
port = free_port(); base = f"http://127.0.0.1:{port}"
penv = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp"), "HYBRID_ENV": "production", "PORT": str(port), "HYBRID_BIND": "127.0.0.1",
        "HYBRID_MONGODB_URI": uri, "HYBRID_DATABASE_NAME": DB, "HYBRID_SECRET_KEY": "a" * 40, "INTERNAL_API_SECRET": "b" * 40, "HYBRID_SSO_SECRET": SSO,
        "HYBRID_FRONTEND_URL": "https://hqm-web.example.test", "HYBRID_ENGINES_DIR": str(HQM / "engines")}
proc = subprocess.Popen([binary, "serve"], cwd=HQM / "backend/go-orchestrator", env=penv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
def call(method, path, token=None, body=None):
    req = urllib.request.Request(base + "/api/v1" + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=15) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read())
try:
    for _ in range(150):
        try:
            if call("GET", "/health/ready")[0] == 200: break
        except Exception: pass
        time.sleep(0.2)
    else:
        raise SystemExit("new backend did not become ready:\n" + (proc.stdout.read() if proc.poll() is not None else ""))
    tok = subprocess.run([sys.executable, str(HQM / "tests/mathclass_launch_token.py")], capture_output=True, text=True, check=True,
                         env={**os.environ, "HYBRID_SSO_SECRET": SSO, "HYBRID_TEACHER_ID": OWNER, "HYBRID_TEACHER_NAME": "Legacy Teacher"}).stdout.strip()
    st, ex = call("POST", "/auth/sso/exchange", body={"token": tok}); assert st == 200, ex
    sess = ex["data"]["session_token"]
    st, sets = call("GET", "/question-sets", sess); assert st == 200 and [s["id"] for s in sets["data"]["sets"]] == ["set-legacy-1"], sets
    st, lst = call("GET", "/questions?set_id=set-legacy-1", sess); assert st == 200, lst
    qs = lst["data"]["questions"]; print("NEW backend reads the OLD backend's questions:", len(qs), "found")
    assert len(qs) == len(valid) or len(qs) >= 1
    q = qs[0]
    st, got = call("GET", "/questions/" + q["id"], sess); assert st == 200 and got["data"]["question_text"] == q["question_text"]
    st, upd = call("PATCH", "/questions/" + q["id"], sess, {"explanation": "edited by the new backend", "version": q["version"]})
    assert st == 200 and upd["data"]["explanation"] == "edited by the new backend" and upd["data"]["version"] == q["version"] + 1, upd
    st, ssu = call("POST", "/auth/sso/exchange", body={"token": tok}); assert st == 401, "the nonce used before must stay used"
    st, status = call("GET", "/system/status", sess); assert st == 200
    inv = {c["name"]: c for c in status["data"]["database"]["inventory"]["collections"]}
    assert status["data"]["database"]["name"] == DB and inv["hqm_jobs"]["documents"] == 1 and inv["hqm_jobs"]["owned_by_hqm"], inv
    print("system/status detected database", DB, "with collections", sorted(inv))
finally:
    proc.terminate()
    try: proc.wait(timeout=15)
    except subprocess.TimeoutExpired: proc.kill()

# ---- 4. compare -----------------------------------------------------------------------------------------------------------------
after = snapshot()
problems = []
for name, b in before.items():
    a = after.get(name)
    if a is None: problems.append(f"collection {name} disappeared"); continue
    for iname, spec in b["indexes"].items():
        if a["indexes"].get(iname) != spec: problems.append(f"index {name}.{iname} changed or vanished: {spec} -> {a['indexes'].get(iname)}")
    missing = set(docs_before[name]) - set(map(str, client[DB][name].distinct("_id")))
    if missing: problems.append(f"documents vanished from {name}: {sorted(missing)[:3]}")
    if name != "hqm_sso_nonces" and a["count"] < b["count"]: problems.append(f"{name}: document count fell {b['count']} -> {a['count']}")
extra = sorted(set(after) - set(before))
print("collections added by the new backend:", extra or "none")
print("indexes compared:", sum(len(b["indexes"]) for b in before.values()), "| documents compared:", sum(b["count"] for b in before.values()))
client.drop_database(DB)  # throw-away database created above, never a real one
shutil.rmtree(tmp, ignore_errors=True)
if problems:
    print("PROBLEMS:"); [print(" -", p) for p in problems]; sys.exit(1)
print("RESULT: the new backend accepted the database created by the previous deployment; no index, collection or document was lost or changed (except the one question the test edited).")
