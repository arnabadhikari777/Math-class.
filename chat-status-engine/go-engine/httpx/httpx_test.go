package httpx

import (
	"testing"
	"time"
)

func TestLimiterBurstThenBlockThenRefill(t *testing.T) {
	l := NewLimiter(60) // 1 per second, burst 15 -> min burst 10 rule gives 15
	now := time.Unix(1000, 0)
	l.now = func() time.Time { return now }
	allowed := 0
	for i := 0; i < 100; i++ {
		if l.Allow("a") {
			allowed++
		}
	}
	if allowed != 15 {
		t.Fatalf("burst should be 15, got %d", allowed)
	}
	if !l.Allow("b") {
		t.Fatal("other keys are independent")
	}
	now = now.Add(3 * time.Second)
	if !l.Allow("a") {
		t.Fatal("bucket must refill with time")
	}
}
