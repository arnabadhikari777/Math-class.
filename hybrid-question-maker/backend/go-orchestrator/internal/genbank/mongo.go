package genbank

import (
	"context"
	"errors"
	"fmt"
	"regexp"
	"strings"
	"time"

	"go.mongodb.org/mongo-driver/v2/bson"
	"go.mongodb.org/mongo-driver/v2/mongo"
	"go.mongodb.org/mongo-driver/v2/mongo/options"

	"hybridquestionmaker/orchestrator/internal/curriculum"
)

// Mongo is the MongoDB implementation of Store and curriculum.QuestionRefs.
type Mongo struct {
	db       *mongo.Database
	qs       *mongo.Collection
	sets     *mongo.Collection
	jobs     *mongo.Collection
	attempts *mongo.Collection
}

// NewMongo creates the HQM-owned collections' indexes (idempotent; nothing is dropped or modified).
func NewMongo(ctx context.Context, db *mongo.Database) (*Mongo, error) {
	m := &Mongo{db: db, qs: db.Collection(CollQuestions), sets: db.Collection(CollSets), jobs: db.Collection(CollJobs), attempts: db.Collection(CollAttempts)}
	type ix struct {
		c *mongo.Collection
		m mongo.IndexModel
	}
	partialString := func(field string) *options.IndexOptionsBuilder {
		return options.Index().SetUnique(true).SetPartialFilterExpression(bson.D{{Key: field, Value: bson.D{{Key: "$type", Value: "string"}}}})
	}
	for _, x := range []ix{
		{m.qs, mongo.IndexModel{Keys: bson.D{{Key: "owner", Value: 1}, {Key: "text_key", Value: 1}}, Options: partialString("text_key").SetName("uq_owner_text_key")}},
		{m.qs, mongo.IndexModel{Keys: bson.D{{Key: "owner", Value: 1}, {Key: "set_id", Value: 1}, {Key: "number", Value: 1}}, Options: options.Index().SetName("ix_owner_set_number")}},
		{m.qs, mongo.IndexModel{Keys: bson.D{{Key: "owner", Value: 1}, {Key: "class_id", Value: 1}, {Key: "subject_id", Value: 1}, {Key: "chapter_id", Value: 1}, {Key: "topic_id", Value: 1}, {Key: "difficulty", Value: 1}}, Options: options.Index().SetName("ix_owner_category_difficulty")}},
		{m.qs, mongo.IndexModel{Keys: bson.D{{Key: "owner", Value: 1}, {Key: "created_at", Value: -1}}, Options: options.Index().SetName("ix_owner_created")}},
		{m.qs, mongo.IndexModel{Keys: bson.D{{Key: "owner", Value: 1}, {Key: "verification_status", Value: 1}, {Key: "created_at", Value: -1}}, Options: options.Index().SetName("ix_owner_status_created")}},
		{m.sets, mongo.IndexModel{Keys: bson.D{{Key: "owner", Value: 1}, {Key: "created_at", Value: -1}}, Options: options.Index().SetName("ix_owner_created")}},
		{m.sets, mongo.IndexModel{Keys: bson.D{{Key: "owner", Value: 1}, {Key: "class_id", Value: 1}, {Key: "subject_id", Value: 1}, {Key: "chapter_id", Value: 1}}, Options: options.Index().SetName("ix_owner_category")}},
		{m.jobs, mongo.IndexModel{Keys: bson.D{{Key: "owner", Value: 1}, {Key: "request_id", Value: 1}}, Options: partialString("request_id").SetName("uq_owner_request")}},
		{m.jobs, mongo.IndexModel{Keys: bson.D{{Key: "owner", Value: 1}, {Key: "created_at", Value: -1}}, Options: options.Index().SetName("ix_owner_created")}},
		{m.attempts, mongo.IndexModel{Keys: bson.D{{Key: "owner", Value: 1}, {Key: "set_id", Value: 1}, {Key: "started_at", Value: -1}}, Options: options.Index().SetName("ix_owner_set_started")}},
	} {
		if _, err := x.c.Indexes().CreateOne(ctx, x.m); err != nil {
			return nil, fmt.Errorf("create %s indexes: %w", x.c.Name(), err)
		}
	}
	return m, nil
}

func (m *Mongo) Ping(ctx context.Context) error { return m.db.Client().Ping(ctx, nil) }

func e(k string, v any) bson.E { return bson.E{Key: k, Value: v} }

func idOwner(owner, id string) bson.D { return bson.D{e("_id", id), e("owner", owner)} }

