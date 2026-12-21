import { expect, test } from "bun:test"

import { briefSignal, plainText, splitHeadline } from "../src/lib/signal-brief"

const gn = (title: string, company = "Hyko") => ({
  title, company, signal_type: "news",
  description: `<a href="https://news.google.com/x" target="_blank">${splitHeadline(title).headline}</a>&nbsp;&nbsp;<font color="#6f6f6f">${splitHeadline(title).publisher}</font>`,
})

test("RSS HTML becomes plain text", () => {
  expect(plainText('<a href="x">Acme &amp; Co</a>&nbsp;&nbsp;<font>Les Echos</font>')).toBe("Acme & Co Les Echos")
  expect(plainText(null)).toBe("")
})

test("headline and publisher split on the last ' - '", () => {
  expect(splitHeadline("AI Agents at Work – A Practical Guide (2026) - Les Echos"))
    .toEqual({ headline: "AI Agents at Work – A Practical Guide (2026)", publisher: "Les Echos" })
  expect(splitHeadline("No publisher here")).toEqual({ headline: "No publisher here", publisher: "" })
})

test("a Google News description that repeats the headline is dropped", () => {
  expect(briefSignal(gn("Acme Rolls Out AI Agents to Its Finance Team - ZDNet")).summary).toBe("")
})

test("topics: sovereignty, competitor, leadership, event, hiring, ai", () => {
  expect(briefSignal(gn("Banks rethink cloud contracts as data residency rules tighten - FT")).topic).toBe("sovereignty")
  expect(briefSignal(gn("n8n raises a new round to expand its workflow tool - TechCrunch", "n8n")).topic).toBe("competitor")
  expect(briefSignal(gn("Acme appoints a new CIO to lead its digital plan - Les Echos")).topic).toBe("leadership")
  expect(briefSignal(gn("VivaTech 2027 summit opens its call for speakers - X")).topic).toBe("event")
  expect(briefSignal(gn("Acme is hiring an automation specialist for its finance team - Welcome to the Jungle")).topic).toBe("hiring")
  expect(briefSignal(gn("Acme launches an AI program for its back office - Usine Digitale")).topic).toBe("ai")
  expect(briefSignal(gn("Something unrelated happened - Paper")).topic).toBe("news")
  // "ai" must be a word: a story about a "maintenance" contract is not about AI.
  expect(briefSignal(gn("City signs a road maintenance contract - Paper")).topic).toBe("news")
})
