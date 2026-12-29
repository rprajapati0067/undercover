// A stand-in for supabase.auth in the unit tests: one handler, one password
import type { SignedInHandler } from "./handler";

type Listener = (event: string, session: Session | null) => void;
interface Session {
  access_token: string;
  expires_at: number; // seconds since 1970, as Supabase gives it
}

const HOUR = 3600;
const inSeconds = (seconds: number) => Math.floor(Date.now() / 1000) + seconds;
export const renewals: string[] = []; // each sign-in renewed, by its new token

export const PASSWORD = "right-password";
let session: Session | null = null;
let listeners: Listener[] = [];

const tell = (event: string) => {
  for (const listener of listeners) listener(event, session);
};

export const fakeSupabase = {
  auth: {
    getSession: () => Promise.resolve({ data: { session } }),
    onAuthStateChange: (listener: Listener) => {
      listeners.push(listener);
      return {
        data: {
          subscription: {
            unsubscribe: () => {
              listeners = listeners.filter((l) => l !== listener);
            },
          },
        },
      };
    },
    signInWithPassword: ({ password }: { email: string; password: string }) => {
      if (password !== PASSWORD)
        return Promise.resolve({ error: { message: "Invalid login" } });
      session = {
        access_token: "token-for-tests",
        expires_at: inSeconds(HOUR),
      };
      tell("SIGNED_IN");
      return Promise.resolve({ error: null });
    },
    refreshSession: () => {
      const token = `renewed-token-${String(renewals.length + 1)}`;
      renewals.push(token);
      session = { access_token: token, expires_at: inSeconds(HOUR) };
      tell("TOKEN_REFRESHED");
      return Promise.resolve({ data: { session }, error: null });
    },
    signOut: () => {
      session = null;
      tell("SIGNED_OUT");
      return Promise.resolve({ error: null });
    },
  },
};

// Sign in for a test, with the minutes left on the sign-in
export function signInForTest(signedIn = true, minutesLeft = 60) {
  session = signedIn
    ? {
        access_token: "token-for-tests",
        expires_at: inSeconds(minutesLeft * 60),
      }
    : null;
  renewals.length = 0;
}

export const dana: SignedInHandler = {
  handler_id: "HND-01",
  name: "Dana Whitfield",
  role: "Senior Claims Handler",
  email: "dana.whitfield@undercover.example",
  can_approve_over_limit: true,
};

export const marcus: SignedInHandler = {
  handler_id: "HND-02",
  name: "Marcus Oyelaran",
  role: "Claims Handler",
  email: "marcus.oyelaran@undercover.example",
  can_approve_over_limit: false,
};
