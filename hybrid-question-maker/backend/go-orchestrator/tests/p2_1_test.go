package tests

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"testing"
	"time"

	"hybridquestionmaker/orchestrator/internal/config"
	"hybridquestionmaker/orchestrator/internal/contracts"
	"hybridquestionmaker/orchestrator/internal/curriculum"
	"hybridquestionmaker/orchestrator/internal/engine_manager"
	"hybridquestionmaker/orchestrator/internal/genbank"
	"hybridquestionmaker/orchestrator/internal/generation"
	"hybridquestionmaker/orchestrator/internal/qsets"
)

// ============================================================================================ AI configuration

func TestAIConfigKeepsAGeminiOnlyDeploymentWorking(t *testing.T) {
	c, err := config.Load(envOf(validProd())) // the settings a Phase 2 deployment already has: one Gemini key, nothing else
	if err != nil {
		t.Fatal(err)
	}
	if c.AI.DefaultProvider != "gemini" || !c.AI.FallbackEnabled || c.AI.Providers["gemini"].KeyCount != 1 || c.AI.Providers["openai"].KeyCount != 0 {
		t.Fatalf("%+v", c.AI)
	}
	if got := strings.Join(c.AI.Configured(), ","); got != "gemini" {
		t.Fatalf("only Gemini has a key, so only Gemini can be used: %s", got)
	}
	for _, w := range c.Warnings {
		if strings.Contains(w, "AI provider") {
			t.Errorf("a working Gemini-only deployment must not get an AI warning: %s", w)
		}
	}
}

func TestAIConfigCountsDistinctKeysOfEveryProviderForAnySlotNumber(t *testing.T) {
	m := validProd()
	delete(m, "GEMINI_API_KEY_1")
	m["GEMINI_API_KEY_25"], m["GEMINI_API_KEY_3"] = "gem-aaaaaaaaaaaa", "gem-bbbbbbbbbbbb"
	m["OPENAI_API_KEY"] = "oai-cccccccccccc"
	m["GROQ_API_KEY_1"], m["GROQ_API_KEY_2"] = "grq-dddddddddddd", "grq-dddddddddddd" // the same key twice is one key
	m["AI_DEFAULT_PROVIDER"], m["AI_FALLBACK_PROVIDERS"] = "OpenAI", "groq, gemini ,groq"
	var environ []string
	for k, v := range m {
		environ = append(environ, k+"="+v)
	}
	c, err := config.LoadFrom(envOf(m), func() []string { return environ })
	if err != nil {
		t.Fatal(err)
	}
	p := c.AI.Providers
	if p["gemini"].KeyCount != 2 || p["openai"].KeyCount != 1 || p["groq"].KeyCount != 1 {
		t.Fatalf("gemini=%d openai=%d groq=%d", p["gemini"].KeyCount, p["openai"].KeyCount, p["groq"].KeyCount)
	}
	if got := strings.Join(c.AI.Order(), ","); got != "openai,groq,gemini" {
		t.Fatalf("the configured order is the order of use: %s", got)
	}
	if c.Gemini.KeyCount != 2 {
		t.Fatal("the Gemini block older dashboards read must agree")
	}
	dump := fmt.Sprintf("%+v", c)
	for _, key := range []string{"gem-aaaa", "gem-bbbb", "oai-cccc", "grq-dddd"} {
		if strings.Contains(dump, key) {
			t.Fatalf("a key value (%s...) must never be kept in the configuration", key)
		}
	}
	// without a way to list the environment only numbered slots 1..N can be probed
	m2 := validProd()
	m2["GROQ_API_KEY_2"], m2["GROQ_API_KEY_3"] = "grq-eeeeeeeeeeee", "grq-ffffffffffff"
	c2, _ := config.Load(envOf(m2))
	if c2.AI.Providers["groq"].KeyCount != 2 {
		t.Fatalf("%d", c2.AI.Providers["groq"].KeyCount)
	}
}

