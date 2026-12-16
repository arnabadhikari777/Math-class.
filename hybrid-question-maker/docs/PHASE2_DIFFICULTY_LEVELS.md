# Phase 2 – The ten difficulty levels

Defined once in `backend/go-orchestrator/internal/difficulty/difficulty.go` and used for **every** request. Difficulty is always **relative to the selected class, subject and chapter**: Level 10 of Class 5 is the hardest thing a Class 5 student could meet inside the Class 5 syllabus – never Class 10, Class 12 or university material. Class 12 Level 10 is judged against the Class 12 syllabus.

| Level | Name | Meaning |
|---|---|---|
| 1 | Very Easy | Very basic concepts, direct questions, minimal reasoning |
| 2 | Easy | Simple understanding and application |
| 3 | Basic | Basic conceptual understanding |
| 4 | Moderate | Moderate application and simple multi-step reasoning |
| 5 | Intermediate | Good conceptual understanding and practical application |
| 6 | Upper Intermediate | More complex applications and analytical thinking |
| 7 | Hard | Difficult multi-step problems |
| 8 | Very Hard | Advanced reasoning and deeper conceptual understanding |
| 9 | Expert | Expert-level questions within the selected curriculum |
| 10 | Extreme | Extremely challenging; deep reasoning; interconnected concepts where natural; complex multi-step problems; exceptionally difficult for the class – and still solvable inside the class syllabus with exactly one correct option |

Each level also carries concrete requirements (for example Level 7: "has plausible wrong options that come from typical mistakes"). They are written into the instruction that Go builds (`internal/genprompt`), together with fixed rules:

* exactly one question, four options, one correct option; plausible, different distractors; no "all/none of the above"; self-contained; unambiguous;
* stay strictly inside the class syllabus – no concepts from higher classes or university level;
* **never raise difficulty with complicated wording or very large numbers**;
* levels 9 and 10 repeat the class-relative rule explicitly ("exceptionally demanding FOR Class 5 … inside the Class 5 Mathematics syllabus … do not use a harder class's concepts").

Teachers only choose a number (1-10) with ten buttons; the wording, the schema and the verification instructions are inside the application and are never shown or editable.

## What is and is not guaranteed

The application guarantees that **every request carries the same, correct, class-relative definition**, and that malformed, duplicated or option-less output is rejected. Whether Gemini actually writes a question that is "exactly Level 7" or perfectly inside a syllabus cannot be proven by software; the live Gemini service was **not** called in the tests (no network or key was available). Level 10 questions that cannot be machine-checked arrive as UNVERIFIED/NEEDS_REVIEW and should be read by the teacher before use.
