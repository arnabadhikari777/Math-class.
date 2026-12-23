package tests

import (
	"errors"
	"strconv"
	"testing"
	"time"

	"hybridquestionmaker/orchestrator/internal/curriculum"
	"hybridquestionmaker/orchestrator/internal/genbank"
)

func TestClassesAreCreatedAutomaticallyAndOnlyOnce(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		for i := 0; i < 3; i++ {
			cs, err := svc.List(testCtx(t), teacher, curriculum.Filter{Kind: curriculum.KindClass}, false)
			if err != nil || len(cs) != 13 {
				t.Fatalf("run %d: %d classes, %v", i, len(cs), err)
			}
			for n, c := range cs {
				if c.ClassNumber != n+1 || c.Name != curriculum.ClassLabel(n+1) || c.Source != curriculum.SourceAuto || c.ClassID != c.ID {
					t.Fatalf("bad class record %+v", c)
				}
			}
		}
		other, _ := svc.List(testCtx(t), "someone-else", curriculum.Filter{Kind: curriculum.KindClass}, false)
		cs, _ := svc.List(testCtx(t), teacher, curriculum.Filter{Kind: curriculum.KindClass}, false)
		if other[0].ID == cs[0].ID {
			t.Fatal("categories are per teacher")
		}
	})
}

func itoa(n int) string { return strconv.Itoa(n) }

func TestHierarchyRelationshipsAreEnforced(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		tr := buildTree(t, svc)
		ctx := testCtx(t)
		if tr.Fractions.ClassID != tr.Class5.ID || tr.Fractions.SubjectID != tr.Math5.ID || tr.Proper.ChapterID != tr.Fractions.ID || tr.Proper.SubjectID != tr.Math5.ID || tr.Proper.ClassID != tr.Class5.ID {
			t.Fatalf("ancestor ids are wrong: %+v %+v", tr.Fractions, tr.Proper)
		}
		bad := []curriculum.CreateInput{
			{Kind: curriculum.KindChapter, ParentID: tr.Class5.ID, Name: "Fractions again"}, // a chapter must be under a subject
			{Kind: curriculum.KindTopic, ParentID: tr.Math5.ID, Name: "x"},                  // a topic must be under a chapter
			{Kind: curriculum.KindSubject, ParentID: tr.Fractions.ID, Name: "x"},
			{Kind: curriculum.KindClass, ParentID: "", Name: "Class 13"}, // classes are automatic
			{Kind: curriculum.KindSubject, ParentID: "cat-missing", Name: "x"},
			{Kind: curriculum.KindSubject, ParentID: tr.Class5.ID, Name: "   "},
		}
		for _, in := range bad {
			if _, err := svc.Create(ctx, teacher, in); !errors.Is(err, curriculum.ErrInvalid) {
				t.Errorf("%+v: want ErrInvalid, got %v", in, err)
			}
		}
		// a selection is only valid when every level belongs to the one above
		if _, err := svc.Resolve(ctx, teacher, tr.Class5.ID, tr.Math5.ID, tr.Fractions.ID, tr.Proper.ID, true); err != nil {
			t.Fatal(err)
		}
		for name, ids := range map[string][4]string{
			"geography chapter under mathematics": {tr.Class5.ID, tr.Math5.ID, tr.Rivers.ID, ""},
			"class 6 subject in class 5":          {tr.Class5.ID, tr.Math6.ID, tr.Algebra6.ID, ""},
			"topic of another chapter":            {tr.Class5.ID, tr.Geo5.ID, tr.Rivers.ID, tr.Proper.ID},
			"chapter id used as a subject":        {tr.Class5.ID, tr.Fractions.ID, "", ""},
		} {
			if _, err := svc.Resolve(ctx, teacher, ids[0], ids[1], ids[2], ids[3], true); err == nil {
				t.Errorf("%s must be refused", name)
			}
		}
		if _, err := svc.Resolve(ctx, teacher, "", "", "", "", true); !errors.Is(err, curriculum.ErrInvalid) {
			t.Error("a class is required")
		}
		// the same chapter name is fine under another subject, never twice under one
		if _, err := svc.Create(ctx, teacher, curriculum.CreateInput{Kind: curriculum.KindChapter, ParentID: tr.Geo5.ID, Name: "Fractions"}); err != nil {
			t.Errorf("same name under another parent must be allowed: %v", err)
		}
	})
}

