package jobs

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

	"hybridquestionmaker/orchestrator/internal/contract"
)

const (
	CollectionJobs = "hqm_jobs"
	CollectionMeta = "hqm_meta"
	collPrefix     = "hqm_"
)

var dbNameRe = regexp.MustCompile(`^hybrid[A-Za-z0-9_-]{0,50}$`)

// Mongo persists jobs in the dedicated hybrid_* database (collection hqm_jobs), using the official Go driver.
type Mongo struct {
	client *mongo.Client
	db     *mongo.Database
	coll   *mongo.Collection
}

// ConnectMongo connects, enforces the isolation rules shared with the Flask backend (database name starts with
// "hybrid"; refuses a database that already holds other applications' collections) and creates collection/indexes.
func ConnectMongo(ctx context.Context, uri, dbName string, timeout time.Duration, allowNonEmpty bool) (*Mongo, error) {
	if !dbNameRe.MatchString(dbName) {
		return nil, errors.New("database name must start with 'hybrid' (a database dedicated to this project)")
	}
	opts := options.Client().ApplyURI(uri).SetServerSelectionTimeout(timeout).SetConnectTimeout(timeout).SetAppName("hybrid-question-maker-go")
	client, err := mongo.Connect(opts)
	if err != nil {
		return nil, fmt.Errorf("mongodb connect: %w", sanitize(err, uri))
	}
	db := client.Database(dbName)
	m := &Mongo{client: client, db: db, coll: db.Collection(CollectionJobs)}
	if err := m.init(ctx, allowNonEmpty); err != nil {
		_ = client.Disconnect(context.Background())
		return nil, err
	}
	return m, nil
}

// ValidateURI checks the connection string without touching the network, so a typo is reported at once instead of
// after several connection retries. The returned message never contains the URI (it holds the password).
func ValidateURI(uri string) error {
	// mongodb+srv:// would make the driver do a DNS lookup while parsing; a DNS hiccup is not a typo, so the syntax
	// (user info, host, options) is checked on the plain mongodb:// form and the real lookup happens when connecting.
	plain := strings.Replace(uri, "mongodb+srv://", "mongodb://", 1)
	if err := options.Client().ApplyURI(plain).Validate(); err != nil {
		return fmt.Errorf("HYBRID_MONGODB_URI is not a valid MongoDB connection string: %w", sanitize(sanitize(err, uri), plain))
	}
	return nil
}

// sanitize removes the connection string (which holds credentials) from driver errors.
func sanitize(err error, uri string) error {
	msg := err.Error()
	if uri != "" {
		msg = strings.ReplaceAll(msg, uri, "<mongodb-uri>")
	}
	return errors.New(msg)
}

func (m *Mongo) init(ctx context.Context, allowNonEmpty bool) error {
	names, err := m.db.ListCollectionNames(ctx, bson.D{})
	if err != nil {
		return fmt.Errorf("mongodb unavailable: %w", err)
	}
	have := map[string]bool{}
	var foreign []string
	for _, n := range names {
		have[n] = true
		if !strings.HasPrefix(n, collPrefix) && !strings.HasPrefix(n, "system.") {
			foreign = append(foreign, n)
		}
	}
	if len(foreign) > 0 && !have[CollectionMeta] && !allowNonEmpty {
		return fmt.Errorf("database %q already contains %d collection(s) that do not belong to Hybrid Question Maker; use a dedicated database", m.db.Name(), len(foreign))
	}
	if !have[CollectionJobs] {
		if err := m.db.CreateCollection(ctx, CollectionJobs); err != nil {
			var ce mongo.CommandError
			if !(errors.As(err, &ce) && ce.Code == 48) { // 48 = NamespaceExists (race with another instance)
				return fmt.Errorf("create %s: %w", CollectionJobs, err)
			}
		}
	}
	idx := []mongo.IndexModel{
		{Keys: bson.D{{Key: "owner", Value: 1}, {Key: "created_at", Value: -1}}},
		{Keys: bson.D{{Key: "status", Value: 1}, {Key: "updated_at", Value: 1}}},
	}
	for _, model := range idx { // one command per index: simpler for MongoDB-compatible servers too
		if _, err := m.coll.Indexes().CreateOne(ctx, model); err != nil {
			return fmt.Errorf("create indexes: %w", err)
		}
	}
	// same bookkeeping document as the Flask backend (idempotent)
	_, err = m.db.Collection(CollectionMeta).UpdateOne(ctx, bson.D{{Key: "_id", Value: "schema"}},
		bson.D{{Key: "$setOnInsert", Value: bson.D{{Key: "schema_version", Value: 1}, {Key: "created_at", Value: time.Now().UTC()}}},
			{Key: "$set", Value: bson.D{{Key: "last_checked_at", Value: time.Now().UTC()}}}}, options.UpdateOne().SetUpsert(true))
	return err
}

// Database exposes the dedicated database so the question bank and sign-in nonces live next to the jobs.
func (m *Mongo) Database() *mongo.Database { return m.db }

func (m *Mongo) Close(ctx context.Context) error { return m.client.Disconnect(ctx) }
func (m *Mongo) Ping(ctx context.Context) error  { return m.client.Ping(ctx, nil) }

func (m *Mongo) Create(ctx context.Context, j Job) (Job, error) {
	if j.JobID == "" {
		j.JobID = contract.NewID("job-")
	}
	if j.CreatedAt == "" {
		j.CreatedAt, j.UpdatedAt = Now(), Now()
	}
	if j.Status == "" {
		j.Status = Queued
	}
	if _, err := m.coll.InsertOne(ctx, j); err != nil {
		return Job{}, err
	}
	return j, nil
}

