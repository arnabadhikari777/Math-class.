package questionbank

import (
	"context"
	"errors"
	"fmt"
	"regexp"
	"strings"

	"go.mongodb.org/mongo-driver/v2/bson"
	"go.mongodb.org/mongo-driver/v2/mongo"
	"go.mongodb.org/mongo-driver/v2/mongo/options"
)

// Mongo stores the bank in the same hybrid_* database as the jobs (collections hqm_question_sets / hqm_questions).
type Mongo struct {
	db   *mongo.Database
	sets *mongo.Collection
	qs   *mongo.Collection
}

// NewMongo creates the collections and indexes (idempotent). The unique index on (owner, content_key) is the duplicate protection.
func NewMongo(ctx context.Context, db *mongo.Database) (*Mongo, error) {
	m := &Mongo{db: db, sets: db.Collection(CollectionSets), qs: db.Collection(CollectionQuestions)}
	idx := []struct {
		c *mongo.Collection
		i mongo.IndexModel
	}{
		{m.sets, mongo.IndexModel{Keys: bson.D{{Key: "owner", Value: 1}, {Key: "created_at", Value: -1}}}},
		{m.sets, mongo.IndexModel{Keys: bson.D{{Key: "job_id", Value: 1}}}},
		{m.qs, mongo.IndexModel{Keys: bson.D{{Key: "owner", Value: 1}, {Key: "content_key", Value: 1}}, Options: options.Index().SetUnique(true).SetPartialFilterExpression(bson.D{{Key: "content_key", Value: bson.D{{Key: "$type", Value: "string"}}}})}},
		{m.qs, mongo.IndexModel{Keys: bson.D{{Key: "owner", Value: 1}, {Key: "set_id", Value: 1}, {Key: "created_at", Value: -1}}}},
		{m.qs, mongo.IndexModel{Keys: bson.D{{Key: "owner", Value: 1}, {Key: "validation_status", Value: 1}}}},
		{m.qs, mongo.IndexModel{Keys: bson.D{{Key: "owner", Value: 1}, {Key: "requires_image", Value: 1}}}},
		{m.qs, mongo.IndexModel{Keys: bson.D{{Key: "owner", Value: 1}, {Key: "topic", Value: 1}}}},
	}
	for _, x := range idx { // one command per index: simpler for MongoDB-compatible servers too
		if _, err := x.c.Indexes().CreateOne(ctx, x.i); err != nil {
			return nil, fmt.Errorf("create question indexes: %w", err)
		}
	}
	return m, nil
}

func (m *Mongo) Ping(ctx context.Context) error { return m.db.Client().Ping(ctx, nil) }

func (m *Mongo) CreateSet(ctx context.Context, s Set) error {
	_, err := m.sets.InsertOne(ctx, s)
	return err
}

func (m *Mongo) GetSet(ctx context.Context, owner, id string) (Set, error) {
	var s Set
	err := m.sets.FindOne(ctx, bson.D{{Key: "_id", Value: id}, {Key: "owner", Value: owner}}).Decode(&s)
	if errors.Is(err, mongo.ErrNoDocuments) {
		return s, ErrNotFound
	}
	return s, err
}

func (m *Mongo) ListSets(ctx context.Context, owner string, limit int) ([]Set, error) {
	if limit <= 0 || limit > 200 {
		limit = 200
	}
	cur, err := m.sets.Find(ctx, bson.D{{Key: "owner", Value: owner}}, options.Find().SetSort(bson.D{{Key: "created_at", Value: -1}}).SetLimit(int64(limit)))
	if err != nil {
		return nil, err
	}
	var out []Set
	return out, cur.All(ctx, &out)
}

