// Package db opens the (single, reused) MongoDB client and creates the Go-owned indexes.
package db

import (
	"context"
	"log"
	"sync"
	"time"

	"github.com/arnab-math-class/chat-status-engine/go-engine/config"
	"go.mongodb.org/mongo-driver/bson"
	"go.mongodb.org/mongo-driver/mongo"
	"go.mongodb.org/mongo-driver/mongo/options"
)

var (
	mu      sync.Mutex
	client  *mongo.Client
	indexed bool
)

// Client returns the cached client. A failed connect is NOT cached, so a short Atlas outage heals itself
// on the next request instead of poisoning the whole serverless instance.
func Client(cfg *config.Config) (*mongo.Client, error) {
	mu.Lock()
	defer mu.Unlock()
	if client != nil {
		return client, nil
	}
	ctx, cancel := context.WithTimeout(context.Background(), cfg.MongoTimeout)
	defer cancel()
	c, err := mongo.Connect(ctx, options.Client().ApplyURI(cfg.MongoURI).
		SetServerSelectionTimeout(cfg.MongoTimeout).SetConnectTimeout(cfg.MongoTimeout).SetMaxPoolSize(5))
	if err != nil {
		return nil, err
	}
	if err = c.Ping(ctx, nil); err != nil {
		_ = c.Disconnect(context.Background())
		return nil, err
	}
	client = c
	return client, nil
}

func Database(cfg *config.Config) (*mongo.Database, error) {
	c, err := Client(cfg)
	if err != nil {
		return nil, err
	}
	return c.Database(cfg.DatabaseName), nil
}

// Reset drops the cached client (used by tests and after a hard connection error).
func Reset() {
	mu.Lock()
	defer mu.Unlock()
	if client != nil {
		_ = client.Disconnect(context.Background())
	}
	client, indexed = nil, false
}

// EnsureIndexes is idempotent and runs once per instance. Only TEMPORARY records get a TTL index
// (connections). Permanent last-seen data in user_presence is never auto-deleted.
func EnsureIndexes(ctx context.Context, d *mongo.Database) error {
	mu.Lock()
	done := indexed
	mu.Unlock()
	if done {
		return nil
	}
	if _, err := d.Collection("user_presence").Indexes().CreateOne(ctx, mongo.IndexModel{
		Keys: bson.D{{Key: "student_id", Value: 1}}, Options: options.Index().SetUnique(true).SetName("uq_student")}); err != nil {
		return err
	}
	if _, err := d.Collection("user_connections").Indexes().CreateMany(ctx, []mongo.IndexModel{
		{Keys: bson.D{{Key: "student_id", Value: 1}, {Key: "connection_id", Value: 1}}, Options: options.Index().SetUnique(true).SetName("uq_student_conn")},
		{Keys: bson.D{{Key: "student_id", Value: 1}, {Key: "expires_at", Value: 1}}, Options: options.Index().SetName("ix_student_expires")},
	}); err != nil {
		return err
	}
	// Cleanup-only index: correctness never depends on it (every query checks expires_at itself), so a server
	// that cannot create TTL indexes only means expired connection rows are not auto-deleted.
	if _, err := d.Collection("user_connections").Indexes().CreateOne(ctx, mongo.IndexModel{
		Keys: bson.D{{Key: "expires_at", Value: 1}}, Options: options.Index().SetExpireAfterSeconds(3600).SetName("ttl_connection")}); err != nil {
		log.Printf("db: TTL index for user_connections not created (cleanup only): %v", err)
	}
	_, err := d.Collection("engine_metadata").UpdateOne(ctx, bson.M{"_id": "go_schema"},
		bson.M{"$set": bson.M{"version": 2, "updated_at": time.Now().UTC()}}, options.Update().SetUpsert(true))
	if err != nil {
		return err
	}
	mu.Lock()
	indexed = true
	mu.Unlock()
	return nil
}
