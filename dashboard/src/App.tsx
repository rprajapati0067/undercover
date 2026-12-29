import { useEffect, useState } from "react";
import { getJson, setAccessToken } from "./api";
import { ClaimPage } from "./ClaimPage";
import { ConfigurationPage } from "./ConfigurationPage";
import { Copilot, CopilotTab } from "./copilot/Copilot";
import { useCopilotOpen } from "./copilot/useCopilotOpen";
import { EvaluationPage } from "./EvaluationPage";
import { ImprovementPage } from "./ImprovementPage";
import { QueuePage } from "./QueuePage";
import { ScoreboardPage } from "./ScoreboardPage";
import { SettingsPage } from "./SettingsPage";
import { HandlerContext, type SignedInHandler } from "./handler";
import { SignIn } from "./SignIn";
import { supabase } from "./supabase";
import "./styles.css";

function useHash() {
  const [hash, setHash] = useState(window.location.hash);
  useEffect(() => {
    const update = () => {
      setHash(window.location.hash);
    };
    window.addEventListener("hashchange", update);
    return () => {
      window.removeEventListener("hashchange", update);
    };
  }, []);
  return hash;
}

function Page({ hash }: Readonly<{ hash: string }>) {
  const claim = /^#\/claims\/([\w-]+)$/.exec(hash);
  if (claim) return <ClaimPage claimId={claim[1]} />;
  const evaluation = /^#\/scoreboard\/(\d+)$/.exec(hash);
  if (evaluation) return <EvaluationPage runId={evaluation[1]} />;
  if (hash === "#/scoreboard") return <ScoreboardPage />;
  if (hash === "#/configuration") return <ConfigurationPage />;
  if (hash === "#/improvement") return <ImprovementPage />;
  if (hash === "#/settings") return <SettingsPage />;
  return <QueuePage />;
}

const PAGES = [
  ["#/", "Queue"],
  ["#/scoreboard", "Scoreboard"],
  ["#/configuration", "Configuration"],
  ["#/improvement", "Improvement"],
  ["#/settings", "Settings"],
] as const;

function current(hash: string) {
  if (hash.startsWith("#/scoreboard")) return "#/scoreboard";
  const page = PAGES.find(([href]) => href !== "#/" && href === hash);
  return page ? page[0] : "#/";
}

// The session's token: undefined while it loads, null when signed out
function useToken() {
  const [token, setToken] = useState<string | null>();
  useEffect(() => {
    const keep = (value: string | null) => {
      setAccessToken(value);
      setToken(value);
    };
    void supabase.auth.getSession().then(({ data }) => {
      keep(data.session?.access_token ?? null);
    });
    const { data } = supabase.auth.onAuthStateChange((_event, session) => {
      keep(session?.access_token ?? null);
    });
    return () => {
      data.subscription.unsubscribe();
    };
  }, []);
  return token;
}

function useSignedInHandler(token: string | null | undefined) {
  const [found, setFound] = useState<{
    token: string;
    handler: SignedInHandler | null;
  }>();
  useEffect(() => {
    if (!token) return;
    getJson<SignedInHandler>("/api/me")
      .then((handler) => {
        setFound({ token, handler });
      })
      .catch(() => {
        setFound({ token, handler: null });
      });
  }, [token]);
  if (!token || found?.token !== token) return { handler: null, failed: false };
  return { handler: found.handler, failed: found.handler === null };
}

const signOut = () => {
  void supabase.auth.signOut();
};

export function App() {
  const token = useToken();
  const { handler, failed } = useSignedInHandler(token);
  if (token === undefined) return <p className="muted page-note">Loading…</p>;
  if (token === null) return <SignIn />;
  if (failed)
    return (
      <div className="page-note">
        <p className="alert">
          You're signed in, but not as one of our claims handlers. Sign out and
          sign in with your UnderCover account.
        </p>
        <button type="button" onClick={signOut}>
          Sign out
        </button>
      </div>
    );
  if (!handler) return <p className="muted page-note">Signing you in…</p>;
  return (
    <HandlerContext value={handler}>
      <Desk handler={handler} />
    </HandlerContext>
  );
}

function Desk({ handler }: Readonly<{ handler: SignedInHandler }>) {
  const hash = useHash();
  const [copilotOpen, setCopilotOpen] = useCopilotOpen();
  return (
    <div className={copilotOpen ? "desk with-copilot" : "desk"}>
      <div className="desk-page">
        <header className="topbar">
          <a className="brand" href="#/">
            UnderCover <span className="tagline">claims desk</span>
          </a>
          <nav aria-label="Main">
            {PAGES.map(([href, name]) => (
              <a
                key={href}
                href={href}
                aria-current={current(hash) === href ? "page" : undefined}
              >
                {name}
              </a>
            ))}
          </nav>
          <div className="who">
            <span>
              {handler.name} <span className="muted">· {handler.role}</span>
            </span>
            <button type="button" className="secondary" onClick={signOut}>
              Sign out
            </button>
          </div>
        </header>
        <main>
          <Page hash={hash} />
        </main>
      </div>
      {copilotOpen ? (
        <Copilot
          handler={handler}
          onClose={() => {
            setCopilotOpen(false);
          }}
        />
      ) : (
        <CopilotTab
          onOpen={() => {
            setCopilotOpen(true);
          }}
        />
      )}
    </div>
  );
}
