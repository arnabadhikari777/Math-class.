// Package database is the MongoDB access layer. It connects with the EXISTING settings (HYBRID_MONGODB_URI,
// HYBRID_DATABASE_NAME), initialises only what HQM owns, and never drops or rewrites anything.
//
// Safety rules enforced here (and by tests/safety_test.go, which scans the source):
//   - no Drop / DropDatabase / DropIndexes call anywhere in production code;
//   - collections and indexes are only created when missing, with exactly the definitions that already exist;
//   - HQM coexists with other applications in the same MongoDB database: only HQM-owned collections
//     (the hqm_* names below) are created or inspected for initialisation; foreign collections are ignored.
package database

import (
	"context"
	"errors"
	"fmt"
	"regexp"
	"sort"
	"strings"
	"time"

	"go.mongodb.org/mongo-driver/v2/bson"
	"go.mongodb.org/mongo-driver/v2/mongo"
	"go.mongodb.org/mongo-driver/v2/mongo/options"
)

// Collection names. All existing; none is renamed.
const (
	CollMeta      = "hqm_meta"
	CollNonces    = "hqm_sso_nonces"
	CollSets      = "hqm_question_sets"
	CollQuestions = "hqm_questions"
	CollJobs      = "hqm_jobs" // written by the cancelled Phase 2-4 pipeline; kept untouched, never created or modified here
	// Phase 2 collections (HQM-owned; the legacy hqm_questions / hqm_question_sets above are left exactly as they were)
	CollCategories = "hqm_categories"
	CollGenQ       = "hqm_gen_questions"
	CollGenSets    = "hqm_gen_sets"
	CollGenJobs    = "hqm_gen_jobs"
	CollAttempts   = "hqm_test_attempts"
	Prefix         = "hqm_"
	SchemaVersion  = 1
)

// OwnedCollections are created (if missing) by safe initialisation.
var OwnedCollections = []string{CollMeta, CollNonces, CollSets, CollQuestions, CollCategories, CollGenQ, CollGenSets, CollGenJobs, CollAttempts}

// dbNameRe validates a MongoDB database name using legitimate MongoDB/Atlas naming rules
// (1–63 characters, letters/digits/underscore/plus/hyphen). There is NO project-specific
// "hybrid" prefix requirement: HQM may share an existing Atlas database with other apps.
var dbNameRe = regexp.MustCompile(`^[A-Za-z0-9_+\-][A-Za-z0-9_+\-]{0,62}$`)

// ValidateDatabaseName returns an error if name is not a legitimate MongoDB database name.
func ValidateDatabaseName(name string) error {
	name = strings.TrimSpace(name)
	if name == "" {
		return errors.New("database name is empty")
	}
	if len(name) > 63 {
		return errors.New("database name is longer than 63 characters")
	}
	if strings.HasPrefix(strings.ToLower(name), "system.") {
		return errors.New("database name must not start with 'system.'")
	}
	if strings.ContainsAny(name, `/\."$ `) || strings.ContainsRune(name, 0) {
		return errors.New("database name contains forbidden characters")
	}
	if !dbNameRe.MatchString(name) {
		return errors.New("database name must use only letters, digits, underscore, plus and hyphen")
	}
	return nil
}

type DB struct {
	client *mongo.Client
	db     *mongo.Database
}

// ValidateURI checks the connection string without touching the network. The message never contains the URI.
func ValidateURI(uri string) error {
	plain := strings.Replace(uri, "mongodb+srv://", "mongodb://", 1)
	if err := options.Client().ApplyURI(plain).Validate(); err != nil {
		return fmt.Errorf("HYBRID_MONGODB_URI is not a valid MongoDB connection string: %w", Sanitize(Sanitize(err, uri), plain))
	}
	return nil
}

// Sanitize removes the connection string (which holds credentials) from driver errors.
func Sanitize(err error, uri string) error {
	msg := err.Error()
	if uri != "" {
		msg = strings.ReplaceAll(msg, uri, "<mongodb-uri>")
	}
	return errors.New(msg)
}

// Connect opens the connection and verifies it with a ping. It does not create or change anything.
func Connect(ctx context.Context, uri, dbName string, timeout time.Duration) (*DB, error) {
	if err := ValidateDatabaseName(dbName); err != nil {
		return nil, fmt.Errorf("invalid HYBRID_DATABASE_NAME: %w", err)
	}
	opts := options.Client().ApplyURI(uri).SetServerSelectionTimeout(timeout).SetConnectTimeout(timeout).SetAppName("hybrid-question-maker-go")
	client, err := mongo.Connect(opts)
	if err != nil {
		return nil, fmt.Errorf("mongodb connect: %w", Sanitize(err, uri))
	}
	pctx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()
	if err := client.Ping(pctx, nil); err != nil {
		_ = client.Disconnect(context.Background())
		return nil, fmt.Errorf("mongodb unavailable: %w", Sanitize(err, uri))
	}
	return &DB{client: client, db: client.Database(dbName)}, nil
}

