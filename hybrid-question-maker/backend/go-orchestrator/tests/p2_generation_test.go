package tests

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"sync"
	"testing"
	"time"

	"hybridquestionmaker/orchestrator/internal/contracts"
	"hybridquestionmaker/orchestrator/internal/curriculum"
	"hybridquestionmaker/orchestrator/internal/difficulty"
	"hybridquestionmaker/orchestrator/internal/genbank"
	"hybridquestionmaker/orchestrator/internal/generation"
	"hybridquestionmaker/orchestrator/internal/genprompt"
	"hybridquestionmaker/orchestrator/internal/scheduler"
	"hybridquestionmaker/orchestrator/internal/verification"
)

// fakeRunner stands in for the scheduler + engines so the WORKFLOW (Go) can be tested precisely. (The real engines are
// exercised end to end in p2_e2e_test.go.)
type p2Call struct {
	Engine, Op string
	Params     map[string]any
}

type fakeRunner struct {
	mu    sync.Mutex
	calls []p2Call
	gen   func(n int, p map[string]any) (map[string]any, *contracts.Error)
	ver   func(engine string, p map[string]any) (map[string]any, *contracts.Error)
	genN  int
}

func (f *fakeRunner) Run(ctx context.Context, owner string, spec scheduler.Spec) scheduler.Task {
	f.mu.Lock()
	f.calls = append(f.calls, p2Call{spec.Engine, spec.Operation, spec.Params})
	var n int
	if spec.Operation == "question.generate" {
		f.genN++
		n = f.genN
	}
	f.mu.Unlock()
	var data map[string]any
	var e *contracts.Error
	switch spec.Operation {
	case "question.generate":
		data, e = f.gen(n, spec.Params)
	case "answer.verify":
		data, e = f.ver(spec.Engine, spec.Params)
	default:
		e = contracts.NewError(contracts.ErrPhaseBoundary, "no", false)
	}
	if e != nil {
		return scheduler.Task{Status: scheduler.Failed, Error: e}
	}
	// A real engine echoes the selection the question was written for and stamps it (response contract, Phase 2.1). The stand-in does the
	// same for anything that looks like a question; `echo=false` data (a engine that forgets / mixes up the selection) is left alone.
	if spec.Operation == "question.generate" && data != nil && data["question"] != nil {
		if _, has := data["context"]; !has {
			data["context"] = spec.Params["context"]
		}
		if _, has := data["generated_at"]; !has {
			data["generated_at"] = "2026-12-13T10:00:00Z"
		}
	}
	return scheduler.Task{Status: scheduler.Succeeded, Result: data}
}

func (f *fakeRunner) callsOf(op string) []p2Call {
	f.mu.Lock()
	defer f.mu.Unlock()
	var out []p2Call
	for _, c := range f.calls {
		if c.Op == op {
			out = append(out, c)
		}
	}
	return out
}

func genData(text string, correct string) map[string]any {
	return map[string]any{"question": map[string]any{"question_text": text, "options": map[string]any{"A": "11", "B": "12", "C": "13", "D": "14"},
		"correct_option": correct, "explanation": "Because.", "check": nil}, "model": "gemini-test", "provider": "gemini", "key_slot": 1, "attempts": 1}
}

func uniqueGen(n int, _ map[string]any) (map[string]any, *contracts.Error) {
	return genData(fmt.Sprintf("What is %d + %d?", n+10, n+20), "B"), nil
}

func verdictData(verdict string, matching ...string) map[string]any {
	m := []any{}
	for _, x := range matching {
		m = append(m, x)
	}
	return map[string]any{"verdict": verdict, "method": "arithmetic_value", "matching_options": m, "evidence": []any{"x"}}
}

func confirmAll(_ string, _ map[string]any) (map[string]any, *contracts.Error) {
	return verdictData("confirmed", "B"), nil
}

type genEnv struct {
	svc  *curriculum.Service
	gs   *generation.Service
	run  *fakeRunner
	b    p2Backend
	tr   p2Tree
	base generation.Request
}

