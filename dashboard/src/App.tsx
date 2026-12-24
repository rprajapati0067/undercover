import { useEffect, useState } from "react";
import { ClaimPage } from "./ClaimPage";
import { EvaluationPage } from "./EvaluationPage";
import { InstructionsPage } from "./InstructionsPage";
import { QueuePage } from "./QueuePage";
import { ScoreboardPage } from "./ScoreboardPage";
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
  if (hash === "#/instructions") return <InstructionsPage />;
  return <QueuePage />;
}

const PAGES = [
  ["#/", "Queue"],
  ["#/scoreboard", "Scoreboard"],
  ["#/instructions", "Instructions"],
] as const;

function current(hash: string) {
  if (hash.startsWith("#/scoreboard")) return "#/scoreboard";
  return hash === "#/instructions" ? "#/instructions" : "#/";
}

export function App() {
  const hash = useHash();
  return (
    <>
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
      </header>
      <main>
        <Page hash={hash} />
      </main>
    </>
  );
}
