// Vercel Go function: /api/presence/{heartbeat,disconnect,batch,user/<id>}
package handler

import (
	"net/http"

	"github.com/arnab-math-class/chat-status-engine/go-engine/presence"
)

func Handler(w http.ResponseWriter, r *http.Request) { presence.Serve(w, r) }
