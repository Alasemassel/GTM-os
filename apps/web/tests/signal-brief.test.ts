import { expect, test } from "bun:test"

import { briefSignal, plainText, splitHeadline } from "../src/lib/signal-brief"

const gn = (title: string, company = "Wasat") => ({
  title, company, signal_type: "news",
  description: `<a href="https://news.google.com/x" target="_blank">${splitHeadline(title).headline}</a>&nbsp;&nbsp;<font color="#6f6f6f">${splitHeadline(title).publisher}</font>`,
})

test("RSS HTML becomes plain text", () => {
  expect(plainText('<a href="x">SP Funds &amp; Co</a>&nbsp;&nbsp;<font>Moomoo</font>')).toBe("SP Funds & Co Moomoo")
  expect(plainText(null)).toBe("")
})

test("headline and publisher split on the last ' - '", () => {
  expect(splitHeadline("Wahed Invest – A Detailed Review (2026) - Islamic Finance Guru"))
    .toEqual({ headline: "Wahed Invest – A Detailed Review (2026)", publisher: "Islamic Finance Guru" })
  expect(splitHeadline("No publisher here")).toEqual({ headline: "No publisher here", publisher: "" })
})

test("a Google News description that repeats the headline is dropped", () => {
  expect(briefSignal(gn("Amana Brings 40 Years of Halal Investing to ETFs - ETF.com")).summary).toBe("")
})

test("topics: competitor, event, campus, community, employers, crypto, market", () => {
  expect(briefSignal(gn("SP Funds S&P 500 Sharia ETF (SPUS) Holdings - Business Insider", "SP Funds")).topic).toBe("competitor")
  expect(briefSignal(gn("12th African Islamic Finance Summit to Be Held in Mauritius - X")).topic).toBe("event")
  expect(briefSignal(gn("Muslim Student Association Elects New Leadership for 2026–2027 - York College")).topic).toBe("campus")
  expect(briefSignal(gn("Texas Education Official Wants Muslim Student Associations Off Public Campuses - Dallas Express")).topic).toBe("community")
  expect(briefSignal(gn("States set auto-IRA deadlines for small employers - Plan Sponsor")).topic).toBe("employers")
  expect(briefSignal(gn("Malaysia's first Shariah-compliant Bitcoin ETF debuts - CoinDesk")).topic).toBe("crypto")
  expect(briefSignal(gn("Halal Investing in the USA: The Complete Guide (2026) - Islamic Finance Guru")).topic).toBe("market")
  expect(briefSignal(gn("Something unrelated happened - Paper")).topic).toBe("news")
  // "fund" must be a word: a fundraiser story is not a market trend.
  expect(briefSignal(gn("Chipotle Clarifies Giving Rules After Muslim Fundraiser Claims - Yahoo")).topic).toBe("news")
})