func TestDuplicateCategoriesArePrevented(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		tr := buildTree(t, svc)
		for _, name := range []string{"Mathematics", "  mathematics ", "MATHEMATICS", "mathematics"} {
			if _, err := svc.Create(testCtx(t), teacher, curriculum.CreateInput{Kind: curriculum.KindSubject, ParentID: tr.Class5.ID, Name: name}); !errors.Is(err, curriculum.ErrDuplicate) {
				t.Errorf("%q: want ErrDuplicate, got %v", name, err)
			}
		}
		// two concurrent creations of the same name: exactly one wins (unique index / lock)
		done := make(chan error, 8)
		for i := 0; i < 8; i++ {
			go func() {
				_, err := svc.Create(testCtx(t), teacher, curriculum.CreateInput{Kind: curriculum.KindSubject, ParentID: tr.Class6.ID, Name: "Science"})
				done <- err
			}()
		}
		okN := 0
		for i := 0; i < 8; i++ {
			if err := <-done; err == nil {
				okN++
			} else if !errors.Is(err, curriculum.ErrDuplicate) {
				t.Fatal(err)
			}
		}
		if okN != 1 {
			t.Fatalf("%d concurrent creations succeeded, want exactly 1", okN)
		}
	})
}

func TestRenamingNeverBreaksQuestionReferences(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		tr := buildTree(t, svc)
		ctx := testCtx(t)
		for i, txt := range []string{"What is 1/2 of 10?", "Which is a proper fraction?", "Simplify 4/8"} {
			if err := b.g.InsertQuestion(ctx, mkQ("qs-1", i+1, tr.Fractions, tr.Proper, tr, 3, genbank.Verified, utc(2026, 12, 10, 5, 0), txt)); err != nil {
				t.Fatal(err)
			}
		}
		name := "Fractions and Decimals"
		desc := "Edited description"
		ord := 7
		upd, err := svc.Update(ctx, teacher, tr.Fractions.ID, curriculum.Patch{Name: &name, Description: &desc, Order: &ord})
		if err != nil || upd.Name != name || upd.Description != desc || upd.Order != 7 || upd.ID != tr.Fractions.ID {
			t.Fatalf("%+v %v", upd, err)
		}
		qs, total, err := b.g.SearchQuestions(ctx, teacher, genbank.QFilter{ChapterID: tr.Fractions.ID})
		if err != nil || total != 3 || len(qs) != 3 {
			t.Fatalf("after the rename %d questions are found under the chapter id (%v)", total, err)
		}
		lab := svc.Describe(ctx, teacher, qs[0].ClassID, qs[0].SubjectID, qs[0].ChapterID, qs[0].TopicID)
		if lab.Chapter != name || lab.Path != "Class 5 › Mathematics › Fractions and Decimals › Proper fractions" {
			t.Fatalf("labels must show the NEW name: %+v", lab)
		}
		got, _ := svc.Get(ctx, teacher, tr.Fractions.ID)
		if got.QuestionCount != 3 || got.ChildCount != 2 {
			t.Fatalf("counts: %+v", got)
		}
		// an invalid rename changes nothing; a rename to an existing sibling is refused
		clash := "  fractions AND decimals"
		if _, err := svc.Update(ctx, teacher, tr.Fractions.ID, curriculum.Patch{Name: &clash}); err != nil {
			t.Fatalf("renaming to (a variant of) its own name is fine: %v", err)
		}
		other := mustCreate(t, svc, curriculum.KindChapter, tr.Math5.ID, "Decimals")
		if _, err := svc.Update(ctx, teacher, other.ID, curriculum.Patch{Name: &name}); !errors.Is(err, curriculum.ErrDuplicate) {
			t.Fatalf("want ErrDuplicate, got %v", err)
		}
		// a stale editor is told so
		stale := 1
		n2 := "Another"
		if _, err := svc.Update(ctx, teacher, tr.Fractions.ID, curriculum.Patch{Name: &n2, Version: &stale}); !errors.Is(err, curriculum.ErrConflict) {
			t.Fatalf("want ErrConflict, got %v", err)
		}
	})
}

