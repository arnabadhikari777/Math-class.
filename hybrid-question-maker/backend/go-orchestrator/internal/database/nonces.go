package database

import (
	"context"
	"time"

	"go.mongodb.org/mongo-driver/v2/bson"
	"go.mongodb.org/mongo-driver/v2/mongo"
	"go.mongodb.org/mongo-driver/v2/mongo/options"
)

// MongoNonces makes the single use of Math Class launch tokens hold across restarts and several instances: the unique _id
// is the atomic check and a TTL index removes entries after the token has expired. Same collection and index as before.
type MongoNonces struct{ coll *mongo.Collection }

func NewMongoNonces(ctx context.Context, d *DB) (*MongoNonces, error) {
	c := d.db.Collection(CollNonces)
	if _, err := c.Indexes().CreateOne(ctx, mongo.IndexModel{Keys: bson.D{{Key: "expires_at", Value: 1}}, Options: options.Index().SetExpireAfterSeconds(0)}); err != nil {
		return nil, err
	}
	return &MongoNonces{coll: c}, nil
}

func (m *MongoNonces) Use(ctx context.Context, jti string, expires time.Time) (bool, error) {
	_, err := m.coll.InsertOne(ctx, bson.D{{Key: "_id", Value: jti}, {Key: "expires_at", Value: expires.Add(time.Minute).UTC()}})
	if err == nil {
		return true, nil
	}
	if mongo.IsDuplicateKeyError(err) {
		return false, nil
	}
	return false, err
}