func TestAIConfigFallbackSwitchAndWarnings(t *testing.T) {
	m := validProd()
	m["AI_PROVIDER_FALLBACK_ENABLED"] = "false"
	m["OPENAI_API_KEY_1"] = "oai-cccccccccccc"
	m["AI_DEFAULT_PROVIDER"] = "groq" // has no key and fallback is off: nothing can be generated
	c, err := config.Load(envOf(m))
	if err != nil {
		t.Fatal(err)
	}
	if got := strings.Join(c.AI.Order(), ","); got != "groq" || len(c.AI.Configured()) != 0 {
		t.Fatalf("with fallback off only the default is ever used: %s %v", got, c.AI.Configured())
	}
	if !strings.Contains(strings.Join(c.Warnings, "|"), "fallback is disabled") {
		t.Fatalf("the operator must be told before a teacher finds out: %v", c.Warnings)
	}
	none := validProd()
	delete(none, "GEMINI_API_KEY_1")
	c, _ = config.Load(envOf(none))
	if !strings.Contains(strings.Join(c.Warnings, "|"), "no AI provider API key") {
		t.Fatalf("%v", c.Warnings)
	}
}

func TestAIConfigWarnsAboutAnEndpointOverrideThatProductionIgnores(t *testing.T) {
	m := validProd()
	m["AI_OPENAI_BASE_URL"] = "http://127.0.0.1:9"
	c, err := config.Load(envOf(m))
	if err != nil {
		t.Fatalf("an ignored override must not stop the service: %v", err)
	}
	if w := strings.Join(c.Warnings, "|"); !strings.Contains(w, "AI_OPENAI_BASE_URL is set but is ignored in production") || strings.Contains(w, "127.0.0.1") {
		t.Fatalf("%v", c.Warnings)
	}
	m["HYBRID_ENV"] = "development"
	m["HYBRID_STORE"], m["HYBRID_AUTH_DISABLED"] = "memory", "1"
	delete(m, "HYBRID_MONGODB_URI")
	delete(m, "HYBRID_DATABASE_NAME")
	if c2, err := config.Load(envOf(m)); err != nil || strings.Contains(strings.Join(c2.Warnings, "|"), "BASE_URL") {
		t.Fatalf("outside production the override is honoured, so there is nothing to warn about: %v %v", err, c2.Warnings)
	}
}

func TestAIConfigRejectsBadValuesByNameWithoutEchoingThem(t *testing.T) {
	m := validProd()
	m["AI_DEFAULT_PROVIDER"] = "sk-SECRETLOOKING-1234567890"
	m["AI_FALLBACK_PROVIDERS"] = "groq,bogus"
	m["AI_OPENAI_DEFAULT_MODEL"] = "bad model!"
	m["AI_GEMINI_DEFAULT_MODEL"] = "../../v1beta/files"
	m["AI_PROVIDER_MAX_RETRIES"] = "99"
	m["AI_PROVIDER_TIMEOUT_SECONDS"] = "1"
	m["AI_GROQ_STRUCTURED"] = "maybe"
	m["AI_OPENAI_REASONING_EFFORT"] = "extreme"
	m["AI_PROVIDER_FALLBACK_ENABLED"] = "perhaps"
	m["AI_TEMPERATURE"] = "9"
	_, err := config.Load(envOf(m))
	if err == nil {
		t.Fatal("invalid AI settings must stop the start-up with a clear message")
	}
	msg := err.Error()
	for _, name := range []string{"AI_DEFAULT_PROVIDER", "AI_FALLBACK_PROVIDERS", "AI_OPENAI_DEFAULT_MODEL", "AI_GEMINI_DEFAULT_MODEL", "AI_PROVIDER_MAX_RETRIES",
		"AI_PROVIDER_TIMEOUT_SECONDS", "AI_GROQ_STRUCTURED", "AI_OPENAI_REASONING_EFFORT", "AI_PROVIDER_FALLBACK_ENABLED", "AI_TEMPERATURE"} {
		if !strings.Contains(msg, name) {
			t.Errorf("the message must name %s:\n%s", name, msg)
		}
	}
	for _, leaked := range []string{"SECRETLOOKING", "bad model", "../../", "maybe", "extreme"} {
		if strings.Contains(msg, leaked) {
			t.Errorf("the message must not repeat the value %q", leaked)
		}
	}
}

