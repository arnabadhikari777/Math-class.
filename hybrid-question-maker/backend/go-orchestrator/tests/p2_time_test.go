package tests

import (
	"os"
	"os/exec"
	"strings"
	"testing"
	"time"

	"hybridquestionmaker/orchestrator/internal/timeutil"
)

func TestUTCToISTConversionAndFormat(t *testing.T) {
	utc := time.Date(2026, 12, 11, 11, 0, 0, 0, time.UTC)
	if got := timeutil.FormatIST(utc); got != "11 Dec 2026, 04:30 PM IST" {
		t.Fatalf("got %q", got)
	}
	// the instant never changes, only its writing
	if !timeutil.ToIST(utc).Equal(utc) || timeutil.ToIST(utc).Format("-0700") != "+0530" {
		t.Fatal("ToIST must keep the instant and use +05:30")
	}
	// converting twice must not add the offset twice
	if timeutil.FormatIST(timeutil.ToIST(timeutil.ToIST(utc))) != "11 Dec 2026, 04:30 PM IST" {
		t.Fatal("double conversion changed the time")
	}
	// a value that already carries another zone still shows the same IST wall clock
	la := utc.In(time.FixedZone("PST", -8*3600))
	if timeutil.FormatIST(la) != "11 Dec 2026, 04:30 PM IST" {
		t.Fatal("zone of the input must not matter")
	}
	if timeutil.FormatIST(time.Time{}) != "" {
		t.Fatal("zero time shows nothing")
	}
}

func TestISTToUTCDayBounds(t *testing.T) {
	s, e, err := timeutil.DayBoundsUTC("2026-12-11")
	if err != nil {
		t.Fatal(err)
	}
	if !s.Equal(time.Date(2026, 12, 10, 18, 30, 0, 0, time.UTC)) || !e.Equal(time.Date(2026, 12, 11, 18, 30, 0, 0, time.UTC)) {
		t.Fatalf("bounds %v %v", s, e)
	}
	if s.Location() != time.UTC {
		t.Fatal("bounds must be UTC")
	}
}

func TestMidnightBoundary(t *testing.T) {
	before := time.Date(2026, 12, 10, 18, 29, 59, 0, time.UTC) // 23:59:59 IST on the 10th
	at := time.Date(2026, 12, 10, 18, 30, 0, 0, time.UTC)      // 00:00:00 IST on the 11th
	if timeutil.ISTDate(before) != "2026-12-10" || timeutil.ISTDate(at) != "2026-12-11" {
		t.Fatalf("%s %s", timeutil.ISTDate(before), timeutil.ISTDate(at))
	}
	s, e, _ := timeutil.DayBoundsUTC("2026-12-11")
	in := func(x time.Time) bool { return !x.Before(s) && x.Before(e) }
	if in(before) || !in(at) || !in(e.Add(-time.Second)) || in(e) {
		t.Fatal("the day interval must be [00:00 IST, next 00:00 IST)")
	}
}

func TestRangeBounds(t *testing.T) {
	s, e, err := timeutil.RangeBoundsUTC("2026-12-10", "2026-12-11")
	if err != nil || !s.Equal(time.Date(2026, 12, 9, 18, 30, 0, 0, time.UTC)) || !e.Equal(time.Date(2026, 12, 11, 18, 30, 0, 0, time.UTC)) {
		t.Fatalf("%v %v %v", s, e, err)
	}
	if s, e, err := timeutil.RangeBoundsUTC("", ""); err != nil || !s.IsZero() || !e.IsZero() {
		t.Fatal("empty range is open")
	}
	for _, bad := range [][2]string{{"2026-13-01", ""}, {"", "11/12/2026"}, {"2026-12-12", "2026-12-11"}, {"abc", ""}} {
		if _, _, err := timeutil.RangeBoundsUTC(bad[0], bad[1]); err == nil {
			t.Errorf("%v must be rejected", bad)
		}
	}
}

// The calendar date of an instant in India differs from its UTC date between 18:30 and 24:00 UTC.
func TestDateFilteringAcrossUTCAndISTDays(t *testing.T) {
	lateUTC := time.Date(2026, 12, 10, 20, 0, 0, 0, time.UTC) // 01:30 IST on 11 Dec
	if timeutil.ISTDate(lateUTC) != "2026-12-11" || lateUTC.Format("2006-01-02") != "2026-12-10" {
		t.Fatal("test premise")
	}
	s, e, _ := timeutil.DayBoundsUTC("2026-12-11")
	if lateUTC.Before(s) || !lateUTC.Before(e) {
		t.Fatal("an instant at 01:30 IST on 11 Dec belongs to the Indian day 11 Dec")
	}
	s10, e10, _ := timeutil.DayBoundsUTC("2026-12-10")
	if !lateUTC.Before(s10) && lateUTC.Before(e10) {
		t.Fatal("...and not to the Indian day 10 Dec, although its UTC date is the 10th")
	}
}

// Runs the same checks in child processes whose operating-system time zone is different: nothing may depend on it.
func TestBehaviourIsIdenticalUnderAnyServerTimezone(t *testing.T) {
	if os.Getenv("HQM_TZ_HELPER") == "1" {
		return
	}
	var first string
	for _, tz := range []string{"UTC", "America/Los_Angeles", "Asia/Tokyo", "Pacific/Kiritimati", "Europe/London", "Asia/Kolkata"} {
		cmd := exec.Command(os.Args[0], "-test.run=^TestTZHelper$", "-test.v")
		cmd.Env = append(os.Environ(), "TZ="+tz, "HQM_TZ_HELPER=1")
		out, err := cmd.CombinedOutput()
		if err != nil {
			t.Fatalf("TZ=%s: %v\n%s", tz, err, out)
		}
		var line string
		for _, l := range strings.Split(string(out), "\n") {
			if i := strings.Index(l, "RESULT "); i >= 0 {
				line = l[i:]
			}
		}
		if line == "" {
			t.Fatalf("TZ=%s: no result\n%s", tz, out)
		}
		if first == "" {
			first = line
		} else if line != first {
			t.Fatalf("TZ=%s changes the result:\n%s\nvs\n%s", tz, line, first)
		}
	}
	if !strings.Contains(first, "11 Dec 2026, 04:30 PM IST") || !strings.Contains(first, "2026-12-10T18:30:00Z") {
		t.Fatalf("unexpected result %s", first)
	}
}

func TestTZHelper(t *testing.T) {
	if os.Getenv("HQM_TZ_HELPER") != "1" {
		t.Skip("helper for TestBehaviourIsIdenticalUnderAnyServerTimezone")
	}
	utc := time.Date(2026, 12, 11, 11, 0, 0, 0, time.UTC)
	s, e, _ := timeutil.DayBoundsUTC("2026-12-11")
	t.Logf("RESULT %s | %s | %s | %s", timeutil.FormatIST(utc), s.Format(time.RFC3339), e.Format(time.RFC3339), timeutil.ISTDate(time.Date(2026, 12, 10, 20, 0, 0, 0, time.UTC)))
	// the process-wide local zone really differs from IST for most runs; the helper still gives the same answer
	_ = time.Local
}
