// Package models: the Go-side MongoDB document shapes.
package models

import "time"

// UserPresence is permanent (no TTL): last seen + the owner's privacy flag (copied from signed token claims).
type UserPresence struct {
	StudentID    int64     `bson:"student_id"`
	LastSeenAt   time.Time `bson:"last_seen_at"`
	ShowLastSeen bool      `bson:"show_last_seen"`
	CreatedAt    time.Time `bson:"created_at"`
	UpdatedAt    time.Time `bson:"updated_at"`
}

// UserConnection is one open tab/device. Temporary: TTL-cleaned after it expires.
type UserConnection struct {
	StudentID     int64     `bson:"student_id"`
	ConnectionID  string    `bson:"connection_id"`
	DeviceLabel   string    `bson:"device_label,omitempty"`
	LastHeartbeat time.Time `bson:"last_heartbeat"`
	ExpiresAt     time.Time `bson:"expires_at"`
	CreatedAt     time.Time `bson:"created_at"`
}

// PresenceView is what a viewer may see. When Visible is false nothing else is revealed - the same shape is
// returned for "private", "unknown" and "not allowed", so the API is not an oracle for student ids.
type PresenceView struct {
	StudentID int64      `json:"student_id"`
	Visible   bool       `json:"visible"`
	Online    bool       `json:"online"`
	LastSeen  *time.Time `json:"last_seen,omitempty"`
}