// ============================================================================================ engine environment

func TestWildcardPassthroughForwardsOnlyWhatTheManifestNames(t *testing.T) {
	for k, v := range map[string]string{
		"GEMINI_API_KEY_25": "gem-25", "GEMINI_API_KEY": "gem-0", "OPENAI_API_KEY_3": "oai-3", "GROQ_API_KEY_7": "grq-7",
		"GEMINI_OTHER_SETTING": "x", "HYBRID_SECRET_KEY": "must-not-leak", "AI_DEFAULT_PROVIDER": "openai", "OPENAI_API_KEY_EMPTY": "",
	} {
		t.Setenv(k, v)
	}
	reg := testRegistry(t)
	mf := fakeManifest(t, "fake-a", "normal", nil)
	// "AI*" is far too broad to be a legitimate pattern (the manifest schema demands a prefix of 8+ characters); even if one slipped in,
	// the process manager refuses to expand it.
	mf.EnvPassthrough = []string{"GEMINI_API_KEY*", "OPENAI_API_KEY*", "GROQ_API_KEY*", "AI*", "GEMINI_API_KEY"}
	mf.Command = []string{"python3", "-c", "import os,sys,json\nl=sys.stdin.readline()\nsys.stdout.write(json.dumps({'protocol_version':'2','request_id':json.loads(l)['request_id'],'engine':{'name':'fake-a','version':'0.0.1','language':'python'},'ok':True,'status':'succeeded','data':{'env':sorted(os.environ)},'error':None})+'\\n')\nsys.stdout.flush()\nfor l in sys.stdin: pass"}
	e := engine_manager.NewProcessEngine(mf, t.TempDir(), discard(), reg.ParseResponse)
	if err := e.Start(testCtx(t)); err != nil {
		t.Fatal(err)
	}
	defer e.Stop(context.Background())
	resp, cerr := e.Call(testCtx(t), contracts.Request{ProtocolVersion: "2", RequestID: "req-wildcard1", TaskID: "task-wildcard1", Operation: "system.ping"})
	if cerr != nil {
		t.Fatal(cerr)
	}
	got := map[string]bool{}
	for _, v := range resp.Data["env"].([]any) {
		got[v.(string)] = true
	}
	for _, want := range []string{"GEMINI_API_KEY_25", "GEMINI_API_KEY", "OPENAI_API_KEY_3", "GROQ_API_KEY_7"} {
		if !got[want] {
			t.Errorf("%s matches a pass-through pattern and must reach the engine", want)
		}
	}
	for _, bad := range []string{"GEMINI_OTHER_SETTING", "HYBRID_SECRET_KEY", "AI_DEFAULT_PROVIDER", "OPENAI_API_KEY_EMPTY"} {
		if got[bad] {
			t.Errorf("%s must NOT reach the engine", bad)
		}
	}
}

func TestTheAIEnginesManifestListsExactlyTheProviderSettings(t *testing.T) {
	reg := testRegistry(t)
	m := realManager(t)
	_ = reg
	mf, ok := m.Manifest("gemini-engine")
	if !ok {
		t.Fatal("the AI engine manifest was not found")
	}
	set := map[string]bool{}
	for _, n := range mf.EnvPassthrough {
		set[n] = true
		if strings.HasPrefix(n, "HYBRID_") && n != "HYBRID_ENV" || strings.Contains(n, "MONGODB") || strings.Contains(n, "SECRET") {
			t.Errorf("the AI engine must not receive %s", n)
		}
	}
	for _, need := range []string{"GEMINI_API_KEY*", "OPENAI_API_KEY*", "GROQ_API_KEY*", "AI_DEFAULT_PROVIDER", "AI_FALLBACK_PROVIDERS", "AI_PROVIDER_FALLBACK_ENABLED",
		"AI_OPENAI_DEFAULT_MODEL", "AI_GROQ_DEFAULT_MODEL", "AI_GEMINI_DEFAULT_MODEL", "HYBRID_ENV"} {
		if !set[need] {
			t.Errorf("the engine manifest is missing %s", need)
		}
	}
}

