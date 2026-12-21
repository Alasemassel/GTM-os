/**
 * Chat composer: auto-growing textarea with a `/` command menu. Enter sends, Shift+Enter breaks a line;
 * in the menu ↑/↓ move, Enter/Tab pick and Esc closes.
 */
import { forwardRef, useEffect, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState } from "react"
import { useNavigate } from "react-router-dom"
import { ChevronDown, CornerDownLeft, FolderTree, Slash } from "lucide-react"
import { cn } from "@/lib/utils"
import {
  PromptInput, PromptInputActionMenu, PromptInputActionMenuContent, PromptInputActionMenuItem, PromptInputActionMenuTrigger,
  PromptInputButton, PromptInputFooter, PromptInputSubmit, PromptInputTextarea, PromptInputTools,
} from "@/components/ai-elements/prompt-input"
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuLabel, DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuTrigger,
} from "@/components/ui-radix/dropdown-menu"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { EFFORTS, modelLabel, showsEffort, type AiModel, type Effort } from "@/lib/ai-usage"
import { matchCommands, placeholderRange, SLASH_COMMANDS, type ChatAction, type SlashCommand } from "./commands"
import { ContextTree } from "./context-tree"

export interface ComposerHandle { focus: () => void; apply: (action: ChatAction) => void }

interface ComposerProps {
  value: string
  onChange: (value: string) => void
  onSend: (text?: string) => void
  onStop: () => void
  isLoading: boolean
  variant: "hero" | "dock"
  /** Set in Claude Code mode: per-chat model and effort pickers. */
  claude?: { models: AiModel[]; model: string; effort: Effort; onModel: (id: string) => void; onEffort: (e: Effort) => void }
}

