package tests

import (
	"fmt"
	"os"
	"strings"
	"testing"
	"time"

	"hybridquestionmaker/orchestrator/internal/curriculum"
	"hybridquestionmaker/orchestrator/internal/genbank"
)

// p2Backend is one storage implementation under test. The SAME tests run against the in-memory store and, when
// HQM_TEST_MONGODB_URI is set, against a real MongoDB (throw-away database).
type p2Backend struct {
	name string
	g    genbank.Store
	c    curriculum.Store
	refs curriculum.QuestionRefs
}

func p2Backends(t *testing.T) []p2Backend {
	t.Helper()
	gm := genbank.NewMemory()
	out := []p2Backend{{"memory", gm, curriculum.NewMemory(), gm}}
	if os.Getenv("HQM_TEST_MONGODB_URI") != "" {
		db, _ := openTestDB(t)
		ctx := testCtx(t)
		g, err := genbank.NewMongo(ctx, db.Database())
		if err != nil {
			t.Fatal(err)
		}
		c, err := curriculum.NewMongo(ctx, db.Database())
		if err != nil {
			t.Fatal(err)
		}
		out = append(out, p2Backend{"mongodb", g, c, g})
	} else if os.Getenv("HQM_REQUIRE_INTEGRATION") == "1" {
		t.Fatal("HQM_TEST_MONGODB_URI is required")
	}
	return out
}

// forEachBackend runs f once per storage implementation.
func forEachBackend(t *testing.T, f func(t *testing.T, b p2Backend, svc *curriculum.Service)) {
	for _, b := range p2Backends(t) {
		b := b
		t.Run(b.name, func(t *testing.T) { f(t, b, curriculum.NewService(b.c, b.refs)) })
	}
}

const teacher = "teacher-1"

// p2Tree creates Class 5 and 6 with Mathematics/Geography and a few chapters/topics (test data, not curriculum claims).
type p2Tree struct {
	Class5, Class6              curriculum.Category
	Math5, Geo5, Math6          curriculum.Category
	Fractions, Rivers, Algebra6 curriculum.Category
	Proper, Improper            curriculum.Category
}

func mustCreate(t *testing.T, svc *curriculum.Service, kind curriculum.Kind, parent, name string) curriculum.Category {
	t.Helper()
	c, err := svc.Create(testCtx(t), teacher, curriculum.CreateInput{Kind: kind, ParentID: parent, Name: name})
	if err != nil {
		t.Fatalf("create %s %q: %v", kind, name, err)
	}
	return c
}

func classByNumber(t *testing.T, svc *curriculum.Service, n int) curriculum.Category {
	t.Helper()
	cs, err := svc.List(testCtx(t), teacher, curriculum.Filter{Kind: curriculum.KindClass}, false)
	if err != nil {
		t.Fatal(err)
	}
	for _, c := range cs {
		if c.ClassNumber == n {
			return c
		}
	}
	t.Fatalf("class %d missing", n)
	return curriculum.Category{}
}

func buildTree(t *testing.T, svc *curriculum.Service) p2Tree {
	t.Helper()
	var tr p2Tree
	tr.Class5, tr.Class6 = classByNumber(t, svc, 5), classByNumber(t, svc, 6)
	tr.Math5 = mustCreate(t, svc, curriculum.KindSubject, tr.Class5.ID, "Mathematics")
	tr.Geo5 = mustCreate(t, svc, curriculum.KindSubject, tr.Class5.ID, "Geography")
	tr.Math6 = mustCreate(t, svc, curriculum.KindSubject, tr.Class6.ID, "Mathematics")
	tr.Fractions = mustCreate(t, svc, curriculum.KindChapter, tr.Math5.ID, "Fractions")
	tr.Rivers = mustCreate(t, svc, curriculum.KindChapter, tr.Geo5.ID, "Rivers")
	tr.Algebra6 = mustCreate(t, svc, curriculum.KindChapter, tr.Math6.ID, "Introduction to Algebra")
	tr.Proper = mustCreate(t, svc, curriculum.KindTopic, tr.Fractions.ID, "Proper fractions")
	tr.Improper = mustCreate(t, svc, curriculum.KindTopic, tr.Fractions.ID, "Improper fractions")
	return tr
}

var p2Seq int

// mkQ builds a stored question for the given categories.
func mkQ(setID string, number int, chap, topic curriculum.Category, tr p2Tree, diff int, status string, created time.Time, text string) genbank.Question {
	p2Seq++
	q := genbank.Question{ID: fmt.Sprintf("gq-test%06d", p2Seq), SetID: setID, Owner: teacher, Number: number, ClassID: chap.ClassID, SubjectID: chap.SubjectID, ChapterID: chap.ID,
		Difficulty: diff, QuestionType: genbank.TypeMCQ, QuestionText: text, OptionA: "1", OptionB: "2", OptionC: "3", OptionD: "4", ProposedAnswer: "B",
		VerificationStatus: status, ReviewStatus: genbank.ReviewPending, AnswerHistory: []genbank.AnswerChange{}, TextKey: genbank.TextKey(text), Version: 1, CreatedAt: created, UpdatedAt: created}
	if topic.ID != "" {
		q.TopicID = topic.ID
	}
	return q
}

func utc(y int, m time.Month, d, h, mi int) time.Time {
	return time.Date(y, m, d, h, mi, 0, 0, time.UTC)
}

func containsStr(s, sub string) bool { return strings.Contains(s, sub) }
