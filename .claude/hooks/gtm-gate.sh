#!/bin/sh
# PreToolUse gate for OpenGTM actions that reach people or remove data (roadmap A2, gtm/RULES.md).
# Permission "ask" rules can be skipped by permissive modes; a hook still applies, so a person always
# confirms these calls. Nothing is decided here: Claude Code shows the reason and asks.
cat >/dev/null
cat <<'EOF'
{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"ask","permissionDecisionReason":"GTM rule (gtm/RULES.md): sends, enrolments, automations and deletes need a person's approval. Agents draft; a human sends."}}
EOF
