import { useCallback, useState } from "react";

const CLOSED = "undercover-copilot-closed";

// Open the first time, then as the handler last left it in this browser
export function useCopilotOpen() {
  const [open, setOpen] = useState(() => localStorage.getItem(CLOSED) === null);
  const choose = useCallback((value: boolean) => {
    if (value) localStorage.removeItem(CLOSED);
    else localStorage.setItem(CLOSED, "1");
    setOpen(value);
  }, []);
  return [open, choose] as const;
}