func (m *Mongo) UpdateSet(ctx context.Context, owner, id string, name *string, counts *Counts, status *string, ev *Event) error {
	set := bson.D{{Key: "updated_at", Value: nowUTC()}}
	if name != nil {
		set = append(set, bson.E{Key: "name", Value: *name})
	}
	if counts != nil {
		set = append(set, bson.E{Key: "counts", Value: *counts})
	}
	if status != nil {
		set = append(set, bson.E{Key: "status", Value: *status})
	}
	upd := bson.D{{Key: "$set", Value: set}}
	if ev != nil {
		upd = append(upd, bson.E{Key: "$push", Value: bson.D{{Key: "history", Value: bson.D{{Key: "$each", Value: bson.A{*ev}}, {Key: "$slice", Value: -100}}}}})
	}
	res, err := m.sets.UpdateOne(ctx, bson.D{{Key: "_id", Value: id}, {Key: "owner", Value: owner}}, upd)
	if err != nil {
		return err
	}
	if res.MatchedCount == 0 {
		return ErrNotFound
	}
	return nil
}

func (m *Mongo) SetChunks(ctx context.Context, owner, id string, chunks []ChunkRecord) error {
	res, err := m.sets.UpdateOne(ctx, bson.D{{Key: "_id", Value: id}, {Key: "owner", Value: owner}},
		bson.D{{Key: "$set", Value: bson.D{{Key: "chunks", Value: chunks}, {Key: "updated_at", Value: nowUTC()}}}})
	if err != nil {
		return err
	}
	if res.MatchedCount == 0 {
		return ErrNotFound
	}
	return nil
}

func (m *Mongo) DeleteSet(ctx context.Context, owner, id string) (int, error) {
	res, err := m.sets.DeleteOne(ctx, bson.D{{Key: "_id", Value: id}, {Key: "owner", Value: owner}})
	if err != nil {
		return 0, err
	}
	if res.DeletedCount == 0 {
		return 0, ErrNotFound
	}
	del, err := m.qs.DeleteMany(ctx, bson.D{{Key: "set_id", Value: id}, {Key: "owner", Value: owner}})
	if err != nil {
		return 0, err
	}
	return int(del.DeletedCount), nil
}

func isDup(err error) bool {
	var we mongo.WriteException
	if errors.As(err, &we) {
		for _, e := range we.WriteErrors {
			if e.Code == 11000 {
				return true
			}
		}
	}
	var bwe mongo.BulkWriteException
	if errors.As(err, &bwe) {
		for _, e := range bwe.WriteErrors {
			if e.Code != 11000 {
				return false
			}
		}
		return len(bwe.WriteErrors) > 0
	}
	return mongo.IsDuplicateKeyError(err)
}

// InsertQuestions inserts one by one: a duplicate (unique index) is skipped and reported, any other error stops the batch.
func (m *Mongo) InsertQuestions(ctx context.Context, qs []Question) (int, []string, error) {
	n := 0
	var dups []string
	for _, q := range qs {
		if _, err := m.qs.InsertOne(ctx, q); err != nil {
			if isDup(err) {
				dups = append(dups, q.ID)
				continue
			}
			return n, dups, err
		}
		n++
	}
	return n, dups, nil
}

// AddSeen uses $addToSet with a subdocument that has no timestamp, so repeating the same job/file/page never adds a second entry.
func (m *Mongo) AddSeen(ctx context.Context, owner, contentKey string, sn Seen) error {
	_, err := m.qs.UpdateOne(ctx, bson.D{{Key: "owner", Value: owner}, {Key: "content_key", Value: contentKey}},
		bson.D{{Key: "$addToSet", Value: bson.D{{Key: "also_found_in", Value: sn}}}})
	return err
}

func (m *Mongo) GetQuestion(ctx context.Context, owner, id string) (Question, error) {
	var q Question
	err := m.qs.FindOne(ctx, bson.D{{Key: "_id", Value: id}, {Key: "owner", Value: owner}}).Decode(&q)
	if errors.Is(err, mongo.ErrNoDocuments) {
		return q, ErrNotFound
	}
	return q, err
}