func newGenEnv(t *testing.T, b p2Backend, svc *curriculum.Service) *genEnv {
	t.Helper()
	tr := buildTree(t, svc)
	run := &fakeRunner{gen: uniqueGen, ver: confirmAll}
	gs := generation.New(svc, b.g, run, testRegistry(t), discard())
	gs.Verify = true
	gs.GenerateTimeout, gs.VerifyTimeout = 5*time.Second, 5*time.Second
	return &genEnv{svc, gs, run, b, tr, generation.Request{ClassID: tr.Class5.ID, SubjectID: tr.Math5.ID, ChapterID: tr.Fractions.ID, TopicID: tr.Proper.ID, Difficulty: 7, Count: 3}}
}

var reqSeq int

func (g *genEnv) start(t *testing.T, mod func(*generation.Request)) (genbank.Job, error) {
	t.Helper()
	r := g.base
	reqSeq++
	r.RequestID = fmt.Sprintf("req-%08d", reqSeq)
	if mod != nil {
		mod(&r)
	}
	j, _, err := g.gs.Start(testCtx(t), teacher, r)
	return j, err
}

func (g *genEnv) finish(t *testing.T, id string) genbank.Job {
	t.Helper()
	g.gs.Wait()
	j, err := g.b.g.GetJob(testCtx(t), teacher, id)
	if err != nil {
		t.Fatal(err)
	}
	return j
}

func TestGenerationHappyPathUsesBothEnginesWithIdenticalParams(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		g := newGenEnv(t, b, svc)
		job, err := g.start(t, nil)
		if err != nil {
			t.Fatal(err)
		}
		job = g.finish(t, job.ID)
		if job.Status != genbank.JobCompleted || job.Generated != 3 || job.Counts.Verified != 3 || job.SetID == "" || job.FinishedAt == nil {
			t.Fatalf("%+v", job)
		}
		set, _ := b.g.GetSet(testCtx(t), teacher, job.SetID)
		if set.Status != genbank.SetComplete || set.Counts.Total != 3 || set.Counts.Verified != 3 || set.RequestedCount != 3 || set.Difficulty != 7 || !containsStr(set.Title, "Class 5 · Mathematics · Fractions · Proper fractions · Level 7 Hard") || !containsStr(set.Title, "IST") {
			t.Fatalf("%+v", set)
		}
		qs, _, _ := b.g.SearchQuestions(testCtx(t), teacher, genbank.QFilter{SetID: set.ID, InSetOrder: true})
		for i, q := range qs {
			if q.Number != i+1 || q.QuestionType != "MCQ" || q.ProposedAnswer != "B" || q.FinalVerifiedAnswer != "B" || q.VerificationStatus != genbank.Verified ||
				q.ClassID != g.tr.Class5.ID || q.SubjectID != g.tr.Math5.ID || q.ChapterID != g.tr.Fractions.ID || q.TopicID != g.tr.Proper.ID || q.Difficulty != 7 ||
				q.GenerationModel != "gemini-test" || q.Verification.Rust == nil || q.Verification.Cpp == nil || len(q.AnswerHistory) != 1 || q.AnswerHistory[0].By != "system" {
				t.Fatalf("%+v", q)
			}
		}
		// Rust and C++ received the very same question, options and proposed answer
		vc := g.run.callsOf("answer.verify")
		if len(vc) != 6 {
			t.Fatalf("%d verification calls, want 6", len(vc))
		}
		byQ := map[string][]p2Call{}
		for _, c := range vc {
			byQ[fmt.Sprint(c.Params["question_text"])] = append(byQ[fmt.Sprint(c.Params["question_text"])], c)
		}
		for q, cs := range byQ {
			if len(cs) != 2 || cs[0].Engine == cs[1].Engine || fmt.Sprint(cs[0].Params) != fmt.Sprint(cs[1].Params) {
				t.Fatalf("%q: both engines must receive identical params: %+v", q, cs)
			}
			engines := cs[0].Engine + "," + cs[1].Engine
			if !strings.Contains(engines, generation.RustEngine) || !strings.Contains(engines, generation.CppEngine) {
				t.Fatalf("engines %s", engines)
			}
		}
		// the AI instruction was built by Go from the selections only
		gc := g.run.callsOf("question.generate")
		ins := gc[0].Params["instruction"].(map[string]any)
		user := ins["user"].(string)
		for _, want := range []string{"Class 5", "Mathematics", "Fractions", "Proper fractions", "level 7 of 10", "Hard"} {
			if !strings.Contains(user, want) {
				t.Errorf("the instruction misses %q:\n%s", want, user)
			}
		}
		if !strings.Contains(ins["system"].(string), "exactly FOUR options") || gc[0].Engine != generation.GeminiEngine {
			t.Error("fixed MCQ rules must be part of the instruction")
		}
		if len(gc) != 3 {
			t.Fatalf("one Gemini request per question, got %d", len(gc))
		}
	})
}

