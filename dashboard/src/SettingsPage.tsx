import { useState } from "react";
import {
  type Handler,
  type Margins,
  money,
  sendJson,
  type Settings,
  type SettingsValues,
  when,
} from "./api";
import { ConfirmDialog } from "./ConfirmDialog";
import { OVER_LIMIT_ONLY, useHandler } from "./handler";
import { PageHeader } from "./PageHeader";
import { applyTheme, savedTheme, type Theme } from "./theme";
import { usePoll } from "./usePoll";

const MEASURES: [keyof Margins, string, string][] = [
  ["accuracy", "Accuracy", "points of accuracy, as a share"],
  ["grade", "Grade", "grade points, out of 3"],
  ["cost_per_claim", "Cost per claim", "a share of the old cost"],
  ["seconds_per_claim", "Time per claim", "a share of the old time"],
];

function values(settings: Settings): SettingsValues {
  const { approval_limit, objectives, noise, tolerance } = settings;
  const { spending_limit, claim_agents } = settings;
  return {
    approval_limit,
    objectives,
    noise,
    tolerance,
    spending_limit,
    claim_agents,
  };
}

function NumberField({
  label,
  value,
  step,
  unit,
  disabled,
  onChange,
}: Readonly<{
  label: string;
  value: number;
  step: number;
  unit: string;
  disabled: boolean;
  onChange: (value: number) => void;
}>) {
  return (
    <label className="setting">
      <span>{label}</span>
      <span className="setting-input">
        <input
          type="number"
          aria-label={label}
          step={step}
          min={0}
          value={value}
          disabled={disabled}
          onChange={(event) => {
            onChange(Number(event.target.value));
          }}
        />
        <span className="muted">{unit}</span>
      </span>
    </label>
  );
}

