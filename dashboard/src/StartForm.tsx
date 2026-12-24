import { useState, type ReactNode, type SubmitEvent } from "react";
import { postJson } from "./api";

export function AgentsInput({
  value,
  onChange,
}: Readonly<{ value: number; onChange: (value: number) => void }>) {
  return (
    <label className="field">
      Claim agents at once
      <input
        type="number"
        min={1}
        max={25}
        value={value}
        onChange={(event) => {
          onChange(Number(event.target.value));
        }}
      />
    </label>
  );
}

export function StartForm({
  name,
  path,
  button,
  body,
  done,
  children,
}: Readonly<{
  name: string;
  path: string;
  button: string;
  body: object;
  done: () => void;
  children: ReactNode;
}>) {
  const [message, setMessage] = useState<{ text: string; failed: boolean }>();
  const start = (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    postJson(path, body)
      .then(() => {
        setMessage({ text: "Started.", failed: false });
        done();
      })
      .catch((error: unknown) => {
        setMessage({ text: (error as Error).message, failed: true });
      });
  };
  return (
    <form className="start" aria-label={name} onSubmit={start}>
      {children}
      <button type="submit">{button}</button>
      {message && (
        <p
          className={message.failed ? "alert" : "muted"}
          role={message.failed ? "alert" : "status"}
        >
          {message.text}
        </p>
      )}
    </form>
  );
}
