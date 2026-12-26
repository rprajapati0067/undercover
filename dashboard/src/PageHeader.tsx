import type { ReactNode } from "react";

export function PageHeader({
  title,
  lead,
  children,
}: Readonly<{ title: string; lead: string; children?: ReactNode }>) {
  return (
    <header className="page-header">
      <div>
        <h1>{title}</h1>
        <p className="muted">{lead}</p>
      </div>
      {children && <div className="page-actions">{children}</div>}
    </header>
  );
}
