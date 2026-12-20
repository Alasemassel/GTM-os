import { SectionDisclosure } from "@/components/section-disclosure"
import { useState } from "react"
import { useLocation, useNavigate } from "react-router-dom"
import { useAuth } from "@/lib/auth-context"
import { toast } from "@/lib/notify"
import {
  Search as SearchIcon,
  Loader2, ArrowRight,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { useRole } from "@/lib/automation-hooks"
import { useCollect } from "@/lib/hooks"

const PRESETS = [
  { label: "MSAs in Texas", query: "Muslim Student Association Texas university" },
  { label: "Mosques with youth programs", query: "mosque young professionals youth program New Jersey" },
  { label: "Muslim professional associations", query: "Muslim professional association physicians lawyers" },
  { label: "Islamic schools", query: "Islamic school California" },
  { label: "Islamic finance events", query: "Islamic finance conference 2027 United States" },
  { label: "Halal-finance creators", query: "halal investing podcast YouTube" },
]

export default function SearchPage() {
  const { state } = useLocation()
  const { activeWorkspaceId } = useAuth()
  const [query, setQuery] = useState<string>(() =>
    state?.workspace === activeWorkspaceId && typeof state?.companyQuery === "string" ? state.companyQuery : ""
  )
  const collect = useCollect()
  const { canEdit, isLoading, role } = useRole()
  const navigate = useNavigate()

  const startSearch = (q: string) => {
    if (collect.isPending || !canEdit) return
    collect.mutate({ query: q }, {
      onSuccess: (result) => {
        if (!result.ok) return
        toast.success(`Search started: "${q}" — tracking progress in Tasks`)
        setQuery("")
        navigate(`/agents/${result.job_id}`)
      },
      onError: (error) => toast.error(error.message || "Could not start search"),
    })
  }

  const handleSearch = () => {
    if (!query.trim()) return
    startSearch(query.trim())
  }

  return (
    <div className="mx-auto w-full max-w-2xl p-5 pt-[12vh] space-y-5">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Search</h1>
      </div>

      {!canEdit && !isLoading && (
        <p role="status" className="text-sm text-muted-foreground">
          {role === "unknown" ? "Could not verify search permissions. Refresh to try again." : "Starting a search requires editor access in this workspace."}
        </p>
      )}
      {/* Search Bar */}
      <div className="flex items-center gap-2">
        <div className="relative flex-1">
          <SearchIcon className="absolute left-3 top-3 size-4 text-muted-foreground" />
          <Input
            aria-label="Company search query" placeholder="Search companies across sources"
            disabled={!canEdit || collect.isPending}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && !e.nativeEvent.isComposing && handleSearch()}
            className="pl-9 h-10"
          />
        </div>
        <Button aria-label="Search" onClick={handleSearch} disabled={!canEdit || collect.isPending || !query.trim()}>
          {collect.isPending ? <Loader2 className="size-4 animate-spin" /> : <ArrowRight className="size-4" />}
        </Button>
      </div>

      {/* Presets */}
      <SectionDisclosure label="Example searches">
        <div className="grid gap-2 md:grid-cols-3">
          {PRESETS.map((preset) => (
            <Button
              variant="ghost"
              key={preset.query}
              title={preset.query} className="h-auto shrink justify-start whitespace-normal font-normal select-auto text-left text-inherit hover:text-inherit p-3 rounded-lg border border-border hover:bg-muted/50 transition-colors"
              disabled={!canEdit || collect.isPending}
              onClick={() => startSearch(preset.query)}
            >
              <div className="text-sm font-medium">{preset.label}</div>

            </Button>
          ))}
        </div>
      </SectionDisclosure>
    </div>
  )
}
