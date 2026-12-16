// Indian Standard Time (Asia/Kolkata, UTC+05:30) - the single place the browser formats or computes dates.
// The server stores every timestamp in UTC; here it is only DISPLAYED in IST, with the zone's own rules (never "+5:30" by hand).

export const TIMEZONE = "Asia/Kolkata";

const FMT = new Intl.DateTimeFormat("en-GB", { timeZone: TIMEZONE, day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: true });
const DAY = new Intl.DateTimeFormat("en-CA", { timeZone: TIMEZONE, year: "numeric", month: "2-digit", day: "2-digit" });

/** "2026-12-11T11:00:00Z" -> "11 Dec 2026, 04:30 PM IST". Empty or invalid input -> "". */
export function formatIST(value) {
  if (!value) return "";
  const d = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(d.getTime())) return "";
  const p = Object.fromEntries(FMT.formatToParts(d).map((x) => [x.type, x.value]));
  return `${p.day} ${p.month} ${p.year}, ${p.hour}:${p.minute} ${String(p.dayPeriod).toUpperCase()} IST`;
}

/** The Indian calendar day ("YYYY-MM-DD") an instant falls on. */
export function istDate(value = new Date()) {
  const d = value instanceof Date ? value : new Date(value);
  return DAY.format(d);
}
