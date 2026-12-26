import { useState } from "react";
import { supabase } from "./supabase";

export function SignIn() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);

  const signIn = () => {
    setBusy(true);
    supabase.auth
      .signInWithPassword({ email, password })
      .then(({ error }) => {
        setFailed(error !== null);
      })
      .catch(() => {
        setFailed(true);
      })
      .finally(() => {
        setBusy(false);
      });
  };

  return (
    <main className="signin">
      <form
        className="panel"
        onSubmit={(event) => {
          event.preventDefault();
          signIn();
        }}
        aria-labelledby="signin-heading"
      >
        <p className="brand">
          UnderCover <span className="tagline">claims desk</span>
        </p>
        <h1 id="signin-heading">Sign in</h1>
        <p className="muted">Use your UnderCover email address and password.</p>
        <label>
          Email address
          <input
            type="email"
            autoComplete="username"
            required
            value={email}
            onChange={(e) => {
              setEmail(e.target.value);
            }}
          />
        </label>
        <label>
          Password
          <input
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => {
              setPassword(e.target.value);
            }}
          />
        </label>
        <button type="submit" disabled={busy}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
        {failed && (
          <p className="alert" role="alert">
            Those details didn't work. Check your email address and password,
            and try again.
          </p>
        )}
      </form>
    </main>
  );
}
