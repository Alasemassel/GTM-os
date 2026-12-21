// OAuth "Connect" for workspace integrations (server: /api/integrations/{id}/oauth/*).

export type OAuthProvider = { id: string; name: string; connectable: boolean; connected: boolean; account: string; env: string }

const ERRORS: Record<string, string> = {
  invalid_state: "The sign-in expired or was started in another browser. Try Connect again.",
  denied: "The sign-in was cancelled.",
  forbidden: "You no longer have permission to manage integrations here.",
  exchange_failed: "The provider refused the sign-in. Check the OAuth client settings and try again.",
}

// oauthResult turns the callback's ?connected= / ?oauth_error= into a toast, or null when neither is present.
export function oauthResult(params: URLSearchParams, names: Record<string, string> = {}): { ok: boolean; message: string } | null {
  const connected = params.get("connected")
  if (connected) return { ok: true, message: `${names[connected] ?? connected} connected` }
  const error = params.get("oauth_error")
  if (error) return { ok: false, message: ERRORS[error] ?? "The sign-in failed. Try again." }
  return null
}
