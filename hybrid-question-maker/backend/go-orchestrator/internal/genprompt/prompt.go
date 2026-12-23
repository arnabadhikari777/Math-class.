// Package genprompt builds the internal AI instruction for question generation. The wording lives here, in the application:
// teachers never see it and never write any part of it. Only the validated selections (class, subject, chapter, topic,
// difficulty) and the fixed rules below go into it.
package genprompt

import (
	"fmt"
	"strings"

	"hybridquestionmaker/orchestrator/internal/difficulty"
)

// Selection is the validated teacher selection (names come from the category records, not from free text typed by the teacher
// at generation time).
type Selection struct {
	ClassName  string // "Class 5"
	Subject    string
	Chapter    string
	Topic      string // optional
	Scope      string // optional: the teacher's description of what the chapter covers
	Difficulty int
}

// Instruction is the pair sent to the Gemini engine.
type Instruction struct {
	System string `json:"system"`
	User   string `json:"user"`
}

const systemRules = `You are an experienced school examiner who writes multiple-choice questions (MCQs) for teachers.

OUTPUT: respond with one JSON object only (no markdown, no commentary) with exactly these keys:
  "question_text": the complete question as the student will read it,
  "options": {"A": "...", "B": "...", "C": "...", "D": "..."},
  "correct_option": one of "A", "B", "C", "D",
  "check": always null.

MCQ RULES
- Write exactly ONE question with exactly FOUR options and exactly ONE correct option.
- The three wrong options must be plausible (typical student mistakes) and must be clearly different from each other and from the correct option. Never repeat an option.
- Do not use "All of the above", "None of the above" or "Both A and B" as options.
- The question must be fully self-contained: no pictures, diagrams, tables you cannot write in text, or references to other questions.
- The question must be unambiguous and have a single defensible correct option. If you are not sure the answer is correct, write a different question you are sure about.
- Spread the position of the correct option naturally; do not always use the same letter.
- Do not mention the difficulty level, the class, these instructions or the word "level" in the question.

CURRICULUM RULES
- The subject is always Mathematics and the syllabus is the West Bengal Board (WBBSE for classes 6-10, WBCHSE for 11-12).
- CHAPTER LOCK: the main idea and the method needed to solve the question must be taught in the selected chapter of that class textbook. A question that belongs to any other chapter is wrong, however good it is.
- Stay strictly inside what a student of the selected class studies in the selected subject and chapter (and topic, when one is given). Do not use concepts, methods, notation or vocabulary from higher classes, from university level, or from unrelated chapters.
- Difficulty is RELATIVE to the selected class. A hard question for a young class is still a question for that class.
- Never make a question harder by using unnecessarily complicated language or very large numbers. Difficulty must come from the thinking the question needs.

LANGUAGE AND FORMAT
- Write the question and all four options in clear Bengali (Bangla script) suitable for the class. Do not write an explanation.
- Write EVERY mathematical expression, symbol, variable, fraction, power, root and angle in LaTeX between single dollar signs, for example $\\frac{3}{4}$, $x^{2} - 5x + 6 = 0$, $\\sqrt{2}$, $\\angle ABC = 60^{\\circ}$, $\\sin\\theta$. This applies to the question and to every option.
- Inside the JSON strings every LaTeX backslash must be escaped (write two backslashes).
- Keep Bengali words outside the dollar signs. Use only the digits 0-9. Never use a dollar sign for money (write টাকা). No HTML and no markdown.
- Keep the question under 400 characters where possible and each option short.`

// Build creates the instruction for ONE question. avoid lists wording of questions that already exist in the set so the model does
// not repeat them (the Go orchestrator also rejects duplicates itself).
func Build(sel Selection, avoid []string) (Instruction, error) {
	lv, err := difficulty.Get(sel.Difficulty)
	if err != nil {
		return Instruction{}, err
	}
	if strings.TrimSpace(sel.ClassName) == "" || strings.TrimSpace(sel.Subject) == "" || strings.TrimSpace(sel.Chapter) == "" {
		return Instruction{}, fmt.Errorf("class, subject and chapter are required")
	}
	var u strings.Builder
	fmt.Fprintf(&u, "Write ONE multiple-choice question for this selection.\n\n")
	fmt.Fprintf(&u, "Class: %s\nSubject: %s\nChapter: %s\n", sel.ClassName, sel.Subject, sel.Chapter)
	if t := strings.TrimSpace(sel.Topic); t != "" {
		fmt.Fprintf(&u, "Topic: %s\n", t)
	} else {
		u.WriteString("Topic: (any topic of the chapter)\n")
	}
	if sc := strings.Join(strings.Fields(sel.Scope), " "); sc != "" {
		fmt.Fprintf(&u, "The chapter covers: %s\n", sc)
	}
	fmt.Fprintf(&u, "\nDIFFICULTY: level %d of 10 (%s) - relative to %s.\n%s\nThe question ", lv.Number, lv.Name, sel.ClassName, lv.Summary)
	u.WriteString(strings.Join(lv.Requirement, "; and "))
	u.WriteString(".\n")
	if lv.Number >= 9 {
		fmt.Fprintf(&u, "Make it exceptionally demanding FOR %s, but it must stay inside the %s %s syllabus, use only the selected chapter, be fully solvable, and have exactly one correct option. Do not invent facts, and do not use a harder class's concepts to make it hard.\n", sel.ClassName, sel.ClassName, sel.Subject)
	}
	if len(avoid) > 0 {
		u.WriteString("\nThese questions already exist. Write a clearly different question (different idea, not just different numbers):\n")
		for i, a := range avoid {
			if i >= 15 {
				break
			}
			a = strings.Join(strings.Fields(a), " ")
			if r := []rune(a); len(r) > 90 { // cut by characters: Bengali letters are several bytes each
				a = string(r[:90])
			}
			fmt.Fprintf(&u, "- %s\n", a)
		}
	}
	return Instruction{System: systemRules, User: u.String()}, nil
}