func getOne[T any](ctx context.Context, c *mongo.Collection, owner, id string) (T, error) {
	var out T
	err := c.FindOne(ctx, idOwner(owner, id)).Decode(&out)
	if errors.Is(err, mongo.ErrNoDocuments) {
		return out, ErrNotFound
	}
	return out, err
}

// replaceVersioned writes doc only if the stored version is still version-1 (optimistic lock).
func replaceVersioned(ctx context.Context, c *mongo.Collection, owner, id string, version int, doc any) error {
	res, err := c.ReplaceOne(ctx, bson.D{e("_id", id), e("owner", owner), e("version", version-1)}, doc)
	if err != nil {
		if mongo.IsDuplicateKeyError(err) {
			return ErrDuplicate
		}
		return err
	}
	if res.MatchedCount == 0 {
		if n, cerr := c.CountDocuments(ctx, idOwner(owner, id)); cerr == nil && n == 0 {
			return ErrNotFound
		}
		return ErrConflict
	}
	return nil
}

func dateRange(from, to time.Time) (bson.D, bool) {
	var r bson.D
	if !from.IsZero() {
		r = append(r, e("$gte", from))
	}
	if !to.IsZero() {
		r = append(r, e("$lt", to))
	}
	return r, len(r) > 0
}

// ---- questions ----------------------------------------------------------------------------------------------------

func (m *Mongo) InsertQuestion(ctx context.Context, q Question) error {
	if _, err := m.qs.InsertOne(ctx, q); err != nil {
		if mongo.IsDuplicateKeyError(err) {
			return ErrDuplicate
		}
		return err
	}
	return nil
}

func (m *Mongo) GetQuestion(ctx context.Context, owner, id string) (Question, error) {
	return getOne[Question](ctx, m.qs, owner, id)
}

// questionFilter builds the MongoDB filter. EVERY given field is an exact-match condition on a stable id (or a value), and all
// of them are ANDed: selecting Class 5 -> Mathematics -> Chapter X -> Topic Y matches only questions that reference exactly those ids.
func questionFilter(owner string, f QFilter) bson.D {
	d := bson.D{e("owner", owner)}
	if f.SetID != "" {
		d = append(d, e("set_id", f.SetID))
	}
	if f.ClassID != "" {
		d = append(d, e("class_id", f.ClassID))
	}
	if f.SubjectID != "" {
		d = append(d, e("subject_id", f.SubjectID))
	}
	if f.ChapterID != "" {
		d = append(d, e("chapter_id", f.ChapterID))
	}
	if f.TopicID != "" {
		d = append(d, e("topic_id", f.TopicID))
	}
	if f.Difficulty != 0 {
		d = append(d, e("difficulty", f.Difficulty))
	}
	if f.VerificationStatus != "" {
		d = append(d, e("verification_status", f.VerificationStatus))
	}
	if f.ReviewStatus != "" {
		d = append(d, e("teacher_review_status", f.ReviewStatus))
	}
	if r, ok := dateRange(f.CreatedFrom, f.CreatedTo); ok {
		d = append(d, e("created_at", r))
	}
	if t := strings.TrimSpace(f.Text); t != "" {
		d = append(d, e("question_text", bson.D{e("$regex", regexp.QuoteMeta(t)), e("$options", "i")}))
	}
	return d
}

func (m *Mongo) SearchQuestions(ctx context.Context, owner string, f QFilter) ([]Question, int, error) {
	fd := questionFilter(owner, f)
	total, err := m.qs.CountDocuments(ctx, fd)
	if err != nil {
		return nil, 0, err
	}
	limit := f.Limit
	if limit <= 0 || limit > 500 {
		limit = 500
	}
	sort := bson.D{e("created_at", -1), e("_id", 1)}
	if f.InSetOrder {
		sort = bson.D{e("number", 1), e("_id", 1)}
	}
	cur, err := m.qs.Find(ctx, fd, options.Find().SetSort(sort).SetSkip(int64(max(f.Skip, 0))).SetLimit(int64(limit)))
	if err != nil {
		return nil, 0, err
	}
	out := []Question{}
	if err := cur.All(ctx, &out); err != nil {
		return nil, 0, err
	}
	return out, int(total), nil
}

func (m *Mongo) UpdateQuestion(ctx context.Context, q Question) error {
	return replaceVersioned(ctx, m.qs, q.Owner, q.ID, q.Version, q)
}