func TestMovingACategoryKeepsDescendantsAndQuestionsConsistent(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		tr := buildTree(t, svc)
		ctx := testCtx(t)
		_ = b.g.InsertQuestion(ctx, mkQ("qs-1", 1, tr.Fractions, tr.Proper, tr, 2, genbank.Verified, utc(2026, 12, 10, 5, 0), "Q about proper fractions?"))
		_ = b.g.InsertQuestion(ctx, mkQ("qs-1", 2, tr.Fractions, curriculum.Category{}, tr, 2, genbank.Verified, utc(2026, 12, 10, 5, 0), "Q directly in the chapter?"))
		// move the chapter from Class 5 Mathematics to Class 6 Mathematics
		moved, err := svc.Update(ctx, teacher, tr.Fractions.ID, curriculum.Patch{ParentID: &tr.Math6.ID})
		if err != nil || moved.ParentID != tr.Math6.ID || moved.SubjectID != tr.Math6.ID || moved.ClassID != tr.Class6.ID {
			t.Fatalf("%+v %v", moved, err)
		}
		topic, _ := svc.Get(ctx, teacher, tr.Proper.ID)
		if topic.ClassID != tr.Class6.ID || topic.SubjectID != tr.Math6.ID || topic.ChapterID != tr.Fractions.ID || topic.ParentID != tr.Fractions.ID {
			t.Fatalf("the topic must follow its chapter: %+v", topic)
		}
		qs, total, _ := b.g.SearchQuestions(ctx, teacher, genbank.QFilter{ClassID: tr.Class6.ID, SubjectID: tr.Math6.ID, ChapterID: tr.Fractions.ID})
		if total != 2 || len(qs) != 2 {
			t.Fatalf("questions must follow the chapter, found %d", total)
		}
		if _, total, _ := b.g.SearchQuestions(ctx, teacher, genbank.QFilter{ClassID: tr.Class5.ID, ChapterID: tr.Fractions.ID}); total != 0 {
			t.Fatal("nothing may remain under the old class")
		}
		// invalid moves
		for name, parent := range map[string]string{"chapter under a class": tr.Class6.ID, "chapter under a chapter": tr.Algebra6.ID, "nowhere": "cat-nope"} {
			p := parent
			if _, err := svc.Update(ctx, teacher, tr.Fractions.ID, curriculum.Patch{ParentID: &p}); !errors.Is(err, curriculum.ErrInvalid) {
				t.Errorf("%s: want ErrInvalid, got %v", name, err)
			}
		}
		// moving onto a name that already exists there is refused and nothing changes
		clash := mustCreate(t, svc, curriculum.KindChapter, tr.Math5.ID, "Fractions")
		back := tr.Math5.ID
		if _, err := svc.Update(ctx, teacher, tr.Fractions.ID, curriculum.Patch{ParentID: &back}); !errors.Is(err, curriculum.ErrDuplicate) {
			t.Fatalf("want ErrDuplicate, got %v", err)
		}
		_ = clash
		still, _ := svc.Get(ctx, teacher, tr.Fractions.ID)
		if still.SubjectID != tr.Math6.ID {
			t.Fatal("a refused move must change nothing")
		}
	})
}

func TestArchiveRestoreAndGenerationOnlySeesActiveCategories(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		tr := buildTree(t, svc)
		ctx := testCtx(t)
		if _, err := svc.Archive(ctx, teacher, tr.Math5.ID); err != nil {
			t.Fatal(err)
		}
		visible, _ := svc.List(ctx, teacher, curriculum.Filter{ClassID: tr.Class5.ID, Kind: curriculum.KindChapter}, false)
		for _, c := range visible {
			if c.ID == tr.Fractions.ID {
				t.Fatal("chapters of an archived subject are hidden from the normal lists")
			}
		}
		all, _ := svc.List(ctx, teacher, curriculum.Filter{ClassID: tr.Class5.ID, Kind: curriculum.KindChapter, IncludeArchived: true}, false)
		if len(all) != 2 {
			t.Fatalf("include_archived must show them: %d", len(all))
		}
		if _, err := svc.Resolve(ctx, teacher, tr.Class5.ID, tr.Math5.ID, tr.Fractions.ID, "", true); !errors.Is(err, curriculum.ErrInactive) {
			t.Fatalf("archived categories cannot be used for new generation: %v", err)
		}
		if _, err := svc.Resolve(ctx, teacher, tr.Class5.ID, tr.Math5.ID, tr.Fractions.ID, "", false); err != nil {
			t.Fatalf("but they can still be looked up (existing questions keep their references): %v", err)
		}
		if _, err := svc.Create(ctx, teacher, curriculum.CreateInput{Kind: curriculum.KindChapter, ParentID: tr.Math5.ID, Name: "New"}); !errors.Is(err, curriculum.ErrInactive) {
			t.Fatalf("nothing can be added under an archived subject: %v", err)
		}
		// restoring a chapter while its subject is archived is refused; restoring the subject brings back what was archived with it
		if _, err := svc.Restore(ctx, teacher, tr.Fractions.ID); !errors.Is(err, curriculum.ErrInactive) {
			t.Fatalf("want ErrInactive, got %v", err)
		}
		if _, err := svc.Restore(ctx, teacher, tr.Math5.ID); err != nil {
			t.Fatal(err)
		}
		if _, err := svc.Resolve(ctx, teacher, tr.Class5.ID, tr.Math5.ID, tr.Fractions.ID, tr.Proper.ID, true); err != nil {
			t.Fatalf("restored: %v", err)
		}
		// a category archived on its own stays archived when its parent is archived and restored
		_, _ = svc.Archive(ctx, teacher, tr.Proper.ID)
		_, _ = svc.Archive(ctx, teacher, tr.Math5.ID)
		_, _ = svc.Restore(ctx, teacher, tr.Math5.ID)
		if _, err := svc.Resolve(ctx, teacher, tr.Class5.ID, tr.Math5.ID, tr.Fractions.ID, tr.Proper.ID, true); !errors.Is(err, curriculum.ErrInactive) {
			t.Fatalf("the topic archived by itself stays archived: %v", err)
		}
	})
}

