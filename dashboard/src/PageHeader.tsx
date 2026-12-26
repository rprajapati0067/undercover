import type { ReactNode } from "react";

// Every page opens the same way: a way back where there is one, the title,
// a line on what the page is for, and the page's own actions on the right
export function PageHeader({
  title,
  lead,
  back,
  children,
}: Readonly<{
  title: ReactNode;
  lead?: ReactNode;
  back?: { href: string; label: string };
  children?: ReactNode;
}>) {
  return (
    <header className="page-header">
      <div>
        {back && (
          <p className="back">
            <a href={back.href}>{back.label}</a>
          </p>
        )}
        <h1>{title}</h1>
        {lead && <p className="muted">{lead}</p>}
      </div>
      {children && <div className="page-actions">{children}</div>}
    </header>
  );
}
