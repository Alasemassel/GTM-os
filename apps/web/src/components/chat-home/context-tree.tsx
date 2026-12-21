/** What the agent can see in this workspace, as a File Tree: companies and people, workbooks and audiences with counts. */
import { useQuery } from "@tanstack/react-query"
import { Building2, Table2, Target, Users } from "lucide-react"
import { FileTree, FileTreeFile, FileTreeFolder } from "@/components/ai-elements/file-tree"
import { useAudiences } from "@/lib/hooks"
import { fetchRecordPage, type RecordKind } from "@/lib/records"
import { fetchWorkbooks } from "@/lib/workbook-api"
import { getActiveWorkspace } from "@/lib/auth"

const MAX = 8

export function ContextTree() {
  const count = (kind: RecordKind) => ({ queryKey: ["records", kind, "count", getActiveWorkspace()], staleTime: 30_000,
    queryFn: ({ signal }: { signal: AbortSignal }) => fetchRecordPage(kind, { limit: 1 }, signal).then(p => p.total) })
  const companies = useQuery(count("company"))
  const people = useQuery(count("person"))
  const workbooks = useQuery({ queryKey: ["workbooks", "chat-context", getActiveWorkspace()], queryFn: fetchWorkbooks, staleTime: 30_000 })
  const audiences = useAudiences()
  const wbs = workbooks.data?.workbooks ?? []
  const auds = audiences.data ?? []
  const more = (n: number, at: string) => n > MAX ? <FileTreeFile path={`${at}/more`} name={`… ${n - MAX} more`} icon={<span />} /> : null
  const n = (v: number | undefined) => v ?? "…"
  return (
    <FileTree aria-label="Workspace context" defaultExpanded={new Set(["ws"])} className="mt-2 text-xs">
      <FileTreeFolder path="ws" name="Workspace">
        <FileTreeFolder path="ws/records" name="Records">
          <FileTreeFile path="ws/records/companies" name={`Companies (${n(companies.data)})`} icon={<Building2 className="size-4" />} />
          <FileTreeFile path="ws/records/people" name={`People (${n(people.data)})`} icon={<Users className="size-4" />} />
        </FileTreeFolder>
        <FileTreeFolder path="ws/workbooks" name={`Workbooks (${n(workbooks.data?.total)})`}>
          {wbs.slice(0, MAX).map(w => <FileTreeFile key={w.id} path={`ws/workbooks/${w.id}`} name={w.name} icon={<Table2 className="size-4" />} />)}
          {more(wbs.length, "ws/workbooks")}
        </FileTreeFolder>
        <FileTreeFolder path="ws/audiences" name={`Audiences (${audiences.data ? auds.length : "…"})`}>
          {auds.slice(0, MAX).map(a => <FileTreeFile key={a.id} path={`ws/audiences/${a.id}`} name={`${a.name} (${a.member_count})`} icon={<Target className="size-4" />} />)}
          {more(auds.length, "ws/audiences")}
        </FileTreeFolder>
      </FileTreeFolder>
    </FileTree>
  )
}
