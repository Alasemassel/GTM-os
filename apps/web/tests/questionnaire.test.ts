import { expect, test } from "bun:test"
import { formatAnswers, parseQuestions } from "../src/components/ai-elements/questionnaire"

test("AskUserQuestion input becomes questions, malformed entries dropped", () => {
  const qs = parseQuestions({ questions: [
    { question: "Which market?", header: "Market", options: [{ label: "France", description: "EU first" }, { nope: 1 }], multiSelect: true },
    { header: "no question" },
  ] })
  expect(qs).toEqual([{ question: "Which market?", header: "Market", multiSelect: true, options: [{ label: "France", description: "EU first" }] }])
  expect(parseQuestions(null)).toEqual([])
})

test("answers read as one line per question", () => {
  const qs = parseQuestions({ questions: [{ question: "A?", options: [] }, { question: "B?", options: [] }] })
  expect(formatAnswers(qs, [["x", "y"], []])).toBe("My answers:\n- A? → x, y\n- B? → (skipped)")
})
