// Package timeutil is the ONE place that knows about time zones in Hybrid Question Maker.
//
// Strategy (Phase 2): every timestamp is stored as an instant in UTC (MongoDB stores BSON dates as UTC milliseconds) and
// is converted to Asia/Kolkata (IST, UTC+05:30, no daylight saving) only for display and for calendar-day filtering.
// Nothing here depends on the server's local zone (time.Local is never used), nobody adds "5h30m" by hand, and there is
// no naive time: a time.Time always carries its location.
package timeutil

import (
	"fmt"
	"time"
)

// DisplayLayout renders e.g. "11 Dec 2026, 04:30 PM IST".
const DisplayLayout = "02 Jan 2006, 03:04 PM"

// DateLayout is the calendar-day format used by the date filters (a day in India).
const DateLayout = "2006-01-02"

// IST is Asia/Kolkata. India has used UTC+05:30 all year round since 1945, so the fixed-zone fallback (used only if the
// host has no tz database) is identical to the real zone for every date that matters here.
var IST = loadIST()

func loadIST() *time.Location {
	if l, err := time.LoadLocation("Asia/Kolkata"); err == nil {
		return l
	}
	return time.FixedZone("IST", 5*3600+30*60)
}

// NowUTC is the only way application code should take "now" for storage.
func NowUTC() time.Time { return time.Now().UTC() }

// ToIST converts an instant to Indian Standard Time (the instant does not change, only how it is written).
func ToIST(t time.Time) time.Time { return t.In(IST) }

// FormatIST renders an instant as "11 Dec 2026, 04:30 PM IST". The zero time renders as "".
func FormatIST(t time.Time) string {
	if t.IsZero() {
		return ""
	}
	return ToIST(t).Format(DisplayLayout) + " IST"
}

// ParseISTDate parses "YYYY-MM-DD" as a calendar day in India.
func ParseISTDate(s string) (time.Time, error) {
	d, err := time.ParseInLocation(DateLayout, s, IST)
	if err != nil {
		return time.Time{}, fmt.Errorf("date must look like YYYY-MM-DD")
	}
	return d, nil
}

// DayBoundsUTC returns the half-open UTC interval [start, end) that covers the Indian calendar day "YYYY-MM-DD".
// Example: 2026-12-11 in India is 2026-12-10T18:30:00Z <= t < 2026-12-11T18:30:00Z.
func DayBoundsUTC(date string) (start, end time.Time, err error) {
	d, err := ParseISTDate(date)
	if err != nil {
		return time.Time{}, time.Time{}, err
	}
	next := d.AddDate(0, 0, 1) // calendar arithmetic in IST (never "+24h")
	return d.UTC(), next.UTC(), nil
}

// RangeBoundsUTC turns an optional inclusive IST date range into a half-open UTC interval. An empty string leaves that
// side open (zero time). The end date is INCLUDED: to=2026-12-11 covers the whole of 11 December in India.
func RangeBoundsUTC(from, to string) (start, end time.Time, err error) {
	if from != "" {
		start, _, err = DayBoundsUTC(from)
		if err != nil {
			return time.Time{}, time.Time{}, fmt.Errorf("from: %w", err)
		}
	}
	if to != "" {
		_, end, err = DayBoundsUTC(to)
		if err != nil {
			return time.Time{}, time.Time{}, fmt.Errorf("to: %w", err)
		}
	}
	if !start.IsZero() && !end.IsZero() && !start.Before(end) {
		return time.Time{}, time.Time{}, fmt.Errorf("from must not be after to")
	}
	return start, end, nil
}

// ISTDate returns the Indian calendar day ("YYYY-MM-DD") that an instant falls on.
func ISTDate(t time.Time) string { return ToIST(t).Format(DateLayout) }
