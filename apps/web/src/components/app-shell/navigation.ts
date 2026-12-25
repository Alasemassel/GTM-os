import {
  Activity, Archive, BarChart3, BellRing, Bot, BrainCircuit, Building2, CalendarCheck, Database, LayoutTemplate, ListFilter,
  Compass, House, Megaphone, MessageSquare, Radar, Search, Send, Settings, Table2, TrendingUp, Users, Zap,
  type LucideIcon,
} from "lucide-react"

export interface NavigationPage { to: string; key: string; icon: LucideIcon; label: string }
export interface NavigationArea {
  id: string
  label: string
  icon: LucideIcon
  /** top: pinned entries above the areas; main: collapsible areas; footer: admin. */
  placement: "top" | "main" | "footer"
  pages: NavigationPage[]
}

/** The single source of navigation: nine entries, seven of them task areas. */
export const NAVIGATION_AREAS: NavigationArea[] = [
  { id: "home", label: "Home", icon: House, placement: "top", pages: [
    { to: "/overview", key: "d", icon: House, label: "Overview" },
  ] },
  { id: "assistant", label: "Assistant", icon: MessageSquare, placement: "top", pages: [
    { to: "/chat", key: "h", icon: MessageSquare, label: "Assistant" },
  ] },
  { id: "agents", label: "Agents", icon: BrainCircuit, placement: "main", pages: [
    { to: "/hyko-agents", key: "q", icon: BrainCircuit, label: "Agents" },
    { to: "/hyko-agents/week", key: "j", icon: CalendarCheck, label: "This week" },
    { to: "/hyko-agents/seo", key: "g", icon: TrendingUp, label: "SEO hub" },
  ] },
  { id: "find", label: "Find", icon: Compass, placement: "main", pages: [
    { to: "/search", key: "f", icon: Search, label: "Search" },
    { to: "/sources", key: "r", icon: Database, label: "Data sources" },
    { to: "/signals", key: "i", icon: Activity, label: "Signals" },
    { to: "/watches", key: "v", icon: Radar, label: "Watches" },
  ] },
  { id: "records", label: "Records", icon: Building2, placement: "main", pages: [
    { to: "/companies", key: "b", icon: Building2, label: "Companies" },
    { to: "/people", key: "e", icon: Users, label: "People" },
    { to: "/audiences", key: "a", icon: ListFilter, label: "Audiences" },
    { to: "/leads", key: "l", icon: Archive, label: "Legacy data" },
  ] },
  { id: "enrich", label: "Enrich", icon: Table2, placement: "main", pages: [
    { to: "/workbooks", key: "w", icon: Table2, label: "Workbooks" },
    { to: "/templates", key: "m", icon: LayoutTemplate, label: "Templates" },
    { to: "/agents", key: "t", icon: Bot, label: "Tasks" },
  ] },
  { id: "engage", label: "Engage", icon: Send, placement: "main", pages: [
    { to: "/outreach", key: "o", icon: Send, label: "Outreach" },
    { to: "/campaigns", key: "p", icon: Megaphone, label: "Campaigns" },
    { to: "/automations", key: "u", icon: Zap, label: "Automations" },
  ] },
  { id: "measure", label: "Measure", icon: BarChart3, placement: "main", pages: [
    { to: "/analytics", key: "y", icon: BarChart3, label: "Analytics" },
  ] },
  { id: "admin", label: "Admin", icon: Settings, placement: "footer", pages: [
    { to: "/settings", key: "s", icon: Settings, label: "Settings" },
    { to: "/agency", key: "k", icon: Building2, label: "Workspaces" },
  ] },
]

/** Notifications is a utility control (the bell), not part of an area. */
export const UTILITY_NAVIGATION: NavigationPage[] = [
  { to: "/notifications", key: "n", icon: BellRing, label: "Notifications" },
]
/** Routes that exist but deliberately belong to no area. */
export const AREALESS_ROUTES = ["/login", "/setup", "/notifications"]

export const ALL_NAVIGATION: NavigationPage[] = [...NAVIGATION_AREAS.flatMap(area => area.pages), ...UTILITY_NAVIGATION]
export const isNavigationActive = (pathname: string, destination: string) =>
  pathname === destination || pathname.startsWith(`${destination}/`)
export const getNavigationArea = (pathname: string) =>
  NAVIGATION_AREAS.find(area => area.pages.some(page => isNavigationActive(pathname, page.to)))
/** The page a path belongs to: the deepest match, so /hyko-agents/week is "This week", not "Agents". */
export const activeNavigation = (pathname: string, pages: NavigationPage[] = ALL_NAVIGATION) =>
  pages.filter(item => isNavigationActive(pathname, item.to)).sort((a, b) => b.to.length - a.to.length)[0]
export const getPageTitle = (pathname: string) => activeNavigation(pathname)?.label ?? "GTM OS"
/** First breadcrumb: the area name. Home and Assistant are not areas, so a page
 * under them (or under no area) falls back to "Workspace". */
export const getBreadcrumbRoot = (pathname: string) => {
  const area = getNavigationArea(pathname)
  return area && area.placement !== "top" ? area.label : "Workspace"
}

export const OPEN_COMMAND_MENU_EVENT = "opengtm:open-command-menu"
export const OPEN_SHORTCUTS_EVENT = "opengtm:open-shortcuts"

/** The sidebar's three tabs. Agents holds everything that runs on its own; Chat holds the Assistant and its history. */
export type SidebarTab = "apps" | "agents" | "chat"
export const AGENT_ROUTES = ["/hyko-agents", "/hyko-agents/week", "/hyko-agents/seo", "/agents", "/automations"]
export const tabForPath = (pathname: string): SidebarTab =>
  pathname === "/chat" || pathname.startsWith("/chat/") ? "chat"
    : AGENT_ROUTES.some(r => pathname === r || pathname.startsWith(`${r}/`)) ? "agents" : "apps"
