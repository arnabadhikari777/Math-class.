package questions

import (
	"context"
	"errors"
	"testing"
	"time"
)

func q(id, owner, key string) Question {
	opts := map[string]string{"A": "1", "B": "2", "C": "3", "D": "4"}
	b := "B"
	return Question{ID: id, SetID: "s1", Owner: owner, QuestionText: "text " + id, Options: opts, CorrectOption: &b, ContentKey: key, Version: 1, ValidationStatus: StatusValid, CreatedAt: time.Now().UTC(), UpdatedAt: time.Now().UTC()}
}

func TestDuplicateProtectionIsPerOwner(t *testing.T) {
	m, ctx := NewMemory(), context.Background()
	n, dups, _ := m.InsertQuestions(ctx, []Question{q("a", "t1", "k1"), q("b", "t1", "k1"), q("c", "t2", "k1"), q("d", "t1", "k2")})
	if n != 3 || len(dups) != 1 || dups[0] != "b" {
		t.Fatalf("inserted=%d dups=%v", n, dups)
	}
}

func TestOwnersNeverSeeEachOther(t *testing.T) {
	m, ctx := NewMemory(), context.Background()
	_, _, _ = m.InsertQuestions(ctx, []Question{q("a", "t1", "k1")})
	if _, err := m.GetQuestion(ctx, "t2", "a"); !errors.Is(err, ErrNotFound) {
		t.Fatal("cross-owner read")
	}
	if n, _ := m.DeleteQuestions(ctx, "t2", []string{"a"}); n != 0 {
		t.Fatal("cross-owner delete")
	}
	if got, _ := m.GetQuestions(ctx, "t2", []string{"a"}); len(got) != 0 {
		t.Fatal("cross-owner bulk read")
	}
	if list, total, _ := m.ListQuestions(ctx, "t2", Filter{}); len(list) != 0 || total != 0 {
		t.Fatal("cross-owner list")
	}
}

func TestOptimisticLockAndEditDuplicate(t *testing.T) {
	m, ctx := NewMemory(), context.Background()
	_, _, _ = m.InsertQuestions(ctx, []Question{q("a", "t1", "k1"), q("b", "t1", "k2")})
	a, _ := m.GetQuestion(ctx, "t1", "a")
	a.Version = 2
	if err := m.ReplaceQuestion(ctx, a); err != nil {
		t.Fatal(err)
	}
	if err := m.ReplaceQuestion(ctx, a); !errors.Is(err, ErrConflict) { // same stale write again
		t.Fatalf("expected conflict, got %v", err)
	}
	b, _ := m.GetQuestion(ctx, "t1", "b")
	b.Version, b.ContentKey = 2, "k1" // editing b into a's content
	if err := m.ReplaceQuestion(ctx, b); !errors.Is(err, ErrDuplicate) {
		t.Fatalf("expected duplicate, got %v", err)
	}
}

func TestFiltersAndPaging(t *testing.T) {
	m, ctx := NewMemory(), context.Background()
	img := q("img", "t1", "k1")
	img.RequiresImage = true
	topic := "Triangles"
	img.Topic = &topic
	img.QuestionText = "Find the angle in the figure"
	done := q("done", "t1", "k2")
	done.RequiresImage, done.TeacherImage = true, &ImageRef{ID: 3, URL: "https://x/y.png"}
	review := q("rev", "t1", "k3")
	review.ValidationStatus, review.Saved = StatusNeedsReview, true
	other := q("o", "t1", "k4")
	other.SetID = "s2"
	_, _, _ = m.InsertQuestions(ctx, []Question{img, done, review, other})
	yes, no := true, false
	cases := []struct {
		f    Filter
		want int
	}{
		{Filter{SetID: "s1"}, 3}, {Filter{Status: StatusNeedsReview}, 1}, {Filter{RequiresImage: &yes, HasImage: &no}, 1}, {Filter{HasImage: &yes}, 1},
		{Filter{Saved: &yes}, 1}, {Filter{Q: "ANGLE"}, 1}, {Filter{Topic: "triangles"}, 1}, {Filter{Q: "no such text"}, 0},
	}
	for i, c := range cases {
		if _, total, _ := m.ListQuestions(ctx, "t1", c.f); total != c.want {
			t.Errorf("case %d: total %d, want %d", i, total, c.want)
		}
	}
	list, total, _ := m.ListQuestions(ctx, "t1", Filter{Limit: 2, Skip: 1})
	if total != 4 || len(list) != 2 {
		t.Fatalf("paging: %d %d", total, len(list))
	}
}

func TestImportableRules(t *testing.T) {
	good := q("a", "t", "k")
	if ok, _ := good.Importable(); !ok {
		t.Fatal("a valid question with an answer is importable")
	}
	bad := map[string]func(*Question){
		"invalid":       func(x *Question) { x.ValidationStatus = StatusInvalid },
		"needs review":  func(x *Question) { x.ValidationStatus = StatusNeedsReview },
		"no answer":     func(x *Question) { x.CorrectOption = nil },
		"missing image": func(x *Question) { x.RequiresImage = true },
	}
	for name, mod := range bad {
		x := q("a", "t", "k")
		mod(&x)
		if ok, why := x.Importable(); ok || why == "" {
			t.Errorf("%s must be blocked with a reason", name)
		}
	}
	x := q("a", "t", "k")
	x.RequiresImage, x.TeacherImage = true, &ImageRef{ID: 1}
	if ok, _ := x.Importable(); !ok {
		t.Fatal("an attached image releases the question")
	}
}

func TestDeleteSetRemovesItsQuestions(t *testing.T) {
	m, ctx := NewMemory(), context.Background()
	_ = m.CreateSet(ctx, Set{ID: "s1", Owner: "t1"})
	_, _, _ = m.InsertQuestions(ctx, []Question{q("a", "t1", "k1"), q("b", "t1", "k2")})
	if n, err := m.DeleteSet(ctx, "t1", "s1"); err != nil || n != 2 {
		t.Fatalf("%d %v", n, err)
	}
	if _, err := m.DeleteSet(ctx, "t1", "s1"); !errors.Is(err, ErrNotFound) {
		t.Fatal("second delete")
	}
}
