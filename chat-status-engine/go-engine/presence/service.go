// Package presence: online / offline / last seen, with multiple devices and privacy.
package presence

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"regexp"
	"strings"
	"time"

	"github.com/arnab-math-class/chat-status-engine/go-engine/config"
	"github.com/arnab-math-class/chat-status-engine/go-engine/models"
	"go.mongodb.org/mongo-driver/bson"
	"go.mongodb.org/mongo-driver/mongo"
	"go.mongodb.org/mongo-driver/mongo/options"
)

var (
	connIDRe          = regexp.MustCompile(`^[A-Za-z0-9_-]{8,64}$`)
	ErrBadConnection  = errors.New("invalid connection id")
	ErrTooManyDevices = errors.New("too many open connections")
)

type Service struct {
	db  *mongo.Database
	cfg *config.Config
	now func() time.Time
}

func NewService(db *mongo.Database, cfg *config.Config) *Service {
	return &Service{db: db, cfg: cfg, now: func() time.Time { return time.Now().UTC() }}
}

func newConnID() string {
	b := make([]byte, 16)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}

func cleanLabel(s string) string {
	s = strings.TrimSpace(s)
	if len(s) > 40 {
		s = s[:40]
	}
	return strings.Map(func(r rune) rune {
		if r < 32 || r == 127 {
			return -1
		}
		return r
	}, s)
}

// activeFilter: a connection counts as online only while it is inside the online window AND not expired/disconnected.
func (s *Service) activeFilter(now time.Time, extra bson.M) bson.M {
	f := bson.M{
		"expires_at":     bson.M{"$gt": now},
		"last_heartbeat": bson.M{"$gt": now.Add(-s.cfg.OnlineWindow)},
	}
	for k, v := range extra {
		f[k] = v
	}
	return f
}

// Heartbeat records one device as alive. showLastSeen comes from the SIGNED token (Math Class setting), never from the body.
func (s *Service) Heartbeat(ctx context.Context, studentID int64, connectionID, deviceLabel string, showLastSeen bool) (string, error) {
	if connectionID == "" {
		connectionID = newConnID()
	} else if !connIDRe.MatchString(connectionID) {
		return "", ErrBadConnection
	}
	now := s.now()
	conns := s.db.Collection("user_connections")
	filter := bson.M{"student_id": studentID, "connection_id": connectionID}

	// a brand-new device may not push the user over the per-user connection limit
	if n, err := conns.CountDocuments(ctx, filter); err != nil {
		return "", err
	} else if n == 0 {
		active, err := conns.CountDocuments(ctx, s.activeFilter(now, bson.M{"student_id": studentID}))
		if err != nil {
			return "", err
		}
		if int(active) >= s.cfg.MaxConnections {
			return "", ErrTooManyDevices
		}
	}
	if _, err := conns.UpdateOne(ctx, filter, bson.M{
		"$set":         bson.M{"last_heartbeat": now, "expires_at": now.Add(s.cfg.ConnectionTTL), "device_label": cleanLabel(deviceLabel)},
		"$setOnInsert": bson.M{"created_at": now},
	}, options.Update().SetUpsert(true)); err != nil {
		return "", err
	}
	// $max: last seen can only move forward, even if two devices' heartbeats arrive out of order
	if _, err := s.db.Collection("user_presence").UpdateOne(ctx, bson.M{"student_id": studentID}, bson.M{
		"$max":         bson.M{"last_seen_at": now},
		"$set":         bson.M{"show_last_seen": showLastSeen, "updated_at": now},
		"$setOnInsert": bson.M{"created_at": now},
	}, options.Update().SetUpsert(true)); err != nil {
		return "", err
	}
	return connectionID, nil
}

// Disconnect closes ONE connection. The user stays online while any other device still has a live connection.
func (s *Service) Disconnect(ctx context.Context, studentID int64, connectionID string) error {
	if !connIDRe.MatchString(connectionID) {
		return ErrBadConnection
	}
	now := s.now()
	if _, err := s.db.Collection("user_connections").UpdateOne(ctx,
		bson.M{"student_id": studentID, "connection_id": connectionID},
		bson.M{"$min": bson.M{"expires_at": now}}); err != nil {
		return err
	}
	_, err := s.db.Collection("user_presence").UpdateOne(ctx, bson.M{"student_id": studentID},
		bson.M{"$max": bson.M{"last_seen_at": now}, "$set": bson.M{"updated_at": now}})
	return err
}

func hidden(id int64) models.PresenceView { return models.PresenceView{StudentID: id} }

// Batch returns the presence of up to BatchSize students. Targets the viewer may not look up, targets that
// switched "show last seen" off, and unknown ids all produce the SAME "not visible" answer.
func (s *Service) Batch(ctx context.Context, viewerID int64, allowed func(int64) bool, ids []int64) ([]models.PresenceView, error) {
	seen := map[int64]bool{}
	var order, want []int64
	for _, id := range ids {
		if id <= 0 || seen[id] {
			continue
		}
		seen[id] = true
		order = append(order, id)
		if len(order) >= s.cfg.BatchSize {
			break
		}
	}
	for _, id := range order {
		if allowed(id) {
			want = append(want, id)
		}
	}
	presence := map[int64]models.UserPresence{}
	online := map[int64]bool{}
	if len(want) > 0 {
		cur, err := s.db.Collection("user_presence").Find(ctx, bson.M{"student_id": bson.M{"$in": want}})
		if err != nil {
			return nil, err
		}
		for cur.Next(ctx) {
			var p models.UserPresence
			if cur.Decode(&p) == nil {
				presence[p.StudentID] = p
			}
		}
		_ = cur.Close(ctx)

		now := s.now()
		cur2, err := s.db.Collection("user_connections").Find(ctx, s.activeFilter(now, bson.M{"student_id": bson.M{"$in": want}}),
			options.Find().SetProjection(bson.M{"student_id": 1}))
		if err != nil {
			return nil, err
		}
		for cur2.Next(ctx) {
			var c models.UserConnection
			if cur2.Decode(&c) == nil {
				online[c.StudentID] = true
			}
		}
		_ = cur2.Close(ctx)
	}
	out := make([]models.PresenceView, 0, len(order))
	for _, id := range order {
		p, has := presence[id]
		if !allowed(id) || !has || (!p.ShowLastSeen && id != viewerID) {
			out = append(out, hidden(id))
			continue
		}
		v := models.PresenceView{StudentID: id, Visible: true, Online: online[id]}
		if !p.LastSeenAt.IsZero() {
			t := p.LastSeenAt.UTC()
			v.LastSeen = &t
		}
		out = append(out, v)
	}
	return out, nil
}
