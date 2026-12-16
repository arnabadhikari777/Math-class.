package curriculum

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

// Mongo stores categories in the HQM-owned collection hqm_categories.
type Mongo struct{ c *mongo.Collection }

// NewMongo creates the collection indexes (idempotent). The unique index on (owner, kind, parent_id, name_key) is what
// prevents duplicate categories, even when two requests race.
func NewMongo(ctx context.Context, db *mongo.Database) (*Mongo, error) {
	m := &Mongo{c: db.Collection(CollectionName)}
	for _, ix := range []mongo.IndexModel{
		{Keys: bson.D{{Key: "owner", Value: 1}, {Key: "kind", Value: 1}, {Key: "parent_id", Value: 1}, {Key: "name_key", Value: 1}}, Options: options.Index().SetUnique(true).SetName("uq_owner_kind_parent_name")},
		{Keys: bson.D{{Key: "owner", Value: 1}, {Key: "class_id", Value: 1}, {Key: "subject_id", Value: 1}, {Key: "chapter_id", Value: 1}}, Options: options.Index().SetName("ix_owner_ancestors")},
		{Keys: bson.D{{Key: "owner", Value: 1}, {Key: "kind", Value: 1}, {Key: "status", Value: 1}}, Options: options.Index().SetName("ix_owner_kind_status")},
	} {
		if _, err := m.c.Indexes().CreateOne(ctx, ix); err != nil {
			return nil, fmt.Errorf("create category indexes: %w", err)
		}
	}
	return m, nil
}

func isDup(err error) bool { return mongo.IsDuplicateKeyError(err) }

func (m *Mongo) Insert(ctx context.Context, c Category) error {
	if _, err := m.c.InsertOne(ctx, c); err != nil {
		if isDup(err) {
			return ErrDuplicate
		}
		return err
	}
	return nil
}

func (m *Mongo) Get(ctx context.Context, owner, id string) (Category, error) {
	var c Category
	err := m.c.FindOne(ctx, bson.D{{Key: "_id", Value: id}, {Key: "owner", Value: owner}}).Decode(&c)
	if errors.Is(err, mongo.ErrNoDocuments) {
		return c, ErrNotFound
	}
	return c, err
}

func filterDoc(owner string, f Filter) bson.D {
	d := bson.D{{Key: "owner", Value: owner}}
	add := func(k string, v any) { d = append(d, bson.E{Key: k, Value: v}) }
	if f.Kind != "" {
		add("kind", string(f.Kind))
	}
	if f.ParentID != "" {
		add("parent_id", f.ParentID)
	}
	if f.ClassID != "" {
		add("class_id", f.ClassID)
	}
	if f.SubjectID != "" {
		add("subject_id", f.SubjectID)
	}
	if f.ChapterID != "" {
		add("chapter_id", f.ChapterID)
	}
	if !f.IncludeArchived {
		add("status", bson.D{{Key: "$ne", Value: StatusArchived}})
	}
	if q := strings.TrimSpace(f.Q); q != "" {
		add("name", bson.D{{Key: "$regex", Value: regexp.QuoteMeta(q)}, {Key: "$options", Value: "i"}})
	}
	return d
}

func (m *Mongo) List(ctx context.Context, owner string, f Filter) ([]Category, error) {
	cur, err := m.c.Find(ctx, filterDoc(owner, f), options.Find().SetLimit(20000))
	if err != nil {
		return nil, err
	}
	var out []Category
	if err := cur.All(ctx, &out); err != nil {
		return nil, err
	}
	sortCategories(out)
	return out, nil
}

func (m *Mongo) Update(ctx context.Context, c Category) error {
	res, err := m.c.ReplaceOne(ctx, bson.D{{Key: "_id", Value: c.ID}, {Key: "owner", Value: c.Owner}, {Key: "version", Value: c.Version - 1}}, c)
	if err != nil {
		if isDup(err) {
			return ErrDuplicate
		}
		return err
	}
	if res.MatchedCount == 0 {
		if _, gerr := m.Get(ctx, c.Owner, c.ID); errors.Is(gerr, ErrNotFound) {
			return ErrNotFound
		}
		return ErrConflict
	}
	return nil
}

func (m *Mongo) Delete(ctx context.Context, owner, id string) error {
	res, err := m.c.DeleteOne(ctx, bson.D{{Key: "_id", Value: id}, {Key: "owner", Value: owner}})
	if err != nil {
		return err
	}
	if res.DeletedCount == 0 {
		return ErrNotFound
	}
	return nil
}
