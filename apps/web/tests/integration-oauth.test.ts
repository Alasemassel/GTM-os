import { describe, expect, test } from "bun:test"
import { oauthResult } from "../src/features/settings/integration-oauth"

describe("oauthResult", () => {
  test("connected names the integration", () => {
    expect(oauthResult(new URLSearchParams("tab=integrations&connected=sheets"), { sheets: "Google Sheets" })).toEqual({ ok: true, message: "Google Sheets connected" })
  })
  test("known and unknown errors", () => {
    expect(oauthResult(new URLSearchParams("oauth_error=denied"))).toEqual({ ok: false, message: "The sign-in was cancelled." })
    expect(oauthResult(new URLSearchParams("oauth_error=<script>"))?.message).toBe("The sign-in failed. Try again.")
  })
  test("nothing to report", () => {
    expect(oauthResult(new URLSearchParams("tab=integrations"))).toBeNull()
  })
})