func TestFinalStatusFollowsBothEnginesAndNeverTrustsGemini(t *testing.T) {
	cases := []struct {
		name      string
		rust, cpp func() (map[string]any, *contracts.Error)
		want      string
		wantFinal string
	}{
		{"both confirm", func() (map[string]any, *contracts.Error) { return verdictData("confirmed", "B"), nil }, func() (map[string]any, *contracts.Error) { return verdictData("confirmed", "B"), nil }, genbank.Verified, "B"},
		{"engines disagree", func() (map[string]any, *contracts.Error) { return verdictData("confirmed", "B"), nil }, func() (map[string]any, *contracts.Error) { return verdictData("contradicted", "C"), nil }, genbank.NeedsReview, ""},
		{"one contradicts", func() (map[string]any, *contracts.Error) { return verdictData("contradicted", "A"), nil }, func() (map[string]any, *contracts.Error) { return verdictData("not_checkable"), nil }, genbank.NeedsReview, ""},
		{"one confirms the other cannot check", func() (map[string]any, *contracts.Error) { return verdictData("confirmed", "B"), nil }, func() (map[string]any, *contracts.Error) { return verdictData("not_checkable"), nil }, genbank.NeedsReview, ""},
		{"both cannot check", func() (map[string]any, *contracts.Error) { return verdictData("not_checkable"), nil }, func() (map[string]any, *contracts.Error) { return verdictData("not_checkable"), nil }, genbank.Unverified, ""},
		{"rust unavailable, cpp confirms", func() (map[string]any, *contracts.Error) {
			return nil, contracts.NewError("engine_unavailable", "down", true)
		}, func() (map[string]any, *contracts.Error) { return verdictData("confirmed", "B"), nil }, genbank.NeedsReview, ""},
		{"cpp times out, rust confirms", func() (map[string]any, *contracts.Error) { return verdictData("confirmed", "B"), nil }, func() (map[string]any, *contracts.Error) {
			return nil, contracts.NewError("engine_timeout", "slow", true)
		}, genbank.NeedsReview, ""},
		{"both unavailable", func() (map[string]any, *contracts.Error) {
			return nil, contracts.NewError("engine_unavailable", "down", true)
		}, func() (map[string]any, *contracts.Error) {
			return nil, contracts.NewError("engine_crashed", "boom", true)
		}, genbank.VerificationError, ""},
		{"one unavailable, other cannot check", func() (map[string]any, *contracts.Error) {
			return nil, contracts.NewError("engine_unavailable", "down", true)
		}, func() (map[string]any, *contracts.Error) { return verdictData("not_checkable"), nil }, genbank.VerificationError, ""},
		{"an engine sends garbage", func() (map[string]any, *contracts.Error) { return map[string]any{"verdict": "verified!!"}, nil }, func() (map[string]any, *contracts.Error) { return verdictData("confirmed", "B"), nil }, genbank.NeedsReview, ""},
		{"engine confirms the wrong option", func() (map[string]any, *contracts.Error) { return verdictData("confirmed", "C"), nil }, func() (map[string]any, *contracts.Error) { return verdictData("confirmed", "B"), nil }, genbank.NeedsReview, ""},
	}
	for _, c := range cases {
		c := c
		t.Run(c.name, func(t *testing.T) {
			forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
				g := newGenEnv(t, b, svc)
				g.run.ver = func(engine string, _ map[string]any) (map[string]any, *contracts.Error) {
					if engine == generation.RustEngine {
						return c.rust()
					}
					return c.cpp()
				}
				job, err := g.start(t, func(r *generation.Request) { r.Count = 1 })
				if err != nil {
					t.Fatal(err)
				}
				job = g.finish(t, job.ID)
				qs, _, _ := b.g.SearchQuestions(testCtx(t), teacher, genbank.QFilter{SetID: job.SetID})
				if len(qs) != 1 {
					t.Fatalf("%+v", job)
				}
				q := qs[0]
				if q.VerificationStatus != c.want || q.FinalVerifiedAnswer != c.wantFinal || q.ProposedAnswer != "B" || q.Verification.Reason == "" || q.Verification.Rust == nil || q.Verification.Cpp == nil {
					t.Fatalf("status %s final %q (want %s %q): %+v", q.VerificationStatus, q.FinalVerifiedAnswer, c.want, c.wantFinal, q.Verification)
				}
				if c.want != genbank.Verified && (len(q.AnswerHistory) != 0 || q.Key() != "B") {
					t.Fatal("an unverified answer keeps the proposed key and records no 'verification' change")
				}
			})
		})
	}
}