export const Composer = forwardRef<ComposerHandle, ComposerProps>(function Composer(
  { value, onChange, onSend, onStop, isLoading, variant, claude }, ref,
) {
  const navigate = useNavigate()
  const textarea = useRef<HTMLTextAreaElement>(null)
  const [active, setActive] = useState(0)
  const [dismissed, setDismissed] = useState<string | null>(null)
  // Selection to apply once a filled-in template has rendered.
  const pendingSelection = useRef<[number, number] | null>(null)

  const slash = /^\/(\S*)$/.exec(value)
  const matches = useMemo(() => (slash ? matchCommands(slash[1]) : []), [slash?.[1]]) // eslint-disable-line react-hooks/exhaustive-deps
  const menuOpen = !!slash && matches.length > 0 && dismissed !== value
  useEffect(() => { setActive(0) }, [slash?.[1]])

  // Grow with content up to the CSS max-height; place a pending selection.
  useLayoutEffect(() => {
    const el = textarea.current
    if (!el) return
    el.style.height = "auto"
    el.style.height = `${el.scrollHeight}px`
    const range = pendingSelection.current
    if (range) {
      pendingSelection.current = null
      el.focus()
      el.setSelectionRange(range[0], range[1])
    }
  }, [value])

  const apply = (action: ChatAction) => {
    if (action.kind === "go") { onChange(""); navigate(action.to); return }
    if (action.run) { onSend(action.text); return }
    pendingSelection.current = placeholderRange(action.text) ?? [action.text.length, action.text.length]
    onChange(action.text)
  }
  const pick = (command: SlashCommand) => apply(command.action)

  useImperativeHandle(ref, () => ({ focus: () => textarea.current?.focus(), apply }))

  // Capture phase: runs before PromptInputTextarea's Enter-to-submit. While the menu is open the submit
  // button is disabled, so its Enter handler does nothing and Enter picks the command instead.
  const onKeyDownCapture = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (menuOpen) {
      const handled = ["ArrowDown", "ArrowUp", "Enter", "Tab", "Escape"].includes(event.key)
      if (handled) { event.preventDefault(); event.stopPropagation() }
      if (event.key === "ArrowDown") setActive(i => (i + 1) % matches.length)
      if (event.key === "ArrowUp") setActive(i => (i - 1 + matches.length) % matches.length)
      if (event.key === "Enter" || event.key === "Tab") pick(matches[active])
      if (event.key === "Escape") setDismissed(value)
      return
    }
    // Tab to the next [placeholder] while filling a template.
    if (event.key !== "Tab" || event.shiftKey) return
    const el = event.currentTarget
    const rest = value.slice(el.selectionEnd)
    const range = placeholderRange(rest)
    if (!range) return
    event.preventDefault()
    el.setSelectionRange(el.selectionEnd + range[0], el.selectionEnd + range[1])
  }

  let lastGroup = ""
  const hero = variant === "hero"

  return (
    <div className={cn("gtm-composer relative w-full", hero ? "max-w-2xl" : "max-w-3xl")}>
      {menuOpen && (
        <div id="gtm-slash-menu" role="listbox" aria-label="Commands"
          className={cn("gtm-slash-menu absolute inset-x-0 z-30 max-h-[340px] overflow-y-auto rounded-md border bg-popover p-1 text-popover-foreground shadow-md",
            hero ? "top-full mt-2" : "bottom-full mb-2")}>
          {matches.map((command, i) => {
            const header = command.group !== lastGroup ? (lastGroup = command.group) : null
            return (
              <div key={command.name}>
                {header && <div className="px-2.5 pt-2 pb-1 text-xs font-medium tracking-wide text-muted-foreground uppercase">{header}</div>}
                <button type="button" role="option" id={`gtm-slash-${command.name}`} aria-selected={i === active}
                  onMouseEnter={() => setActive(i)} onMouseDown={e => e.preventDefault()} onClick={() => pick(command)}
                  className={cn("flex w-full items-center gap-3 rounded-sm px-2 py-1.5 text-left", i === active && "bg-[var(--gtm-chat-hover)]")}>
                  <span className="gtm-slash-icon flex size-8 shrink-0 items-center justify-center rounded-md">
                    <command.icon className="size-4" aria-hidden="true" />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block text-[14px] font-medium text-foreground">
                      <span className="text-muted-foreground">/</span>{command.name}
                      <span className="ml-2 font-normal text-muted-foreground">{command.label}</span>
                    </span>
                    <span className="block truncate text-[12px] text-muted-foreground">{command.hint}</span>
                  </span>
                  {i === active && <CornerDownLeft className="size-3.5 text-muted-foreground" aria-hidden="true" />}
                </button>
              </div>
            )
          })}
        </div>
      )}

      <PromptInput onSubmit={() => { if (!menuOpen) onSend() }}
        className="bg-background">
        <PromptInputTextarea
          ref={textarea}
          value={value}
          onChange={e => { onChange(e.target.value); setDismissed(null) }}
          onKeyDownCapture={onKeyDownCapture}
          placeholder={isLoading ? "Queue a follow-up…" : hero ? "Message the assistant…" : "Reply…"}
          aria-label="Message GTM OS"
          aria-controls={menuOpen ? "gtm-slash-menu" : undefined}
          aria-activedescendant={menuOpen ? `gtm-slash-${matches[active]?.name}` : undefined}
          className={cn(hero ? "min-h-[76px] max-h-[240px]" : "min-h-12 max-h-[200px]")}
        />
        <PromptInputFooter>
          <PromptInputTools className="min-w-0 flex-wrap">
            <PromptInputActionMenu>
              <PromptInputActionMenuTrigger aria-label="Commands">
                <Slash aria-hidden="true" /> Commands
              </PromptInputActionMenuTrigger>
              <PromptInputActionMenuContent>
                <PromptInputActionMenuItem onClick={() => { onChange("/"); setDismissed(null); textarea.current?.focus() }}>
                  <Slash aria-hidden="true" /> Type a command…
                </PromptInputActionMenuItem>
                {SLASH_COMMANDS.map(c => (
                  <PromptInputActionMenuItem key={c.name} onClick={() => pick(c)}>
                    <c.icon aria-hidden="true" /> {c.label}
                  </PromptInputActionMenuItem>
                ))}
              </PromptInputActionMenuContent>
            </PromptInputActionMenu>
            <Popover>
              <PopoverTrigger render={<PromptInputButton aria-label="Context the agent can see" />}>
                <FolderTree aria-hidden="true" /> Context
              </PopoverTrigger>
              <PopoverContent side="top" align="start" className="w-72 max-w-[calc(100vw-2rem)]">
                <div className="text-xs font-medium text-muted-foreground">What the agent can read this turn</div>
                <ContextTree />
              </PopoverContent>
            </Popover>
            {claude && <>
              {/* Anchored dropdown menu (the AI Elements ModelSelector is a command-palette dialog). */}
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <PromptInputButton aria-label="Model" disabled={isLoading}>
                    {modelLabel(claude.model, claude.models)} <ChevronDown aria-hidden="true" />
                  </PromptInputButton>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="start" side="top" className="min-w-64">
                  <DropdownMenuLabel className="text-xs text-muted-foreground">Model</DropdownMenuLabel>
                  <DropdownMenuRadioGroup value={claude.model} onValueChange={claude.onModel}>
                    {claude.models.map(m => (
                      <DropdownMenuRadioItem key={m.id} value={m.id} className="justify-between gap-4">
                        <span>{m.label}</span>
                        <span className="font-mono text-[11px] text-muted-foreground tabular-nums">${m.input_per_mtok}/${m.output_per_mtok} MTok</span>
                      </DropdownMenuRadioItem>
                    ))}
                  </DropdownMenuRadioGroup>
                </DropdownMenuContent>
              </DropdownMenu>
              {showsEffort(claude.model, claude.models) && <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <PromptInputButton aria-label="Effort" disabled={isLoading}>
                    {claude.effort} <ChevronDown aria-hidden="true" />
                  </PromptInputButton>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="start" side="top">
                  <DropdownMenuLabel className="text-xs text-muted-foreground">Effort</DropdownMenuLabel>
                  <DropdownMenuRadioGroup value={claude.effort} onValueChange={e => claude.onEffort(e as Effort)}>
                    {EFFORTS.map(e => <DropdownMenuRadioItem key={e} value={e}>{e}</DropdownMenuRadioItem>)}
                  </DropdownMenuRadioGroup>
                </DropdownMenuContent>
              </DropdownMenu>}
            </>}
          </PromptInputTools>
          {isLoading && !value.trim()
            ? <PromptInputSubmit status="streaming" aria-label="Stop generating" onClick={e => { e.preventDefault(); onStop() }} />
            : <PromptInputSubmit status="ready" disabled={!value.trim() || menuOpen} />}
        </PromptInputFooter>
      </PromptInput>
    </div>
  )
})
