"use client";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

/** Safe markdown (no raw HTML). */
export function Markdown({ children }: { children: string }) {
  return <div className="md"><ReactMarkdown remarkPlugins={[remarkGfm]}>{children}</ReactMarkdown></div>;
}
