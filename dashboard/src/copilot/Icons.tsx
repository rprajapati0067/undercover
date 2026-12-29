// Small line icons for the Copilot, drawn in the text's color
import type { ReactNode } from "react";
import { KIND_LABELS, type StepKind } from "./api";

function Icon({
  children,
  label,
}: Readonly<{ children: ReactNode; label?: string }>) {
  return (
    <svg
      className="icon"
      viewBox="0 0 24 24"
      width="16"
      height="16"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
    >
      {children}
    </svg>
  );
}

const PATHS: Record<StepKind, ReactNode> = {
  claims: (
    <>
      <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
      <path d="M14 3v5h5M9 13h6M9 17h4" />
    </>
  ),
  customers: (
    <>
      <circle cx="12" cy="8" r="4" />
      <path d="M4 21a8 8 0 0 1 16 0" />
    </>
  ),
  context: (
    <>
      <path d="M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2z" />
      <path d="M4 19V5M8 7h7" />
    </>
  ),
  work: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7v5l3 2" />
    </>
  ),
  memory: (
    <>
      <path d="M6 3h12v18l-6-4-6 4z" />
    </>
  ),
  action: (
    <>
      <path d="M13 2 4 14h7l-1 8 9-12h-7z" />
    </>
  ),
};

export function KindIcon({ kind }: Readonly<{ kind: StepKind }>) {
  return <Icon label={KIND_LABELS[kind]}>{PATHS[kind]}</Icon>;
}

// The Copilot's own mark, on its tab and at the top of the sidebar
export function CopilotIcon() {
  return (
    <Icon>
      <path d="M4 5h16v11H9l-5 4z" />
      <path d="M9 10h.01M12 10h.01M15 10h.01" />
    </Icon>
  );
}

export function CloseIcon() {
  return (
    <Icon>
      <path d="m9 6 6 6-6 6" />
    </Icon>
  );
}
