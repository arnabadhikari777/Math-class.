package presence

import (
	"context"
	"net/http"
	"time"

	"github.com/arnab-math-class/chat-status-engine/go-engine/config"
	"github.com/arnab-math-class/chat-status-engine/go-engine/db"
	"github.com/arnab-math-class/chat-status-engine/go-engine/httpx"
)

// Health: GET /api/health. Public and secret-free: only booleans and the time.
func Health(w http.ResponseWriter, r *http.Request) {
	cfg := config.Get()
	if !httpx.CORS(w, r, cfg) {
		return
	}
	problems := cfg.Validate()
	status := map[string]interface{}{
		"service":      "chat-status-engine-go",
		"time":         time.Now().UTC().Format(time.RFC3339),
		"enabled":      cfg.Enabled,
		"config_valid": len(problems) == 0,
		"mongo_ok":     false,
	}
	code := http.StatusOK
	if cfg.Enabled && len(problems) == 0 {
		ctx, cancel := context.WithTimeout(r.Context(), cfg.MongoTimeout+2*time.Second)
		defer cancel()
		if c, err := db.Client(cfg); err == nil && c.Ping(ctx, nil) == nil {
			status["mongo_ok"] = true
		} else {
			code = http.StatusServiceUnavailable
		}
	} else if cfg.Enabled {
		code = http.StatusServiceUnavailable
	}
	httpx.Respond(w, code, status)
}