function MarginsTable({
  draft,
  disabled,
  change,
}: Readonly<{
  draft: SettingsValues;
  disabled: boolean;
  change: (kind: "noise" | "tolerance", key: keyof Margins, v: number) => void;
}>) {
  return (
    <table aria-label="Noise and tolerance">
      <thead>
        <tr>
          <th scope="col">Measure</th>
          <th scope="col" className="number">
            Noise
          </th>
          <th scope="col" className="number">
            Tolerance
          </th>
          <th scope="col">Compared as</th>
        </tr>
      </thead>
      <tbody>
        {MEASURES.map(([key, name, unit]) => (
          <tr key={key}>
            <th scope="row">{name}</th>
            {(["noise", "tolerance"] as const).map((kind) => (
              <td key={kind} className="number">
                <input
                  type="number"
                  step={0.01}
                  min={0}
                  aria-label={`${name} ${kind}`}
                  value={draft[kind][key]}
                  disabled={disabled}
                  onChange={(event) => {
                    change(kind, key, Number(event.target.value));
                  }}
                />
              </td>
            ))}
            <td className="muted">{unit}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Appearance() {
  const [theme, setTheme] = useState<Theme>(savedTheme);
  const choices: [Theme, string][] = [
    ["light", "Light"],
    ["dark", "Dark"],
    ["system", "Same as this computer"],
  ];
  return (
    <section className="panel" aria-labelledby="appearance-heading">
      <h2 id="appearance-heading">Appearance</h2>
      <p className="muted">Kept in this browser only.</p>
      <div
        className="choices"
        role="radiogroup"
        aria-labelledby="appearance-heading"
      >
        {choices.map(([value, name]) => (
          <label key={value}>
            <input
              type="radio"
              name="theme"
              value={value}
              checked={theme === value}
              onChange={() => {
                applyTheme(value);
                setTheme(value);
              }}
            />{" "}
            {name}
          </label>
        ))}
      </div>
    </section>
  );
}

function ModelsAllowed({ settings }: Readonly<{ settings: Settings }>) {
  return (
    <section className="panel" aria-labelledby="models-heading">
      <h2 id="models-heading">Models allowed</h2>
      <p className="muted">
        The models the claim agent may use. Set in{" "}
        <span className="mono">data/models.json</span>, not on this page.
      </p>
      <table aria-labelledby="models-heading">
        <thead>
          <tr>
            <th scope="col">Model</th>
            <th scope="col">Reasoning efforts</th>
            <th scope="col" className="number">
              Input, per million tokens
            </th>
            <th scope="col" className="number">
              Output, per million tokens
            </th>
          </tr>
        </thead>
        <tbody>
          {settings.models_allowed.map((m) => (
            <tr key={m.model}>
              <td className="mono">{m.model}</td>
              <td>{m.reasoning_efforts.join(", ")}</td>
              <td className="number mono">{money(m.input_price)}</td>
              <td className="number mono">{money(m.output_price)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function SettingsForm({
  settings,
  onSaved,
}: Readonly<{ settings: Settings; onSaved: (text: string) => void }>) {
  const handler = useHandler();
  const handlers = usePoll<Handler[]>("/api/handlers");
  const readOnly = !handler.can_approve_over_limit;
  const [draft, setDraft] = useState(() => values(settings));
  const [confirming, setConfirming] = useState(false);
  const [failed, setFailed] = useState("");
  const set = (changes: Partial<SettingsValues>) => {
    setDraft((d) => ({ ...d, ...changes }));
  };
  const changeMargin = (
    kind: "noise" | "tolerance",
    key: keyof Margins,
    value: number,
  ) => {
    setDraft((d) => ({ ...d, [kind]: { ...d[kind], [key]: value } }));
  };
  const save = () => {
    setConfirming(false);
    sendJson("PUT", "/api/settings", draft)
      .then(() => {
        onSaved("Saved. The new settings apply from now on.");
      })
      .catch((error: unknown) => {
        setFailed(
          `Not saved: ${error instanceof Error ? error.message : "try again"}`,
        );
      });
  };
  const changedBy =
    settings.changed_by === "seed"
      ? "our team at setup"
      : (handlers.data?.find((h) => h.handler_id === settings.changed_by)
          ?.name ?? settings.changed_by);
  const unchanged = JSON.stringify(draft) === JSON.stringify(values(settings));
  return (
    <form
      className="panel settings"
      aria-labelledby="settings-heading"
      onSubmit={(event) => {
        event.preventDefault();
        setConfirming(true);
      }}
    >
      <h2 id="settings-heading">Payouts and improvement</h2>
      <p className="muted">
        Last changed by {changedBy} on {when(settings.changed_at)}.
      </p>
      {readOnly && (
        <p className="notice">
          You can see these settings but not change them. {OVER_LIMIT_ONLY}
        </p>
      )}
      <fieldset disabled={readOnly}>
        <legend>Payouts</legend>
        <NumberField
          label="Approval limit"
          value={draft.approval_limit}
          step={50}
          unit="US dollars; a payout over it needs a sign-off"
          disabled={readOnly}
          onChange={(v) => {
            set({ approval_limit: v });
          }}
        />
      </fieldset>
      <fieldset disabled={readOnly}>
        <legend>Business objectives, on the held-out set</legend>
        <NumberField
          label="Lowest accuracy"
          value={draft.objectives.accuracy}
          step={0.05}
          unit="a share, from 0 to 1"
          disabled={readOnly}
          onChange={(v) => {
            set({ objectives: { ...draft.objectives, accuracy: v } });
          }}
        />
        <NumberField
          label="Lowest grade"
          value={draft.objectives.grade}
          step={0.1}
          unit="from 0 (F) to 3 (A)"
          disabled={readOnly}
          onChange={(v) => {
            set({ objectives: { ...draft.objectives, grade: v } });
          }}
        />
      </fieldset>
      <fieldset disabled={readOnly}>
        <legend>Noise and tolerance</legend>
        <p className="muted">
          A new version is kept when it meets the objectives, at least one
          measure improves by more than its noise and none gets worse by more
          than its tolerance.
        </p>
        <MarginsTable draft={draft} disabled={readOnly} change={changeMargin} />
      </fieldset>
      <fieldset disabled={readOnly}>
        <legend>Improvement rounds</legend>
        <NumberField
          label="Spending limit for each round"
          value={draft.spending_limit}
          step={0.05}
          unit="US dollars"
          disabled={readOnly}
          onChange={(v) => {
            set({ spending_limit: v });
          }}
        />
        <NumberField
          label="Claim agents at once in a round's evaluations"
          value={draft.claim_agents}
          step={1}
          unit="from 1 to 25"
          disabled={readOnly}
          onChange={(v) => {
            set({ claim_agents: v });
          }}
        />
      </fieldset>
      {!readOnly && (
        <div className="form-actions">
          <button type="submit" disabled={unchanged}>
            Save settings
          </button>
        </div>
      )}
      {failed && (
        <p className="alert" role="status">
          {failed}
        </p>
      )}
      {confirming && (
        <ConfirmDialog
          title="Save the new settings?"
          confirm="Save settings"
          onConfirm={save}
          onCancel={() => {
            setConfirming(false);
          }}
        >
          <p>
            They apply from now on, and the change is recorded in your name. A
            round that's already open keeps the settings it started with.
          </p>
        </ConfirmDialog>
      )}
    </form>
  );
}

export function SettingsPage() {
  const settings = usePoll<Settings>("/api/settings");
  const [saved, setSaved] = useState("");
  const header = (
    <PageHeader
      title="Settings"
      lead="The approval limit, the business objectives and the limits on the improver. Every handler can see them."
    />
  );
  let body;
  if (settings.failed && !settings.data)
    body = (
      <p className="alert">
        The settings couldn't be loaded. Check that the backend is running, then
        refresh the page.
      </p>
    );
  else if (!settings.data)
    body = <p className="muted">Loading the settings…</p>;
  else
    body = (
      <>
        <SettingsForm
          key={settings.data.settings_id}
          settings={settings.data}
          onSaved={(text) => {
            setSaved(text);
            settings.refresh();
          }}
        />
        {saved && (
          <p className="notice" role="status">
            {saved}
          </p>
        )}
        <ModelsAllowed settings={settings.data} />
      </>
    );
  return (
    <>
      {header}
      {body}
      <Appearance />
    </>
  );
}