func (d *DB) Name() string                    { return d.db.Name() }
func (d *DB) Database() *mongo.Database       { return d.db }
func (d *DB) Ping(ctx context.Context) error  { return d.client.Ping(ctx, nil) }
func (d *DB) Close(ctx context.Context) error { return d.client.Disconnect(ctx) }

// CollectionInfo describes one existing collection (read-only inventory).
type CollectionInfo struct {
	Name      string   `json:"name"`
	Owned     bool     `json:"owned_by_hqm"`
	Documents int64    `json:"documents"`
	Indexes   []string `json:"indexes"`
}

// Inventory is what Phase 1 reports about the database; it only reads.
type Inventory struct {
	Database      string           `json:"database"`
	Collections   []CollectionInfo `json:"collections"`
	ForeignCount  int              `json:"foreign_collections"`
	MetaPresent   bool             `json:"meta_present"`
	SchemaVersion *int32           `json:"schema_version,omitempty"`
}

// Inventory lists collections. For HQM-owned collections it reports estimated document counts and
// index names. For foreign (non-hqm_*) collections it reports only the name — never document
// counts or indexes — so other applications' data is not inspected.
func (d *DB) Inventory(ctx context.Context) (Inventory, error) {
	inv := Inventory{Database: d.db.Name()}
	names, err := d.db.ListCollectionNames(ctx, bson.D{})
	if err != nil {
		return inv, fmt.Errorf("mongodb unavailable: %w", err)
	}
	sort.Strings(names)
	for _, n := range names {
		if strings.HasPrefix(n, "system.") {
			continue
		}
		ci := CollectionInfo{Name: n, Owned: strings.HasPrefix(n, Prefix)}
		if !ci.Owned {
			inv.ForeignCount++
			// Metadata only: do not count documents or list indexes of foreign collections.
			inv.Collections = append(inv.Collections, ci)
			continue
		}
		if cnt, err := d.db.Collection(n).EstimatedDocumentCount(ctx); err == nil {
			ci.Documents = cnt
		}
		if cur, err := d.db.Collection(n).Indexes().List(ctx); err == nil {
			var specs []bson.M
			if cur.All(ctx, &specs) == nil {
				for _, s := range specs {
					if nm, ok := s["name"].(string); ok {
						ci.Indexes = append(ci.Indexes, nm)
					}
				}
			}
		}
		sort.Strings(ci.Indexes)
		if n == CollMeta {
			inv.MetaPresent = true
		}
		inv.Collections = append(inv.Collections, ci)
	}
	if inv.MetaPresent {
		var doc struct {
			V int32 `bson:"schema_version"`
		}
		if err := d.db.Collection(CollMeta).FindOne(ctx, bson.D{{Key: "_id", Value: "schema"}}).Decode(&doc); err == nil {
			v := doc.V
			inv.SchemaVersion = &v
		}
	}
	return inv, nil
}

// InitReport says what safe initialisation did.
type InitReport struct {
	CreatedCollections []string `json:"created_collections"`
	ExistingKept       []string `json:"existing_collections_kept"`
}

// SafeInit creates the collections HQM owns if they are missing and records the schema marker. It is idempotent and
// non-destructive: nothing is dropped, emptied or modified except the single hqm_meta "schema" bookkeeping document
// (upsert). hqm_jobs is deliberately NOT created or touched.
//
// Shared-database behaviour (Phase 1.1):
//   - Foreign collections (no hqm_ prefix) never block initialisation.
//   - Only OwnedCollections are examined for presence / creation.
//   - Existing HQM collections and their data are preserved.
//   - The allowNonEmpty parameter is retained for backward compatibility but is ignored:
//     shared databases are always accepted. HYBRID_DB_ALLOW_NONEMPTY is no longer required.
func (d *DB) SafeInit(ctx context.Context, allowNonEmpty bool) (InitReport, error) {
	_ = allowNonEmpty // retained for API compatibility; shared DBs are always allowed
	var rep InitReport
	names, err := d.db.ListCollectionNames(ctx, bson.D{})
	if err != nil {
		return rep, fmt.Errorf("mongodb unavailable: %w", err)
	}
	have := map[string]bool{}
	for _, n := range names {
		have[n] = true
	}
	// Initialise only HQM-owned collections. Foreign collections are ignored completely.
	for _, c := range OwnedCollections {
		if have[c] {
			rep.ExistingKept = append(rep.ExistingKept, c)
			continue
		}
		if err := d.db.CreateCollection(ctx, c); err != nil {
			var ce mongo.CommandError
			if !(errors.As(err, &ce) && ce.Code == 48) { // 48 = NamespaceExists (another instance was faster)
				return rep, fmt.Errorf("create %s: %w", c, err)
			}
		}
		rep.CreatedCollections = append(rep.CreatedCollections, c)
	}
	now := time.Now().UTC()
	_, err = d.db.Collection(CollMeta).UpdateOne(ctx, bson.D{{Key: "_id", Value: "schema"}},
		bson.D{{Key: "$setOnInsert", Value: bson.D{{Key: "schema_version", Value: SchemaVersion}, {Key: "created_at", Value: now}}},
			{Key: "$set", Value: bson.D{{Key: "last_checked_at", Value: now}}}}, options.UpdateOne().SetUpsert(true))
	return rep, err
}