func (m *Mongo) GetQuestions(ctx context.Context, owner string, ids []string) ([]Question, error) {
	cur, err := m.qs.Find(ctx, bson.D{{Key: "_id", Value: bson.D{{Key: "$in", Value: ids}}}, {Key: "owner", Value: owner}})
	if err != nil {
		return nil, err
	}
	var out []Question
	return out, cur.All(ctx, &out)
}

func filterDoc(owner string, f Filter) bson.D {
	d := bson.D{{Key: "owner", Value: owner}}
	add := func(k string, v any) { d = append(d, bson.E{Key: k, Value: v}) }
	if f.SetID != "" {
		add("set_id", f.SetID)
	}
	if f.JobID != "" {
		add("job_id", f.JobID)
	}
	if f.Status != "" {
		add("validation_status", f.Status)
	}
	if f.RequiresImage != nil {
		add("requires_image", *f.RequiresImage)
	}
	if f.Saved != nil {
		add("saved", *f.Saved)
	}
	if f.HasImage != nil {
		if *f.HasImage {
			add("teacher_image", bson.D{{Key: "$ne", Value: nil}})
		} else {
			add("teacher_image", nil)
		}
	}
	ci := func(v string) bson.D {
		return bson.D{{Key: "$regex", Value: "^" + regexp.QuoteMeta(v) + "$"}, {Key: "$options", Value: "i"}}
	}
	if f.Subject != "" {
		add("subject", ci(f.Subject))
	}
	if f.Topic != "" {
		add("topic", ci(f.Topic))
	}
	if f.Difficulty != "" {
		add("difficulty", f.Difficulty)
	}
	if f.Language != "" {
		add("language", f.Language)
	}
	if q := strings.TrimSpace(f.Q); q != "" {
		rx := bson.D{{Key: "$regex", Value: regexp.QuoteMeta(q)}, {Key: "$options", Value: "i"}}
		d = append(d, bson.E{Key: "$or", Value: bson.A{
			bson.D{{Key: "question_text", Value: rx}}, bson.D{{Key: "topic", Value: rx}}, bson.D{{Key: "subject", Value: rx}},
			bson.D{{Key: "options.A", Value: rx}}, bson.D{{Key: "options.B", Value: rx}}, bson.D{{Key: "options.C", Value: rx}}, bson.D{{Key: "options.D", Value: rx}},
		}})
	}
	return d
}

func (m *Mongo) ListQuestions(ctx context.Context, owner string, f Filter) ([]Question, int, error) {
	fd := filterDoc(owner, f)
	total, err := m.qs.CountDocuments(ctx, fd)
	if err != nil {
		return nil, 0, err
	}
	limit := f.Limit
	if limit <= 0 || limit > 500 {
		limit = 500
	}
	cur, err := m.qs.Find(ctx, fd, options.Find().SetSort(bson.D{{Key: "created_at", Value: -1}, {Key: "_id", Value: 1}}).SetSkip(int64(f.Skip)).SetLimit(int64(limit)))
	if err != nil {
		return nil, 0, err
	}
	var out []Question
	return out, int(total), cur.All(ctx, &out)
}

func (m *Mongo) ReplaceQuestion(ctx context.Context, q Question) error {
	res, err := m.qs.ReplaceOne(ctx, bson.D{{Key: "_id", Value: q.ID}, {Key: "owner", Value: q.Owner}, {Key: "version", Value: q.Version - 1}}, q)
	if err != nil {
		if isDup(err) {
			return ErrDuplicate
		}
		return err
	}
	if res.MatchedCount == 0 {
		if _, gerr := m.GetQuestion(ctx, q.Owner, q.ID); errors.Is(gerr, ErrNotFound) {
			return ErrNotFound
		}
		return ErrConflict
	}
	return nil
}

func (m *Mongo) DeleteQuestions(ctx context.Context, owner string, ids []string) (int, error) {
	res, err := m.qs.DeleteMany(ctx, bson.D{{Key: "_id", Value: bson.D{{Key: "$in", Value: ids}}}, {Key: "owner", Value: owner}})
	if err != nil {
		return 0, err
	}
	return int(res.DeletedCount), nil
}