func (m *Mongo) Get(ctx context.Context, id string) (Job, error) {
	var j Job
	err := m.coll.FindOne(ctx, bson.D{{Key: "_id", Value: id}}).Decode(&j)
	if errors.Is(err, mongo.ErrNoDocuments) {
		return Job{}, ErrNotFound
	}
	return j, err
}

func (m *Mongo) Transition(ctx context.Context, id string, to Status, jobErr *contract.Error) (Job, error) {
	from := AllowedFrom(to)
	fromAny := make([]any, len(from))
	for i, f := range from {
		fromAny[i] = string(f)
	}
	set := bson.D{{Key: "status", Value: string(to)}, {Key: "updated_at", Value: Now()}}
	if jobErr != nil {
		set = append(set, bson.E{Key: "error", Value: jobErr})
	} else {
		set = append(set, bson.E{Key: "error", Value: nil})
	}
	upd := bson.D{{Key: "$set", Value: set}}
	if to == Running {
		upd = append(upd, bson.E{Key: "$inc", Value: bson.D{{Key: "attempts", Value: 1}}})
	}
	// atomic single-document update guarded by the allowed source statuses: only one of several racing callers can win
	res, err := m.coll.UpdateOne(ctx, bson.D{{Key: "_id", Value: id}, {Key: "status", Value: bson.D{{Key: "$in", Value: fromAny}}}}, upd)
	if err != nil {
		return Job{}, err
	}
	cur, gerr := m.Get(ctx, id)
	if gerr != nil {
		return Job{}, gerr
	}
	if res.MatchedCount == 0 {
		return cur, fmt.Errorf("%w: %s -> %s", ErrIllegalTransition, cur.Status, to)
	}
	return cur, nil
}

func (m *Mongo) Update(ctx context.Context, id string, u Update) error {
	set := bson.D{{Key: "updated_at", Value: Now()}}
	if u.Progress != nil {
		set = append(set, bson.E{Key: "progress", Value: u.Progress})
	}
	if u.OutputRefs != nil {
		set = append(set, bson.E{Key: "output_refs", Value: *u.OutputRefs})
	}
	if u.Result != nil {
		set = append(set, bson.E{Key: "result", Value: u.Result})
	}
	if u.ResultPath != nil {
		set = append(set, bson.E{Key: "result_path", Value: *u.ResultPath})
	}
	if u.Warnings != nil {
		set = append(set, bson.E{Key: "warnings", Value: *u.Warnings})
	}
	res, err := m.coll.UpdateOne(ctx, bson.D{{Key: "_id", Value: id}}, bson.D{{Key: "$set", Value: set}})
	if err == nil && res.MatchedCount == 0 {
		return ErrNotFound
	}
	return err
}

func (m *Mongo) RequestCancel(ctx context.Context, id string) (Job, error) {
	terminal := []any{string(Succeeded), string(Failed), string(Cancelled)}
	var j Job
	err := m.coll.FindOneAndUpdate(ctx, bson.D{{Key: "_id", Value: id}, {Key: "status", Value: bson.D{{Key: "$nin", Value: terminal}}}},
		bson.D{{Key: "$set", Value: bson.D{{Key: "cancel_requested", Value: true}, {Key: "updated_at", Value: Now()}}}},
		options.FindOneAndUpdate().SetReturnDocument(options.After)).Decode(&j)
	if errors.Is(err, mongo.ErrNoDocuments) {
		return m.Get(ctx, id) // unknown (ErrNotFound) or already terminal (returned unchanged)
	}
	return j, err
}

func (m *Mongo) List(ctx context.Context, owner string, all bool, limit int) ([]Job, error) {
	filter := bson.D{}
	if !all {
		filter = bson.D{{Key: "owner", Value: owner}}
	}
	if limit <= 0 || limit > 200 {
		limit = 50
	}
	cur, err := m.coll.Find(ctx, filter, options.Find().SetSort(bson.D{{Key: "created_at", Value: -1}, {Key: "_id", Value: -1}}).SetLimit(int64(limit)))
	if err != nil {
		return nil, err
	}
	var out []Job
	return out, cur.All(ctx, &out)
}

func (m *Mongo) FailInterrupted(ctx context.Context, staleBefore string) (int, error) {
	res, err := m.coll.UpdateMany(ctx, bson.D{{Key: "status", Value: bson.D{{Key: "$in", Value: bson.A{string(Queued), string(Running), string(Retrying)}}}},
		{Key: "updated_at", Value: bson.D{{Key: "$lt", Value: staleBefore}}}},
		bson.D{{Key: "$set", Value: bson.D{{Key: "status", Value: string(Failed)}, {Key: "updated_at", Value: Now()},
			{Key: "error", Value: contract.Error{Code: "interrupted", Message: "The service restarted while this job was running", Retryable: true}}}}})
	if err != nil {
		return 0, err
	}
	return int(res.ModifiedCount), nil
}

func (m *Mongo) Expired(ctx context.Context, cutoff string, limit int) ([]Job, error) {
	cur, err := m.coll.Find(ctx, bson.D{{Key: "status", Value: bson.D{{Key: "$in", Value: bson.A{string(Succeeded), string(Failed), string(Cancelled)}}}},
		{Key: "updated_at", Value: bson.D{{Key: "$lt", Value: cutoff}}}}, options.Find().SetLimit(int64(limit)))
	if err != nil {
		return nil, err
	}
	var out []Job
	return out, cur.All(ctx, &out)
}

var _ Store = (*Mongo)(nil)
var _ Store = (*Memory)(nil)
