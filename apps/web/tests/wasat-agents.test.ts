import { expect, test } from "bun:test"

import { orgKey, schoolKey } from "../src/pages/wasat-agents"

test("org names match across punctuation and case", () => {
  expect(orgKey("Princeton Muslim Students' Association")).toBe(orgKey("Princeton Muslim Students Association"))
  expect(orgKey("UH MSA")).toBe(orgKey("uh-msa"))
  expect(orgKey("UH MSA")).not.toBe(orgKey("UNT MSA"))
})

test("the same university in the same state is one MSA", () => {
  expect(schoolKey("University of Texas at Arlington", "TX")).toBe(schoolKey("University of Texas at Arlington ", "tx"))
  expect(schoolKey("University of Texas at Arlington", "TX")).not.toBe(schoolKey("University of Texas at Arlington", "NJ"))
  expect(schoolKey("", "TX")).toBe("")
})
