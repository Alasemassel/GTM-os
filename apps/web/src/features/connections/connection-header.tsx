import type { ReactNode } from "react"

export function ConnectionHeader({ children }: { children?: ReactNode }) {
  return <header className="gtm-connection-header">
    <img src="/wasat-mark.svg" width="34" height="34" alt="" />
    <strong>GTM OS</strong>
    {children}
  </header>
}
