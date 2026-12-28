package signaling

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/goppo/calling-server/internal/admin"
	"github.com/goppo/calling-server/internal/config"
)

func TestAdminPasswordGuessingIsRateLimited(t *testing.T) {
	s := New(&config.Config{RateLimitPerMinute: 60}, nil, nil, nil, admin.New("right-password", []byte("seed"), nil))
	h := s.Handler()
	codes := []int{}
	for i := 0; i < 7; i++ {
		r := httptest.NewRequest(http.MethodPost, "/admin/login", strings.NewReader("password=wrong"))
		r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
		w := httptest.NewRecorder()
		h.ServeHTTP(w, r)
		codes = append(codes, w.Code)
	}
	if codes[0] != http.StatusUnauthorized || codes[4] != http.StatusUnauthorized || codes[5] != http.StatusTooManyRequests {
		t.Fatal(codes)
	}
}
