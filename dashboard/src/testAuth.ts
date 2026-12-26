// A stand-in for supabase.auth in the unit tests: one handler, one password
import type { SignedInHandler } from "./handler";

type Listener = (event: string, session: Session | null) => void;
interface Session {
  access_token: string;
}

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
      session = { access_token: "token-for-tests" };
      tell("SIGNED_IN");
      return Promise.resolve({ error: null });
    },
    signOut: () => {
      session = null;
      tell("SIGNED_OUT");
      return Promise.resolve({ error: null });
    },
  },
};

export function signInForTest(signedIn = true) {
  session = signedIn ? { access_token: "token-for-tests" } : null;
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