// ============================================================================================ restart recovery

func TestRestartRecoveryKeepsSavedQuestionsAndReleasesTheSet(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		ctx, tr := testCtx(t), buildTree(t, svc)
		now := utc(2026, 12, 1, 10, 0)
		mkSet := func(id string, requested int) genbank.Set {
			s := genbank.Set{ID: id, Owner: teacher, ClassID: tr.Class5.ID, SubjectID: tr.Math5.ID, ChapterID: tr.Fractions.ID, TopicID: tr.Proper.ID, Difficulty: 4,
				RequestedCount: requested, Status: genbank.SetGenerating, Version: 1, CreatedAt: now, UpdatedAt: now, Title: id, JobID: "job-" + id}
			if err := b.g.CreateSet(ctx, s); err != nil {
				t.Fatal(err)
			}
			return s
		}
		mkJob := func(id, setID string, requested int) {
			j := genbank.Job{ID: "job-" + id, Owner: teacher, RequestID: "req-recov-" + id, Status: genbank.JobRunning, Requested: requested, SetID: setID,
				Errors: []genbank.JobError{}, CreatedAt: now, UpdatedAt: now}
			if err := b.g.CreateJob(ctx, j); err != nil {
				t.Fatal(err)
			}
		}
		addQ := func(setID string, n int, status, text string) genbank.Question {
			q := mkQ(setID, n, tr.Fractions, tr.Proper, tr, 4, status, now, text)
			if err := b.g.InsertQuestion(ctx, q); err != nil {
				t.Fatal(err)
			}
			return q
		}
		// A: 2 of 5 saved when the server stopped | B: nothing saved yet | C: the last question had just been saved
		mkSet("setA", 5)
		mkJob("A", "setA", 5)
		addQ("setA", 1, genbank.Verified, "Recovery question A1?")
		addQ("setA", 2, genbank.NeedsReview, "Recovery question A2?")
		mkSet("setB", 3)
		mkJob("B", "setB", 3)
		mkSet("setC", 2)
		mkJob("C", "setC", 2)
		addQ("setC", 1, genbank.Verified, "Recovery question C1?")
		addQ("setC", 2, genbank.Unverified, "Recovery question C2?")

		qs := qsets.New(b.g, svc)
		if _, err := qs.StartTest(ctx, teacher, "setA"); !errors.Is(err, qsets.ErrBusySet) {
			t.Fatalf("precondition: a set left 'generating' cannot be used for a test: %v", err)
		}
		n, err := genbank.RecoverInterrupted(ctx, b.g, now.Add(time.Minute))
		if err != nil || n != 3 {
			t.Fatalf("%d %v", n, err)
		}
		a, _ := b.g.GetJob(ctx, teacher, "job-A")
		sa, _ := b.g.GetSet(ctx, teacher, "setA")
		if a.Status != genbank.JobPartial || a.Generated != 2 || a.FinishedAt == nil || !containsStr(a.Message, "2 of 5") || a.Counts.Verified != 1 || a.Counts.NeedsReview != 1 {
			t.Fatalf("a job that saved questions keeps them: %+v", a)
		}
		if sa.Status != genbank.SetPartial || sa.Counts.Total != 2 || sa.Version != 2 {
			t.Fatalf("the set is released with the real counts: %+v", sa)
		}
		bj, _ := b.g.GetJob(ctx, teacher, "job-B")
		if bj.Status != genbank.JobFailed || bj.SetID != "" || bj.Generated != 0 {
			t.Fatalf("%+v", bj)
		}
		if _, err := b.g.GetSet(ctx, teacher, "setB"); !errors.Is(err, genbank.ErrNotFound) {
			t.Fatal("an empty set must be removed, as a normal failed generation does")
		}
		cj, _ := b.g.GetJob(ctx, teacher, "job-C")
		sc, _ := b.g.GetSet(ctx, teacher, "setC")
		if cj.Status != genbank.JobCompleted || sc.Status != genbank.SetComplete || sc.Counts.Total != 2 {
			t.Fatalf("%+v %+v", cj, sc)
		}
		if _, err := b.g.ActiveJob(ctx, teacher); !errors.Is(err, genbank.ErrNotFound) {
			t.Fatal("no job may stay active after a restart")
		}
		if _, err := qs.StartTest(ctx, teacher, "setA"); err != nil {
			t.Fatalf("the recovered set is usable again: %v", err)
		}
		if n, _ := genbank.RecoverInterrupted(ctx, b.g, now.Add(2*time.Minute)); n != 0 {
			t.Fatal("recovery is idempotent")
		}
	})
}

