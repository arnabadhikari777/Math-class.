package tests

import (
	"context"
	"encoding/json"
	"testing"
	"time"

	"hybridquestionmaker/orchestrator/internal/questions"
	"hybridquestionmaker/orchestrator/internal/service"
)

func TestPhase4_ProcessingStatusIsDerivedNeverSetByAFlag(t *testing.T) {
	ans := "B"
	base := questions.Question{ValidationStatus: questions.StatusValid, CorrectOption: &ans, Reviewed: false}
	if base.ProcessingStatus() != questions.ProcReady {
		t.Fatalf("valid + answered = ready, got %s", base.ProcessingStatus())
	}
	noImg := base
	noImg.RequiresImage = true
	if noImg.ProcessingStatus() != questions.ProcWaitingForImage {
		t.Fatalf("a missing image must never be ready: %s", noImg.ProcessingStatus())
	}
	withImg := noImg
	withImg.TeacherImage = &questions.ImageRef{ID: 1, URL: "https://x/y.png"}
	if withImg.ProcessingStatus() != questions.ProcReady {
		t.Fatalf("image attached -> ready: %s", withImg.ProcessingStatus())
	}
	noAns := base
	noAns.CorrectOption, noAns.ValidationStatus = nil, questions.StatusNeedsReview
	noAns.Reviewed = true // "approved" by flag only
	if noAns.ProcessingStatus() == questions.ProcReady {
		t.Fatal("a missing answer cannot become ready by flipping the reviewed flag")
	}
	bad := base
	bad.ValidationStatus = questions.StatusInvalid
	if bad.ProcessingStatus() != questions.ProcInvalid {
		t.Fatal("invalid stays invalid")
	}
}

func TestPhase4_MarshalAddsDerivedFieldsAndKeepsOrigin(t *testing.T) {
	ans := "A"
	q := questions.Question{ID: "q-1", Origin: questions.OriginConverted, ValidationStatus: questions.StatusValid, CorrectOption: &ans}
	b, err := json.Marshal(q)
	if err != nil {
		t.Fatal(err)
	}
	var m map[string]any
	_ = json.Unmarshal(b, &m)
	if m["origin"] != "converted" || m["processing_status"] != "ready" || m["importable"] != true {
		t.Fatalf("%v", m)
	}
}

func TestPhase4_FromValidatedKeepsTheEngineOriginAndAnswerRecord(t *testing.T) {
	v := map[string]any{"question_text": "q?", "options": map[string]any{"A": "1", "B": "2", "C": "3", "D": "4"}, "validation_status": "needs_review", "origin": "converted",
		"answer_source": "source_key", "answer_status": "source_matched", "source_answer": "C", "source_answer_found": true, "answer_match_status": "matched", "verification_issues": []any{"verification_not_possible"},
		"chunk_index": float64(0), "source_number": float64(7), "ai_level": "llm", "ai_provider": "gemini"}
	now := time.Now()
	if q := service.FromValidated(v, "o", "j", "s", "", now); q.Origin != "converted" || q.AnswerSource != "source_key" || !q.SourceAnswerFound || *q.SourceNumber != 7 || *q.ChunkIndex != 0 || *q.AIProvider != "gemini" || len(q.VerificationIssues) != 1 {
		t.Fatalf("%+v", q)
	}
	if q := service.FromValidated(v, "o", "j", "s", "manual", now); q.Origin != "manual" {
		t.Fatal("an explicit origin (manual entry) wins")
	}
	if q := service.FromValidated(map[string]any{"question_text": "x", "options": map[string]any{}}, "o", "j", "s", "", now); q.Origin != "extracted" {
		t.Fatalf("missing origin defaults to extracted, never to 'generated': %s", q.Origin)
	}
	if q := service.FromValidated(v, "o", "j", "s", "bogus", now); q.Origin != "converted" {
		t.Fatalf("an unknown origin value is never stored: %s", q.Origin)
	}
}

func TestPhase4_AddSeenIsIdempotentAndOwnerScoped(t *testing.T) {
	st := questions.NewMemory()
	ctx := context.Background()
	q := questions.Question{ID: "q-1", Owner: "alice", ContentKey: "k1", SetID: "s"}
	if n, _, err := st.InsertQuestions(ctx, []questions.Question{q}); err != nil || n != 1 {
		t.Fatal(err)
	}
	f, p := "b.pdf", 3
	seen := questions.Seen{FileName: &f, PageNumber: &p, JobID: "job-2"}
	for i := 0; i < 3; i++ { // retrying the same job must not pile up entries
		if err := st.AddSeen(ctx, "alice", "k1", seen); err != nil {
			t.Fatal(err)
		}
	}
	_ = st.AddSeen(ctx, "mallory", "k1", questions.Seen{JobID: "x"}) // another teacher's key never touches alice's question
	got, err := st.GetQuestion(ctx, "alice", "q-1")
	if err != nil || len(got.AlsoFoundIn) != 1 || got.AlsoFoundIn[0].JobID != "job-2" {
		t.Fatalf("%v %+v", err, got.AlsoFoundIn)
	}
}

func TestPhase4_NormalizeStoredOptionsKeepsTheEmptyMcqSwitch(t *testing.T) {
	out := service.NormalizeStoredOptions(map[string]any{"pipeline": "auto", "mcq": map[string]any{}})
	if _, ok := out["mcq"]; !ok {
		t.Fatal("an empty mcq object switches the question stage on; dropping it made retried jobs produce no questions")
	}
	opts, err := service.ParseOptions(out, true)
	if err != nil || opts.MCQ == nil {
		t.Fatalf("%v %+v", err, opts.MCQ)
	}
}
