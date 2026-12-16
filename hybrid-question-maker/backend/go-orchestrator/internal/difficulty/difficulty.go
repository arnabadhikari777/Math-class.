// Package difficulty holds the ten predefined difficulty levels. They are defined ONCE, here, so every generation request
// uses the same rules. Difficulty is always RELATIVE to the selected class, subject, chapter and curriculum: Level 10 of
// Class 5 is the hardest question a Class 5 student could meet inside the Class 5 syllabus - never Class 10 material.
package difficulty

import "fmt"

const (
	Min = 1
	Max = 10
)

// Level is one of the ten fixed levels.
type Level struct {
	Number      int      `json:"level"`
	Name        string   `json:"name"`
	Summary     string   `json:"summary"`      // short teacher-facing description
	Requirement []string `json:"requirements"` // what a question of this level must demand (used in the AI instruction)
}

var levels = [...]Level{
	{1, "Very Easy", "Very basic concepts, direct questions, minimal reasoning.",
		[]string{"tests a single, very basic concept", "is a direct question whose answer needs almost no reasoning", "can be answered by a student who has just learned the topic"}},
	{2, "Easy", "Simple understanding and application.",
		[]string{"tests simple understanding of one concept", "needs at most one short, obvious step of application"}},
	{3, "Basic", "Basic conceptual understanding.",
		[]string{"checks that the student understands the basic idea, not only a memorised fact", "needs one clear step of reasoning"}},
	{4, "Moderate", "Moderate application and simple multi-step reasoning.",
		[]string{"applies a concept in a familiar situation", "needs two simple steps of reasoning"}},
	{5, "Intermediate", "Good conceptual understanding and practical application.",
		[]string{"needs a good understanding of the concept, not just recall", "applies the concept to a practical or slightly unfamiliar situation"}},
	{6, "Upper Intermediate", "More complex applications and analytical thinking.",
		[]string{"requires analysis rather than direct use of a formula or fact", "combines a concept with a short chain of reasoning (about three steps)"}},
	{7, "Hard", "Difficult multi-step problems.",
		[]string{"is a difficult problem that needs several connected steps", "has plausible wrong options that come from typical mistakes"}},
	{8, "Very Hard", "Advanced reasoning and deeper conceptual understanding.",
		[]string{"needs advanced reasoning and a deep grasp of the concept", "cannot be solved by routine procedure alone", "distractors reflect subtle misunderstandings"}},
	{9, "Expert", "Expert-level questions within the selected curriculum.",
		[]string{"is at the very top of what the selected curriculum expects", "needs insight, careful multi-step reasoning and precision", "is solvable only by a student who has mastered the chapter"}},
	{10, "Extreme", "Extremely challenging; deep reasoning; interconnected concepts; exceptionally difficult for the class.",
		[]string{"is exceptionally difficult for a student of the selected class", "needs deep conceptual reasoning and complex multi-step problem solving", "may connect several concepts that belong to the same class syllabus where that is natural", "is still fully solvable with the selected class syllabus and has exactly one correct option"}},
}

// Valid reports whether n is one of the ten levels.
func Valid(n int) bool { return n >= Min && n <= Max }

// Get returns level n (1..10).
func Get(n int) (Level, error) {
	if !Valid(n) {
		return Level{}, fmt.Errorf("difficulty must be a whole number from %d to %d", Min, Max)
	}
	return levels[n-1], nil
}

// All returns the ten levels in order (a copy).
func All() []Level {
	out := make([]Level, len(levels))
	copy(out, levels[:])
	return out
}

// Name returns "Hard" for 7, or "" when n is not a level.
func Name(n int) string {
	if l, err := Get(n); err == nil {
		return l.Name
	}
	return ""
}
