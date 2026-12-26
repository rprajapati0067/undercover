import type { Handler } from "./api";
import { usePoll } from "./usePoll";

// A handler's name from their id, or who else proposed or changed something
export function useNames() {
  const handlers = usePoll<Handler[]>("/api/handlers");
  return (id: string | null) => {
    if (id === null) return "-";
    if (id === "seed") return "Our team";
    if (id === "improver") return "The improver";
    return handlers.data?.find((h) => h.handler_id === id)?.name ?? id;
  };
}