func (m *Mongo) DeleteSetQuestions(ctx context.Context, owner, setID string) (int, error) {
	res, err := m.qs.DeleteMany(ctx, bson.D{e("owner", owner), e("set_id", setID)})
	if err != nil {
		return 0, err
	}
	return int(res.DeletedCount), nil
}

// ---- sets ---------------------------------------------------------------------------------------------------------

func (m *Mongo) CreateSet(ctx context.Context, s Set) error {
	_, err := m.sets.InsertOne(ctx, s)
	return err
}

func (m *Mongo) GetSet(ctx context.Context, owner, id string) (Set, error) {
	return getOne[Set](ctx, m.sets, owner, id)
}

func (m *Mongo) ListSets(ctx context.Context, owner string, f SFilter) ([]Set, int, error) {
	d := bson.D{e("owner", owner)}
	for _, kv := range [][2]string{{"class_id", f.ClassID}, {"subject_id", f.SubjectID}, {"chapter_id", f.ChapterID}, {"topic_id", f.TopicID}} {
		if kv[1] != "" {
			d = append(d, e(kv[0], kv[1]))
		}
	}
	if f.Difficulty != 0 {
		d = append(d, e("difficulty", f.Difficulty))
	}
	if f.SavedOnly {
		d = append(d, e("saved", true))
	}
	if r, ok := dateRange(f.CreatedFrom, f.CreatedTo); ok {
		d = append(d, e("created_at", r))
	}
	total, err := m.sets.CountDocuments(ctx, d)
	if err != nil {
		return nil, 0, err
	}
	limit := f.Limit
	if limit <= 0 || limit > 200 {
		limit = 200
	}
	cur, err := m.sets.Find(ctx, d, options.Find().SetSort(bson.D{e("created_at", -1), e("_id", 1)}).SetSkip(int64(max(f.Skip, 0))).SetLimit(int64(limit)))
	if err != nil {
		return nil, 0, err
	}
	out := []Set{}
	if err := cur.All(ctx, &out); err != nil {
		return nil, 0, err
	}
	return out, int(total), nil
}

func (m *Mongo) UpdateSet(ctx context.Context, s Set) error {
	return replaceVersioned(ctx, m.sets, s.Owner, s.ID, s.Version, s)
}

func (m *Mongo) DeleteSet(ctx context.Context, owner, id string) error {
	res, err := m.sets.DeleteOne(ctx, idOwner(owner, id))
	if err != nil {
		return err
	}
	if res.DeletedCount == 0 {
		return ErrNotFound
	}
	return nil
}

// ---- jobs ---------------------------------------------------------------------------------------------------------

func (m *Mongo) CreateJob(ctx context.Context, j Job) error {
	if _, err := m.jobs.InsertOne(ctx, j); err != nil {
		if mongo.IsDuplicateKeyError(err) {
			return ErrDuplicate
		}
		return err
	}
	return nil
}

func (m *Mongo) GetJob(ctx context.Context, owner, id string) (Job, error) {
	return getOne[Job](ctx, m.jobs, owner, id)
}

func (m *Mongo) UpdateJob(ctx context.Context, j Job) error {
	res, err := m.jobs.ReplaceOne(ctx, idOwner(j.Owner, j.ID), j)
	if err != nil {
		return err
	}
	if res.MatchedCount == 0 {
		return ErrNotFound
	}
	return nil
}

func (m *Mongo) ListJobs(ctx context.Context, owner string, limit int) ([]Job, error) {
	if limit <= 0 || limit > 200 {
		limit = 50
	}
	cur, err := m.jobs.Find(ctx, bson.D{e("owner", owner)}, options.Find().SetSort(bson.D{e("created_at", -1)}).SetLimit(int64(limit)))
	if err != nil {
		return nil, err
	}
	out := []Job{}
	return out, cur.All(ctx, &out)
}

func (m *Mongo) FindJobByRequest(ctx context.Context, owner, requestID string) (Job, error) {
	var j Job
	err := m.jobs.FindOne(ctx, bson.D{e("owner", owner), e("request_id", requestID)}).Decode(&j)
	if errors.Is(err, mongo.ErrNoDocuments) {
		return j, ErrNotFound
	}
	return j, err
}

func (m *Mongo) ActiveJob(ctx context.Context, owner string) (Job, error) {
	var j Job
	err := m.jobs.FindOne(ctx, bson.D{e("owner", owner), e("status", bson.D{e("$in", bson.A{JobQueued, JobRunning})})}).Decode(&j)
	if errors.Is(err, mongo.ErrNoDocuments) {
		return j, ErrNotFound
	}
	return j, err
}

