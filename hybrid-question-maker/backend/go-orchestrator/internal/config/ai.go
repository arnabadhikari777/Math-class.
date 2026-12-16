package config

import (
	"regexp"
	"sort"
	"strconv"
	"strings"
)

// KnownProviders are the AI providers the Python engine has an adapter for, in their canonical order. Adding a provider means a
// new adapter in the engine plus one entry here (so the settings are validated at start-up) - the generation workflow does not change.
var KnownProviders = []string{"gemini", "openai", "groq"}

const defaultMaxKeySlots = 100 // mirrors the engine's AI_MAX_KEY_SLOTS default

var (
	geminiModelRe = regexp.MustCompile(`^[a-z0-9][a-z0-9._-]{2,80}$`)
	chatModelRe   = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._:/-]{1,100}$`) // OpenAI / Groq ids may contain ":" and "/"
	structuredOK  = map[string]bool{"schema": true, "json": true, "off": true, "1": true, "0": true, "true": true, "false": true}
	efforts       = map[string]bool{"none": true, "minimal": true, "low": true, "medium": true, "high": true, "xhigh": true}
	boolWords     = map[string]bool{"1": true, "true": true, "yes": true, "on": true, "0": true, "false": true, "no": true, "off": true}
)

// AIProvider is what Go knows about one provider: how many keys, which model, which output mode. Never a key value.
type AIProvider struct {
	Name       string
	KeyCount   int    // distinct non-empty <PREFIX>_API_KEY / <PREFIX>_API_KEY_<n> values (the values themselves are not kept)
	Model      string // AI_<P>_DEFAULT_MODEL as configured ("" = the engine's built-in default)
	Structured string // AI_<P>_STRUCTURED as configured ("" = the provider's default)
}

// AI is the provider-independent AI configuration (Phase 2.1).
type AI struct {
	DefaultProvider   string   // AI_DEFAULT_PROVIDER (default gemini)
	FallbackProviders []string // AI_FALLBACK_PROVIDERS (default: every other known provider)
	FallbackEnabled   bool     // AI_PROVIDER_FALLBACK_ENABLED (default true)
	TimeoutSeconds    int      // AI_PROVIDER_TIMEOUT_SECONDS
	MaxRetries        int      // AI_PROVIDER_MAX_RETRIES
	MaxKeySlots       int      // AI_MAX_KEY_SLOTS
	Providers         map[string]AIProvider
}

// Order is the order providers are tried: the default first, then the fallbacks (only when fallback is enabled).
func (a AI) Order() []string {
	out := []string{a.DefaultProvider}
	if a.FallbackEnabled {
		for _, p := range a.FallbackProviders {
			if p != a.DefaultProvider {
				out = append(out, p)
			}
		}
	}
	return out
}

// Configured lists, in trying order, the providers that have at least one key.
func (a AI) Configured() []string {
	var out []string
	for _, p := range a.Order() {
		if a.Providers[p].KeyCount > 0 {
			out = append(out, p)
		}
	}
	return out
}

func isKnown(name string) bool {
	for _, p := range KnownProviders {
		if p == name {
			return true
		}
	}
	return false
}

// countKeys counts the DISTINCT key values of one provider the same way the engine discovers its slots: <PREFIX>_API_KEY, then
// <PREFIX>_API_KEY_<n> for any n in ascending order, identical values counted once, at most maxSlots. With environ == nil only
// n = 1..maxSlots can be probed (tests that give a lookup function only). The values are used transiently and not kept.
func countKeys(prefix string, get func(string) string, environ func() []string, maxSlots int) int {
	var vals []string
	if v := get(prefix + "_API_KEY"); v != "" {
		vals = append(vals, v)
	}
	type slot struct {
		n int
		v string
	}
	var numbered []slot
	if environ != nil {
		rx := regexp.MustCompile("^" + prefix + `_API_KEY_([0-9]{1,4})$`)
		for _, kv := range environ() {
			name, _, ok := strings.Cut(kv, "=")
			if !ok {
				continue
			}
			if m := rx.FindStringSubmatch(name); m != nil {
				n, _ := strconv.Atoi(m[1])
				if v := get(name); v != "" {
					numbered = append(numbered, slot{n, v})
				}
			}
		}
		sort.Slice(numbered, func(i, j int) bool { return numbered[i].n < numbered[j].n })
	} else {
		for n := 1; n <= maxSlots; n++ {
			if v := get(prefix + "_API_KEY_" + strconv.Itoa(n)); v != "" {
				numbered = append(numbered, slot{n, v})
			}
		}
	}
	for _, s := range numbered {
		vals = append(vals, s.v)
	}
	seen := map[string]bool{}
	count := 0
	for _, v := range vals {
		if seen[v] {
			continue
		}
		seen[v] = true
		if count++; count >= maxSlots {
			break
		}
	}
	return count
}

func loadAI(get func(string) string, environ func() []string, production bool, pr *problems, warnings *[]string) AI {
	a := AI{DefaultProvider: strings.ToLower(get("AI_DEFAULT_PROVIDER")), FallbackEnabled: true, Providers: map[string]AIProvider{}}
	if a.DefaultProvider == "" {
		a.DefaultProvider = "gemini"
	}
	if !isKnown(a.DefaultProvider) {
		pr.add("AI_DEFAULT_PROVIDER must be one of: %s", strings.Join(KnownProviders, ", "))
		a.DefaultProvider = "gemini"
	}
	if raw := get("AI_FALLBACK_PROVIDERS"); raw != "" {
		for _, n := range strings.Split(raw, ",") {
			n = strings.ToLower(strings.TrimSpace(n))
			switch {
			case n == "":
			case !isKnown(n):
				pr.add("AI_FALLBACK_PROVIDERS contains an unknown provider (known: %s)", strings.Join(KnownProviders, ", "))
			case n != a.DefaultProvider && !contains(a.FallbackProviders, n):
				a.FallbackProviders = append(a.FallbackProviders, n)
			}
		}
	} else {
		for _, p := range KnownProviders {
			if p != a.DefaultProvider {
				a.FallbackProviders = append(a.FallbackProviders, p)
			}
		}
	}
	if raw := strings.ToLower(get("AI_PROVIDER_FALLBACK_ENABLED")); raw != "" {
		if !boolWords[raw] {
			pr.add("AI_PROVIDER_FALLBACK_ENABLED must be true or false")
		}
		a.FallbackEnabled = raw == "1" || raw == "true" || raw == "yes" || raw == "on" || !boolWords[raw]
	}
	a.TimeoutSeconds = intIn(get("AI_PROVIDER_TIMEOUT_SECONDS"), 60, 5, 300, "AI_PROVIDER_TIMEOUT_SECONDS", pr)
	a.MaxRetries = intIn(get("AI_PROVIDER_MAX_RETRIES"), 2, 0, 5, "AI_PROVIDER_MAX_RETRIES", pr)
	a.MaxKeySlots = intIn(get("AI_MAX_KEY_SLOTS"), defaultMaxKeySlots, 1, 1000, "AI_MAX_KEY_SLOTS", pr)
	intIn(get("AI_KEY_PERMISSION_COOLDOWN_SECONDS"), 1800, 60, 86400, "AI_KEY_PERMISSION_COOLDOWN_SECONDS", pr) // validated here, used by the engine
	if t := get("AI_TEMPERATURE"); t != "" {
		if f, err := strconv.ParseFloat(t, 64); err != nil || f < 0 || f > 2 {
			pr.add("AI_TEMPERATURE must be a number between 0 and 2")
		}
	}
	for _, name := range KnownProviders {
		up := strings.ToUpper(name)
		p := AIProvider{Name: name, KeyCount: countKeys(up, get, environ, a.MaxKeySlots)}
		p.Model = strings.TrimPrefix(get("AI_"+up+"_DEFAULT_MODEL"), "models/")
		re := chatModelRe
		if name == "gemini" {
			re = geminiModelRe
		}
		if p.Model != "" && (!re.MatchString(p.Model) || strings.Contains(p.Model, "..")) {
			pr.add("AI_%s_DEFAULT_MODEL is not a valid model name", up)
		}
		if s := strings.ToLower(get("AI_" + up + "_STRUCTURED")); s != "" {
			if !structuredOK[s] {
				pr.add("AI_%s_STRUCTURED must be schema, json or off", up)
			}
			p.Structured = s
		}
		if e := strings.ToLower(get("AI_" + up + "_REASONING_EFFORT")); e != "" && name != "gemini" && !efforts[e] {
			pr.add("AI_%s_REASONING_EFFORT must be none, minimal, low, medium, high or xhigh", up)
		}
		a.Providers[name] = p
	}
	// A provider endpoint can be redirected only to a local test server, and never in production: the engine ignores it there. Say so at
	// start-up so nobody wonders why their override has no effect (it is not an error and must not stop the service).
	for _, name := range KnownProviders {
		if v := get("AI_" + strings.ToUpper(name) + "_BASE_URL"); v != "" && production {
			*warnings = append(*warnings, "AI_"+strings.ToUpper(name)+"_BASE_URL is set but is ignored in production: the official "+name+" endpoint is always used (remove the variable)")
		}
	}
	// findings that are not errors but that the teacher would otherwise only discover when a generation fails
	total := 0
	for _, p := range a.Providers {
		total += p.KeyCount
	}
	switch {
	case total == 0:
		*warnings = append(*warnings, "no AI provider API key is configured (GEMINI_API_KEY_1, OPENAI_API_KEY_1 or GROQ_API_KEY_1): question generation will report 'not configured'")
	case a.Providers[a.DefaultProvider].KeyCount == 0 && !a.FallbackEnabled:
		*warnings = append(*warnings, "the default AI provider ("+a.DefaultProvider+") has no API key and fallback is disabled: question generation will fail")
	case a.Providers[a.DefaultProvider].KeyCount == 0:
		*warnings = append(*warnings, "the default AI provider ("+a.DefaultProvider+") has no API key: the first configured fallback provider will be used")
	}
	return a
}

func contains(list []string, s string) bool {
	for _, x := range list {
		if x == s {
			return true
		}
	}
	return false
}