func TestDecideRulesTable(t *testing.T) {
	mk := func(v string, avail bool) genbank.EngineVerdict {
		if !avail {
			return verification.Failed("x", "engine_unavailable", "down")
		}
		return genbank.EngineVerdict{Engine: "x", Available: true, Verdict: v}
	}
	C, X, N := verification.Confirmed, verification.Contradicted, verification.NotCheckable
	for _, c := range []struct {
		r, c genbank.EngineVerdict
		want string
	}{
		{mk(C, true), mk(C, true), genbank.Verified},
		{mk(X, true), mk(X, true), genbank.NeedsReview},
		{mk(C, true), mk(X, true), genbank.NeedsReview},
		{mk(N, true), mk(X, true), genbank.NeedsReview},
		{mk(C, true), mk(N, true), genbank.NeedsReview},
		{mk(N, true), mk(C, true), genbank.NeedsReview},
		{mk(N, true), mk(N, true), genbank.Unverified},
		{mk("", false), mk(C, true), genbank.NeedsReview},
		{mk(X, true), mk("", false), genbank.NeedsReview},
		{mk("", false), mk(N, true), genbank.VerificationError},
		{mk("", false), mk("", false), genbank.VerificationError},
	} {
		d := verification.Decide(c.r, c.c, "B")
		if d.Status != c.want || (d.Status == genbank.Verified) != (d.Final == "B") || d.Reason == "" {
			t.Errorf("%s/%s -> %+v, want %s", c.r.Verdict, c.c.Verdict, d, c.want)
		}
	}
	// FromData is defensive
	if v := verification.FromData("e", map[string]any{"verdict": "confirmed", "matching_options": []any{"A", "B"}}, "B"); v.Verdict != verification.Contradicted {
		t.Fatal("'confirmed' must mean exactly the proposed option")
	}
	if v := verification.FromData("e", map[string]any{"verdict": "great"}, "B"); v.Available || v.Verdict != verification.ErrorVerdict {
		t.Fatal("unknown verdicts are errors")
	}
}

func TestPartialFailureIsReportedHonestly(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		g := newGenEnv(t, b, svc)
		g.run.gen = func(n int, p map[string]any) (map[string]any, *contracts.Error) {
			if n > 2 {
				e := contracts.NewError("quota_exhausted", "all keys at quota", false)
				e.Details = map[string]any{"retry_after_s": 42}
				return nil, e
			}
			return uniqueGen(n, p)
		}
		job, _ := g.start(t, func(r *generation.Request) { r.Count = 5 })
		job = g.finish(t, job.ID)
		if job.Status != genbank.JobPartial || job.Generated != 2 || job.Requested != 5 || !containsStr(job.Message, "2 of 5") || !containsStr(job.Message, "quota") || len(job.Errors) == 0 || job.Errors[0].Code != "quota_exhausted" {
			t.Fatalf("%+v", job)
		}
		set, _ := b.g.GetSet(testCtx(t), teacher, job.SetID)
		if set.Status != genbank.SetPartial || set.Counts.Total != 2 || set.RequestedCount != 5 {
			t.Fatalf("%+v", set)
		}
		if n := len(g.run.callsOf("question.generate")); n != 3 {
			t.Fatalf("it must stop at once when no key is usable, made %d requests", n)
		}
		// nothing generated at all: no empty set is left behind
		g.run.gen = func(int, map[string]any) (map[string]any, *contracts.Error) {
			return nil, contracts.NewError("ai_not_configured", "no key", false)
		}
		j2, _ := g.start(t, nil)
		j2 = g.finish(t, j2.ID)
		if j2.Status != genbank.JobFailed || j2.SetID != "" || j2.Generated != 0 || !containsStr(j2.Message, "No question") {
			t.Fatalf("%+v", j2)
		}
	})
}

