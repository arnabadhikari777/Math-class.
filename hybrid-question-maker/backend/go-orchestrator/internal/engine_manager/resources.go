package engine_manager

import (
	"bufio"
	"encoding/json"
	"os"
	"runtime"
	"strconv"
	"strings"
)

func jsonMarshal(v any) ([]byte, error) { return json.Marshal(v) }

// rssKB returns the resident memory of a process in kB (Linux /proc); 0 when it cannot be read.
func rssKB(pid int) int64 {
	if pid <= 0 {
		return 0
	}
	f, err := os.Open("/proc/" + strconv.Itoa(pid) + "/status")
	if err != nil {
		return 0
	}
	defer f.Close()
	sc := bufio.NewScanner(f)
	for sc.Scan() {
		if strings.HasPrefix(sc.Text(), "VmRSS:") {
			fields := strings.Fields(sc.Text())
			if len(fields) >= 2 {
				n, _ := strconv.ParseInt(fields[1], 10, 64)
				return n
			}
		}
	}
	return 0
}

// Resources is a small resource snapshot of the orchestrator and its engines.
type Resources struct {
	Goroutines   int              `json:"goroutines"`
	HeapAllocKB  uint64           `json:"heap_alloc_kb"`
	SysKB        uint64           `json:"sys_kb"`
	EngineRSSKB  map[string]int64 `json:"engine_rss_kb"`
	EnginesRSSKB int64            `json:"engines_rss_kb_total"`
}

// Resources reports Go runtime memory and the resident memory of every running engine process.
func (m *Manager) Resources() Resources {
	var ms runtime.MemStats
	runtime.ReadMemStats(&ms)
	r := Resources{Goroutines: runtime.NumGoroutine(), HeapAllocKB: ms.HeapAlloc / 1024, SysKB: ms.Sys / 1024, EngineRSSKB: map[string]int64{}}
	for _, n := range m.Names() {
		if e, ok := m.get(n); ok && e.eng.Alive() {
			kb := rssKB(e.eng.PID())
			r.EngineRSSKB[n] = kb
			r.EnginesRSSKB += kb
		}
	}
	return r
}