// ============================================================================================ resume

// quotaAfter lets the first `limit` calls through (counting from the first call this function receives), then reports quota exhaustion.
func quotaAfter(limit int) func(int, map[string]any) (map[string]any, *contracts.Error) {
	first := 0
	return func(n int, p map[string]any) (map[string]any, *contracts.Error) {
		if first == 0 {
			first = n
		}
		if n-first >= limit {
			e := contracts.NewError("quota_exhausted", "every provider is at its limit", false)
			e.Details = map[string]any{"retry_after_s": 30}
			return nil, e
		}
		return uniqueGen(n, p)
	}
}

func TestResumeCreatesOnlyTheMissingQuestions(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		ctx := testCtx(t)
		g := newGenEnv(t, b, svc)
		g.run.gen = quotaAfter(2)
		job, _ := g.start(t, func(r *generation.Request) { r.Count = 5 })
		job = g.finish(t, job.ID)
		if job.Status != genbank.JobPartial || job.Generated != 2 {
			t.Fatalf("%+v", job)
		}
		before, _, _ := b.g.SearchQuestions(ctx, teacher, genbank.QFilter{SetID: job.SetID, InSetOrder: true, Limit: 50})
		callsBefore := len(g.run.callsOf("question.generate"))

		// a teacher who does not own the job cannot touch it
		if _, _, err := g.gs.Resume(ctx, "someone-else", job.ID); !errors.Is(err, genbank.ErrNotFound) {
			t.Fatalf("%v", err)
		}
		g.run.gen = uniqueGen // the providers are back
		j2, running, err := g.gs.Resume(ctx, teacher, job.ID)
		if err != nil || running || j2.ID != job.ID || j2.SetID != job.SetID || j2.RequestID != job.RequestID {
			t.Fatalf("the SAME job, set and request id continue: %+v %v %v", j2, running, err)
		}
		j2 = g.finish(t, job.ID)
		if j2.Status != genbank.JobCompleted || j2.Generated != 5 || j2.Resumes != 1 || j2.Requested != 5 || j2.Counts.Total != 5 {
			t.Fatalf("%+v", j2)
		}
		calls := g.run.callsOf("question.generate")
		if len(calls)-callsBefore != 3 {
			t.Fatalf("only the 3 missing questions may be requested, made %d", len(calls)-callsBefore)
		}
		if av, _ := calls[callsBefore].Params["avoid_texts"].([]any); len(av) != 2 {
			t.Fatalf("the questions already saved must be given as 'do not repeat': %v", calls[callsBefore].Params["avoid_texts"])
		}
		after, total, _ := b.g.SearchQuestions(ctx, teacher, genbank.QFilter{SetID: job.SetID, InSetOrder: true, Limit: 50})
		if total != 5 || len(after) != 5 {
			t.Fatalf("%d questions", total)
		}
		seenText := map[string]bool{}
		for i, q := range after {
			if q.Number != i+1 || seenText[q.TextKey] {
				t.Fatalf("numbers must continue 1..5 without repeats or duplicates: %d %v", q.Number, seenText[q.TextKey])
			}
			seenText[q.TextKey] = true
		}
		for i := range before {
			if after[i].ID != before[i].ID || after[i].QuestionText != before[i].QuestionText || after[i].Version != before[i].Version {
				t.Fatal("a question that was already saved must not be touched, regenerated or re-verified")
			}
		}
		set, _ := b.g.GetSet(ctx, teacher, job.SetID)
		if set.Status != genbank.SetComplete || set.Counts.Total != 5 {
			t.Fatalf("%+v", set)
		}
		// nothing left to do: a second resume is refused, not repeated
		var nr *generation.NotResumableError
		if _, _, err := g.gs.Resume(ctx, teacher, job.ID); !errors.As(err, &nr) {
			t.Fatalf("%v", err)
		}
	})
}

