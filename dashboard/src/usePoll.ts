import { useCallback, useEffect, useState } from "react";
import { getJson } from "./api";

export const POLL_MS = 2000;

export interface Poll<T> {
  data: T | undefined;
  failed: boolean;
  refresh: () => void;
}

export function usePoll<T>(path: string): Poll<T> {
  const [data, setData] = useState<T>();
  const [failed, setFailed] = useState(false);
  const [tick, setTick] = useState(0);
  const refresh = useCallback(() => {
    setTick((n) => n + 1);
  }, []);

  useEffect(() => {
    let live = true;
    const load = () => {
      getJson<T>(path)
        .then((value) => {
          if (live) {
            setData(value);
            setFailed(false);
          }
        })
        .catch(() => {
          if (live) setFailed(true);
        });
    };
    load();
    const timer = setInterval(load, POLL_MS);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, [path, tick]);

  return { data, failed, refresh };
}