func (m *Mongo) ListActiveJobs(ctx context.Context) ([]Job, error) {
	cur, err := m.jobs.Find(ctx, bson.D{e("status", bson.D{e("$in", bson.A{JobQueued, JobRunning})})})
	if err != nil {
		return nil, err
	}
	var out []Job
	if err := cur.All(ctx, &out); err != nil {
		return nil, err
	}
	return out, nil
}

func (m *Mongo) InterruptActiveJobs(ctx context.Context, at time.Time) (int, error) {
	res, err := m.jobs.UpdateMany(ctx, bson.D{e("status", bson.D{e("$in", bson.A{JobQueued, JobRunning})})},
		bson.D{e("$set", bson.D{e("status", JobFailed), e("message", "The server restarted while this job was running."), e("updated_at", at), e("finished_at", at)})})
	if err != nil {
		return 0, err
	}
	return int(res.ModifiedCount), nil
}

// ---- attempts -----------------------------------------------------------------------------------------------------

func (m *Mongo) CreateAttempt(ctx context.Context, a Attempt) error {
	_, err := m.attempts.InsertOne(ctx, a)
	return err
}

func (m *Mongo) GetAttempt(ctx context.Context, owner, id string) (Attempt, error) {
	return getOne[Attempt](ctx, m.attempts, owner, id)
}

func (m *Mongo) UpdateAttempt(ctx context.Context, a Attempt) error {
	return replaceVersioned(ctx, m.attempts, a.Owner, a.ID, a.Version, a)
}

func (m *Mongo) ListAttempts(ctx context.Context, owner, setID string, limit int) ([]Attempt, error) {
	if limit <= 0 || limit > 200 {
		limit = 50
	}
	d := bson.D{e("owner", owner)}
	if setID != "" {
		d = append(d, e("set_id", setID))
	}
	cur, err := m.attempts.Find(ctx, d, options.Find().SetSort(bson.D{e("started_at", -1)}).SetLimit(int64(limit)))
	if err != nil {
		return nil, err
	}
	out := []Attempt{}
	return out, cur.All(ctx, &out)
}

// ---- curriculum.QuestionRefs ---------------------------------------------------------------------------------------

func field(kind curriculum.Kind) string {
	switch kind {
	case curriculum.KindClass:
		return "class_id"
	case curriculum.KindSubject:
		return "subject_id"
	case curriculum.KindChapter:
		return "chapter_id"
	}
	return "topic_id"
}

func (m *Mongo) CountsBy(ctx context.Context, owner string, kind curriculum.Kind) (map[string]int, error) {
	f := field(kind)
	cur, err := m.qs.Aggregate(ctx, mongo.Pipeline{
		{e("$match", bson.D{e("owner", owner), e(f, bson.D{e("$ne", "")})})},
		{e("$group", bson.D{e("_id", "$"+f), e("n", bson.D{e("$sum", 1)})})},
	})
	if err != nil {
		return nil, err
	}
	var rows []struct {
		ID string `bson:"_id"`
		N  int    `bson:"n"`
	}
	if err := cur.All(ctx, &rows); err != nil {
		return nil, err
	}
	out := make(map[string]int, len(rows))
	for _, r := range rows {
		out[r.ID] = r.N
	}
	return out, nil
}

func (m *Mongo) CountIn(ctx context.Context, owner string, kind curriculum.Kind, id string) (int, error) {
	n, err := m.qs.CountDocuments(ctx, bson.D{e("owner", owner), e(field(kind), id)})
	return int(n), err
}

func (m *Mongo) Reassign(ctx context.Context, owner string, kind curriculum.Kind, id string, anc curriculum.Ancestors) error {
	set := bson.D{e("class_id", anc.ClassID), e("updated_at", time.Now().UTC())}
	if kind != curriculum.KindClass {
		if anc.SubjectID != "" {
			set = append(set, e("subject_id", anc.SubjectID))
		}
		if anc.ChapterID != "" {
			set = append(set, e("chapter_id", anc.ChapterID))
		}
	}
	if _, err := m.qs.UpdateMany(ctx, bson.D{e("owner", owner), e(field(kind), id)}, bson.D{e("$set", set)}); err != nil {
		return err
	}
	if kind != curriculum.KindClass {
		if _, err := m.sets.UpdateMany(ctx, bson.D{e("owner", owner), e(field(kind), id)}, bson.D{e("$set", set)}); err != nil {
			return err
		}
	}
	return nil
}
