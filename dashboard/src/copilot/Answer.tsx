// The Copilot's answer, written in markdown, with each claim id linked to its page
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { linkClaims } from "./api";

export function Answer({ text }: Readonly<{ text: string }>) {
  return (
    <div className="answer">
      <Markdown remarkPlugins={[remarkGfm]}>{linkClaims(text)}</Markdown>
    </div>
  );
}