func TestDuplicatesAreNeverSavedToReachTheCount(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		g := newGenEnv(t, b, svc)
		g.run.gen = func(n int, p map[string]any) (map[string]any, *contracts.Error) {
			if n <= 3 { // the AI repeats its first question three times in a row, then writes new ones
				return genData("What is 11 + 21?", "B"), nil
			}
			return genData(fmt.Sprintf("What is %d plus %d?", n+100, n+200), "B"), nil
		}
		job, _ := g.start(t, func(r *generation.Request) { r.Count = 3 })
		job = g.finish(t, job.ID)
		if job.Generated != 3 || job.Duplicates != 2 || job.Status != genbank.JobCompleted {
			t.Fatalf("%+v", job)
		}
		// a model that only ever repeats itself cannot fill the set: the shortfall is reported, no duplicate is stored
		g.run.gen = func(int, map[string]any) (map[string]any, *contracts.Error) {
			return genData("What is 11 + 21?", "B"), nil
		}
		j3, _ := g.start(t, func(r *generation.Request) { r.Count = 3 })
		j3 = g.finish(t, j3.ID)
		if j3.Generated != 0 || j3.Duplicates == 0 || j3.Status != genbank.JobFailed {
			t.Fatalf("%+v", j3)
		}
		_, total, _ := b.g.SearchQuestions(testCtx(t), teacher, genbank.QFilter{Text: "What is 11 + 21?"})
		if total != 1 {
			t.Fatalf("the question text exists %d times", total)
		}
		// the already-written questions are given to the model so it can avoid them
		last := g.run.callsOf("question.generate")[3].Params
		if av, _ := last["avoid_texts"].([]any); len(av) == 0 {
			t.Fatal("avoid_texts must carry the questions already in the set")
		}
	})
}

func TestMalformedAIOutputIsRejectedBeforeStorage(t *testing.T) {
	bad := []map[string]any{
		{"question": map[string]any{"question_text": "What is 2 + 3?", "options": map[string]any{"A": "5", "B": "5", "C": "6", "D": "7"}, "correct_option": "A", "explanation": "e", "check": nil}, "model": "m", "provider": "gemini", "attempts": 1},
		{"question": map[string]any{"question_text": "What is 2 + 3?", "options": map[string]any{"A": "5", "B": "4", "C": "6"}, "correct_option": "A", "explanation": "e", "check": nil}, "model": "m", "provider": "gemini", "attempts": 1},
		{"question": map[string]any{"question_text": "What is 2 + 3?", "options": map[string]any{"A": "5", "B": "4", "C": "6", "D": "7"}, "correct_option": "E", "explanation": "e", "check": nil}, "model": "m", "provider": "gemini", "attempts": 1},
		{"question": map[string]any{"question_text": "What is 2 + 3?", "options": map[string]any{"A": "5", "B": "4", "C": "6", "D": "7"}, "correct_option": "A", "explanation": "e", "check": nil, "extra": 1}, "model": "m", "provider": "gemini", "attempts": 1},
		{"nothing": true},
	}
	for i, data := range bad {
		data := data
		t.Run(fmt.Sprint("case", i), func(t *testing.T) {
			forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
				g := newGenEnv(t, b, svc)
				g.run.gen = func(int, map[string]any) (map[string]any, *contracts.Error) { return data, nil }
				job, _ := g.start(t, func(r *generation.Request) { r.Count = 1 })
				job = g.finish(t, job.ID)
				if job.Generated != 0 || job.Status != genbank.JobFailed || len(job.Errors) == 0 || job.Errors[0].Code != "invalid_ai_output" {
					t.Fatalf("%+v", job)
				}
				if _, total, _ := b.g.SearchQuestions(testCtx(t), teacher, genbank.QFilter{}); total != 0 {
					t.Fatal("nothing invalid may reach the database")
				}
				if len(g.run.callsOf("answer.verify")) != 0 {
					t.Fatal("an invalid question is never sent to verification")
				}
			})
		})
	}
}