func TestResumeRefusesWhatCannotBeResumedAndNeverRunsTwoJobsAtOnce(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		ctx := testCtx(t)
		g := newGenEnv(t, b, svc)
		var nr *generation.NotResumableError

		// a generation that saved nothing has nothing to resume (and left no set behind)
		g.run.gen = func(int, map[string]any) (map[string]any, *contracts.Error) {
			return nil, contracts.NewError("ai_not_configured", "no key", false)
		}
		empty, _ := g.start(t, nil)
		empty = g.finish(t, empty.ID)
		if _, _, err := g.gs.Resume(ctx, teacher, empty.ID); !errors.As(err, &nr) {
			t.Fatalf("%v", err)
		}

		// a partial job, and a second generation that is running right now
		g.run.gen = quotaAfter(1)
		partial, _ := g.start(t, func(r *generation.Request) { r.Count = 4 })
		partial = g.finish(t, partial.ID)
		if partial.Status != genbank.JobPartial {
			t.Fatalf("%+v", partial)
		}
		release := make(chan struct{})
		g.run.gen = func(n int, p map[string]any) (map[string]any, *contracts.Error) {
			<-release
			return uniqueGen(n, p)
		}
		busy, err := g.start(t, func(r *generation.Request) { r.Count = 2 })
		if err != nil {
			t.Fatal(err)
		}
		var be *generation.BusyError
		if _, _, err := g.gs.Resume(ctx, teacher, partial.ID); !errors.As(err, &be) || be.JobID != busy.ID {
			t.Fatalf("only one generation may run per teacher: %v", err)
		}
		if j, running, err := g.gs.Resume(ctx, teacher, busy.ID); err != nil || !running || j.ID != busy.ID {
			t.Fatalf("resuming the running job just returns it: %+v %v %v", j, running, err)
		}
		close(release)
		g.finish(t, busy.ID)
		g.run.gen = uniqueGen
		if _, _, err := g.gs.Resume(ctx, teacher, partial.ID); err != nil {
			t.Fatalf("once the other generation is over the partial job can be resumed: %v", err)
		}
		if done := g.finish(t, partial.ID); done.Status != genbank.JobCompleted || done.Generated != 4 {
			t.Fatalf("%+v", done)
		}
	})
}

// ============================================================================================ provider recording and the response contract

func TestProviderAndModelAreRecordedOnEveryQuestion(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		g := newGenEnv(t, b, svc)
		g.run.gen = func(n int, p map[string]any) (map[string]any, *contracts.Error) {
			d, e := uniqueGen(n, p)
			d["provider"], d["model"] = "openai", "gpt-4.1-mini"
			return d, e
		}
		job, _ := g.start(t, func(r *generation.Request) { r.Count = 2 })
		job = g.finish(t, job.ID)
		qs, _, _ := b.g.SearchQuestions(testCtx(t), teacher, genbank.QFilter{SetID: job.SetID, Limit: 10})
		if job.Status != genbank.JobCompleted || len(qs) != 2 {
			t.Fatalf("%+v", job)
		}
		for _, q := range qs {
			if q.GenerationProvider != "openai" || q.GenerationModel != "gpt-4.1-mini" {
				t.Fatalf("%q %q", q.GenerationProvider, q.GenerationModel)
			}
			raw, _ := json.Marshal(q)
			if !strings.Contains(string(raw), `"generation_provider":"openai"`) {
				t.Fatalf("the provider is part of the question: %s", raw)
			}
		}
		// a question stored by Phase 2 (no provider field) still loads and serialises
		old := mkQ(job.SetID, 9, g.tr.Fractions, curriculum.Category{}, g.tr, 4, genbank.Verified, utc(2026, 1, 1, 0, 0), "A Phase 2 era question without a provider?")
		if err := b.g.InsertQuestion(testCtx(t), old); err != nil {
			t.Fatal(err)
		}
		got, err := b.g.GetQuestion(testCtx(t), teacher, old.ID)
		if err != nil || got.GenerationProvider != "" {
			t.Fatalf("%+v %v", got, err)
		}
	})
}

