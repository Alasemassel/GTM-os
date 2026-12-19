import { useMemo } from "react"
import { useAuth } from "@/lib/auth-context"
import { draftScope } from "@/lib/offline"

export const OFFLINE_ACTIONS = "Activating, sending and enrolling need a connection."
export const publicDemo = import.meta.env.VITE_PUBLIC_DEMO === "true"

/** The device's unsaved-draft scope for the signed-in account and workspace. */
export function useDraftScope() {
  const { user, activeWorkspaceId } = useAuth()
  return useMemo(() => draftScope(user?.id ?? "", activeWorkspaceId ?? ""), [user?.id, activeWorkspaceId])
}

// Consent options (spec §4): consent_basis on the sequence, consent_source on enroll.
export const CONSENT_BASES = ["existing_customer", "opt_in", "event", "legitimate_interest", "other"]
export const CONSENT_SOURCES = ["existing_customer", "opt_in", "event", "other"]

export function fmtConsent(v: string) {
  return v.replace(/_/g, " ")
}

// ── Page ──────────────────────────────────────────────────────────────────

export type AccountBrief = {
  workspace: string; name: string; draft: string; source: string
  companyId?: string; savedDraft?: boolean; checkedAt?: string
}
