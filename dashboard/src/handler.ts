import { createContext, useContext } from "react";

export interface SignedInHandler {
  handler_id: string;
  name: string;
  role: string;
  email: string;
  can_approve_over_limit: boolean;
}

export const HandlerContext = createContext<SignedInHandler | null>(null);

export function useHandler(): SignedInHandler {
  const handler = useContext(HandlerContext);
  if (!handler) throw new Error("useHandler needs a signed-in handler");
  return handler;
}

export const OVER_LIMIT_ONLY =
  "Only a handler who can approve payouts over the limit can do this.";