func TestSelectionsAreValidatedBeforeAnythingStarts(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		g := newGenEnv(t, b, svc)
		check := func(name string, mod func(*generation.Request), field string) {
			t.Helper()
			_, err := g.start(t, mod)
			var ve *generation.ValidationError
			if !errors.As(err, &ve) {
				t.Errorf("%s: want a validation error, got %v", name, err)
				return
			}
			for _, f := range ve.Fields {
				if f.Field == field {
					return
				}
			}
			t.Errorf("%s: field %s not reported: %+v", name, field, ve.Fields)
		}
		check("no class", func(r *generation.Request) { r.ClassID = "" }, "class_id")
		check("no subject", func(r *generation.Request) { r.SubjectID = "" }, "subject_id")
		check("no chapter", func(r *generation.Request) { r.ChapterID = "" }, "chapter_id")
		check("difficulty 0", func(r *generation.Request) { r.Difficulty = 0 }, "difficulty")
		check("difficulty 11", func(r *generation.Request) { r.Difficulty = 11 }, "difficulty")
		check("count 0", func(r *generation.Request) { r.Count = 0 }, "count")
		check("count too large", func(r *generation.Request) { r.Count = generation.MaxQuestions + 1 }, "count")
		check("geography chapter in mathematics", func(r *generation.Request) { r.ChapterID, r.TopicID = g.tr.Rivers.ID, "" }, "chapter_id")
		check("topic of another chapter", func(r *generation.Request) { r.ChapterID = g.tr.Rivers.ID; r.SubjectID = g.tr.Geo5.ID }, "chapter_id")
		check("bad request id", func(r *generation.Request) { r.RequestID = "x" }, "request_id")
		check("unknown ids", func(r *generation.Request) { r.ChapterID = "cat-nope" }, "class_id")
		// several problems are reported together
		_, err := g.start(t, func(r *generation.Request) { r.ClassID, r.Difficulty, r.Count = "", 99, 0 })
		var ve *generation.ValidationError
		if !errors.As(err, &ve) || len(ve.Fields) < 3 {
			t.Fatalf("%v", err)
		}
		if _, err := svc.Archive(testCtx(t), teacher, g.tr.Fractions.ID); err != nil {
			t.Fatal(err)
		}
		check("archived chapter", nil, "class_id")
		if len(g.run.calls) != 0 {
			t.Fatal("no engine may be contacted for an invalid request")
		}
		jobs, _ := b.g.ListJobs(testCtx(t), teacher, 10)
		if len(jobs) != 0 {
			t.Fatal("no job is created for an invalid request")
		}
	})
}

func TestDuplicateRequestsAndConcurrentGenerations(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		g := newGenEnv(t, b, svc)
		release := make(chan struct{})
		g.run.gen = func(n int, p map[string]any) (map[string]any, *contracts.Error) {
			<-release
			return uniqueGen(n, p)
		}
		r := g.base
		r.RequestID = "req-sameone1"
		r.Count = 1
		first, existing, err := g.gs.Start(testCtx(t), teacher, r)
		if err != nil || existing {
			t.Fatal(err, existing)
		}
		again, existing, err := g.gs.Start(testCtx(t), teacher, r) // a double click / network retry
		if err != nil || !existing || again.ID != first.ID {
			t.Fatalf("a repeated request id must return the same job: %+v %v %v", again, existing, err)
		}
		r2 := r
		r2.RequestID = "req-another1"
		_, _, err = g.gs.Start(testCtx(t), teacher, r2)
		var busy *generation.BusyError
		if !errors.As(err, &busy) || busy.JobID != first.ID {
			t.Fatalf("a second generation while one runs must be refused: %v", err)
		}
		// another teacher is not blocked
		r3 := r2
		r3.RequestID = "req-third123"
		close(release)
		g.gs.Wait()
		done := g.finish(t, first.ID)
		if done.Status != genbank.JobCompleted {
			t.Fatalf("%+v", done)
		}
		if _, existing, err := g.gs.Start(testCtx(t), teacher, r); err != nil || !existing {
			t.Fatal("the finished job is still returned for its request id")
		}
		if n := len(g.run.callsOf("question.generate")); n != 1 {
			t.Fatalf("the duplicate requests caused %d generations", n)
		}
		sets, total, _ := b.g.ListSets(testCtx(t), teacher, genbank.SFilter{})
		if total != 1 || len(sets) != 1 {
			t.Fatalf("exactly one set, got %d", total)
		}
	})
}

