import type { ReactNode } from "react"

export function ConnectionHeader({ children }: { children?: ReactNode }) {
  return <header className="gtm-connection-header">
    <img src="/hyko-mark-light.svg" width="34" height="34" alt="" className="dark:hidden" /><img src="/hyko-mark-dark.svg" width="34" height="34" alt="" className="hidden dark:block" />
    <strong>GTM OS</strong>
    {children}
  </header>
}
