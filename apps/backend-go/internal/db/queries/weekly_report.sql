-- Weekly Discord report (internal/signalnotify): run inside tenancy.InWorkspace.

-- name: ReportCompaniesAddedSince :one
SELECT count(*)::bigint FROM company_entities
WHERE workspace_id = current_setting('app.workspace_id', true)
  AND first_seen >= @cutoff::timestamp;

-- name: ReportWorkbookRows :many
SELECT name, COALESCE(total_rows, 0)::bigint AS total_rows FROM workbooks
WHERE workspace_id = current_setting('app.workspace_id', true)
  AND lower(name) = ANY(@names::text[])
ORDER BY name;

-- name: ReportAudienceSizes :many
SELECT name, member_count FROM audiences
WHERE workspace_id = current_setting('app.workspace_id', true)
ORDER BY member_count DESC, name;

-- name: ReportDraftSequences :one
SELECT count(*)::bigint FROM outreach_sequences
WHERE workspace_id = current_setting('app.workspace_id', true) AND status = 'draft';

-- name: ReportEnrichmentRunsSince :one
SELECT count(*)::bigint FROM jobs
WHERE workspace_id = @workspace_id::text AND type = 'run_workbook' AND status = 'completed'
  AND completed_at >= @cutoff::timestamp;

-- name: ReportWebhookSaved :one
-- Whether the current workspace saved a Discord webhook (scheduler; the value stays encrypted).
SELECT EXISTS (SELECT 1 FROM workspace_settings
  WHERE workspace_id = current_setting('app.workspace_id', true)
    AND key = 'DISCORD_WEBHOOK_URL' AND value <> '')::bool;

-- name: JobExistsByFireKey :one
-- Any job ever queued under fire_key, whatever its status (one weekly report per workspace and week).
SELECT EXISTS (SELECT 1 FROM jobs WHERE fire_key = @fire_key::text)::bool;

-- name: ListWorkspaceIDs :many
SELECT id FROM workspaces ORDER BY id;