func TestCancellingKeepsWhatWasCreated(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		g := newGenEnv(t, b, svc)
		var gs *generation.Service
		started := make(chan struct{}, 10)
		gate := make(chan struct{})
		g.run.gen = func(n int, p map[string]any) (map[string]any, *contracts.Error) {
			started <- struct{}{}
			if n >= 2 {
				<-gate
			}
			return uniqueGen(n, p)
		}
		gs = g.gs
		job, _ := g.start(t, func(r *generation.Request) { r.Count = 5 })
		<-started
		<-started // the second question is in progress
		if _, err := gs.Cancel(testCtx(t), teacher, job.ID); err != nil {
			t.Fatal(err)
		}
		close(gate)
		job = g.finish(t, job.ID)
		if job.Status != genbank.JobCancelled || job.Generated < 1 || job.Generated >= 5 || job.SetID == "" {
			t.Fatalf("%+v", job)
		}
		if _, err := gs.Cancel(testCtx(t), "someone-else", job.ID); !errors.Is(err, genbank.ErrNotFound) {
			t.Fatal("another teacher cannot cancel it")
		}
	})
}

func TestRepeatedTemporaryFailuresStopTheJobInsteadOfLoopingForever(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		g := newGenEnv(t, b, svc)
		g.run.gen = func(int, map[string]any) (map[string]any, *contracts.Error) {
			return nil, contracts.NewError("ai_unavailable", "Gemini could not be reached", true)
		}
		job, _ := g.start(t, func(r *generation.Request) { r.Count = 10 })
		job = g.finish(t, job.ID)
		if job.Status != genbank.JobFailed || len(g.run.callsOf("question.generate")) != 3 || !containsStr(job.Message, "not answering reliably") {
			t.Fatalf("%d calls, %+v", len(g.run.callsOf("question.generate")), job)
		}
	})
}

func TestAllTenDifficultyLevelsAreDefinedAndUsedByTheInstruction(t *testing.T) {
	names := []string{"Very Easy", "Easy", "Basic", "Moderate", "Intermediate", "Upper Intermediate", "Hard", "Very Hard", "Expert", "Extreme"}
	all := difficulty.All()
	if len(all) != 10 {
		t.Fatal("exactly ten levels")
	}
	seen := map[string]bool{}
	for i, lv := range all {
		if lv.Number != i+1 || lv.Name != names[i] || lv.Summary == "" || len(lv.Requirement) == 0 {
			t.Fatalf("level %d: %+v", i+1, lv)
		}
		ins, err := genprompt.Build(genprompt.Selection{ClassName: "Class 5", Subject: "Mathematics", Chapter: "Fractions", Difficulty: lv.Number}, nil)
		if err != nil {
			t.Fatal(err)
		}
		if !strings.Contains(ins.User, fmt.Sprintf("level %d of 10 (%s)", lv.Number, lv.Name)) || !strings.Contains(ins.User, "relative to Class 5") {
			t.Fatalf("level %d instruction: %s", lv.Number, ins.User)
		}
		if seen[ins.User] {
			t.Fatal("every level has its own instruction")
		}
		seen[ins.User] = true
	}
	if _, err := difficulty.Get(0); err == nil {
		t.Fatal("level 0 is invalid")
	}
	if _, err := difficulty.Get(11); err == nil {
		t.Fatal("level 11 is invalid")
	}
	// level 10 of Class 5 is Class 5 material: the instruction says so and forbids higher-class material
	for _, cls := range []string{"Class 5", "Class 12"} {
		ins, _ := genprompt.Build(genprompt.Selection{ClassName: cls, Subject: "Mathematics", Chapter: "C", Difficulty: 10}, nil)
		for _, want := range []string{"exceptionally demanding FOR " + cls, "inside the " + cls + " Mathematics syllabus", "exactly one correct option", "do not use a harder class's concepts"} {
			if !strings.Contains(ins.User, want) {
				t.Errorf("%s level 10 instruction misses %q", cls, want)
			}
		}
	}
	ins, _ := genprompt.Build(genprompt.Selection{ClassName: "Class 5", Subject: "Mathematics", Chapter: "C", Difficulty: 10}, nil)
	for _, rule := range []string{"higher classes, from university level", "unnecessarily complicated language or very large numbers", "exactly ONE question with exactly FOUR options"} {
		if !strings.Contains(ins.System, rule) {
			t.Errorf("fixed rule missing: %s", rule)
		}
	}
	if _, err := genprompt.Build(genprompt.Selection{ClassName: "Class 5", Subject: "M", Chapter: "C", Difficulty: 12}, nil); err == nil {
		t.Fatal("invalid level")
	}
}
