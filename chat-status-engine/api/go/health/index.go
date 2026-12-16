// Vercel Go function: GET /api/health
package handler

import (
	"net/http"

	"github.com/arnab-math-class/chat-status-engine/go-engine/presence"
)

func Handler(w http.ResponseWriter, r *http.Request) { presence.Health(w, r) }