func TestDeleteOnlyWhenSafe(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		tr := buildTree(t, svc)
		ctx := testCtx(t)
		_ = b.g.InsertQuestion(ctx, mkQ("qs-1", 1, tr.Fractions, tr.Proper, tr, 2, genbank.Verified, utc(2026, 12, 10, 5, 0), "A question in a topic?"))
		var inUse *curriculum.InUseError
		if err := svc.Delete(ctx, teacher, tr.Proper.ID); !errors.As(err, &inUse) || inUse.Questions != 1 {
			t.Fatalf("a topic with questions must not be deleted: %v", err)
		}
		if err := svc.Delete(ctx, teacher, tr.Fractions.ID); !errors.As(err, &inUse) || inUse.Children != 2 {
			t.Fatalf("a chapter with topics must not be deleted: %v", err)
		}
		if err := svc.Delete(ctx, teacher, tr.Class5.ID); !errors.Is(err, curriculum.ErrInvalid) {
			t.Fatalf("classes are never deleted: %v", err)
		}
		if err := svc.Delete(ctx, teacher, tr.Improper.ID); err != nil { // empty: allowed
			t.Fatal(err)
		}
		if _, err := svc.Get(ctx, teacher, tr.Improper.ID); !errors.Is(err, curriculum.ErrNotFound) {
			t.Fatal("deleted")
		}
		if err := svc.Delete(ctx, "someone-else", tr.Proper.ID); !errors.Is(err, curriculum.ErrNotFound) {
			t.Fatal("another teacher can neither see nor delete it")
		}
		if n, _ := b.refs.CountIn(ctx, teacher, curriculum.KindTopic, tr.Proper.ID); n != 1 {
			t.Fatal("the question is untouched")
		}
	})
}

func TestCurriculumImportIsIdempotentAndHonest(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		ctx := testCtx(t)
		doc := curriculum.ImportDoc{Format: curriculum.ImportFormat, Source: "my own list", Classes: []curriculum.ImportClass{
			{Class: 7, Subjects: []curriculum.ImportSubject{{Name: "Mathematics", Chapters: []curriculum.ImportChapter{
				{Name: "Integers", Topics: []curriculum.ImportTopic{{Name: "Addition"}, {Name: "Subtraction"}}}, {Name: "Fractions"}}}}},
			{Class: 99, Subjects: []curriculum.ImportSubject{{Name: "X"}}},
		}}
		rep, err := svc.Import(ctx, teacher, doc)
		if err != nil || rep.Created["subject"] != 1 || rep.Created["chapter"] != 2 || rep.Created["topic"] != 2 || len(rep.Errors) != 1 {
			t.Fatalf("%+v %v", rep, err)
		}
		again, _ := svc.Import(ctx, teacher, doc)
		if again.Created["subject"]+again.Created["chapter"]+again.Created["topic"] != 0 || again.Existing != 5 {
			t.Fatalf("a second import must create nothing: %+v", again)
		}
		cs, _ := svc.List(ctx, teacher, curriculum.Filter{ClassID: classByNumber(t, svc, 7).ID}, false)
		if len(cs) != 1+1+2+2 {
			t.Fatalf("%d categories under class 7", len(cs))
		}
		for _, c := range cs {
			if c.Kind != curriculum.KindClass && c.Source != curriculum.SourceImport {
				t.Fatalf("imported items are marked as imported: %+v", c)
			}
		}
		if _, err := svc.Import(ctx, teacher, curriculum.ImportDoc{Format: "other"}); !errors.Is(err, curriculum.ErrInvalid) {
			t.Fatal("unknown format refused")
		}
		if _, err := svc.Import(ctx, teacher, curriculum.ImportDoc{Format: curriculum.ImportFormat}); !errors.Is(err, curriculum.ErrInvalid) {
			t.Fatal("an empty file is refused")
		}
	})
}

var _ = time.Second