func TestAnAnswerForADifferentSelectionOrWithoutTheContractFieldsIsNeverSaved(t *testing.T) {
	cases := map[string]func(map[string]any, map[string]any){
		"another class": func(d, p map[string]any) {
			d["context"] = map[string]any{"class_name": "Class 9", "subject": "x", "chapter": "y", "difficulty": 7}
		},
		"another difficulty": func(d, p map[string]any) {
			c := copyMap(p["context"].(map[string]any))
			c["difficulty"] = 2
			d["context"] = c
		},
		"extra topic": func(d, p map[string]any) {
			c := copyMap(p["context"].(map[string]any))
			c["topic"] = "Surprise"
			d["context"] = c
		},
		"no context":           func(d, p map[string]any) { d["context"] = nil },
		"no timestamp":         func(d, p map[string]any) { d["generated_at"] = nil },
		"provider not a token": func(d, p map[string]any) { d["provider"] = "OpenAI; DROP TABLE" },
		"unknown extra field":  func(d, p map[string]any) { d["raw_provider_response"] = "{...}" },
	}
	for name, mutate := range cases {
		name, mutate := name, mutate
		t.Run(name, func(t *testing.T) {
			forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
				g := newGenEnv(t, b, svc)
				g.run.gen = func(n int, p map[string]any) (map[string]any, *contracts.Error) {
					d, _ := uniqueGen(n, p)
					mutate(d, p)
					return d, nil
				}
				job, _ := g.start(t, func(r *generation.Request) { r.Count = 2 })
				job = g.finish(t, job.ID)
				if job.Status != genbank.JobFailed || job.Generated != 0 || job.SetID != "" {
					t.Fatalf("nothing from such an answer may be saved: %+v", job)
				}
				if len(job.Errors) == 0 || job.Errors[0].Code != "invalid_ai_output" {
					t.Fatalf("%+v", job.Errors)
				}
				if n := len(g.run.callsOf("answer.verify")); n != 0 {
					t.Fatalf("an invalid answer must never reach the verification engines (%d calls)", n)
				}
			})
		})
	}
}

func copyMap(m map[string]any) map[string]any {
	out := map[string]any{}
	for k, v := range m {
		out[k] = v
	}
	return out
}

func TestAIErrorMessagesAreProviderNeutralAndSafe(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		g := newGenEnv(t, b, svc)
		g.run.gen = func(int, map[string]any) (map[string]any, *contracts.Error) {
			e := contracts.NewError("quota_exhausted", "Every configured AI provider has reached its quota", false)
			e.Details = map[string]any{"retry_after_s": 42, "providers": []any{
				map[string]any{"provider": "gemini", "problem": "rate_limited"},
				map[string]any{"provider": "openai", "problem": "model_not_found"},
				map[string]any{"provider": "<b>evil</b>", "problem": "rate limited <script>"}, // anything that is not a plain token is dropped
			}}
			return nil, e
		}
		job, _ := g.start(t, nil)
		job = g.finish(t, job.ID)
		m := job.Message
		for _, want := range []string{"Every configured AI provider", "gemini: rate_limited", "openai: model_not_found", "42 seconds"} {
			if !strings.Contains(m, want) {
				t.Errorf("%q missing from %q", want, m)
			}
		}
		for _, bad := range []string{"Gemini API key", "<b>", "script", "evil"} {
			if strings.Contains(m, bad) {
				t.Errorf("%q must not appear in %q", bad, m)
			}
		}
	})
}
