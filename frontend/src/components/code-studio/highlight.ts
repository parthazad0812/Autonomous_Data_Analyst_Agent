import hljs from "highlight.js/lib/core";
import python from "highlight.js/lib/languages/python";
import javascript from "highlight.js/lib/languages/javascript";
import typescript from "highlight.js/lib/languages/typescript";

hljs.registerLanguage("python", python);
hljs.registerLanguage("javascript", javascript);
hljs.registerLanguage("typescript", typescript);

/**
 * Highlight one line of source. highlight.js escapes the input, so the returned HTML only
 * contains its own <span class="hljs-…"> markup and is safe to inject.
 */
export function highlightLine(line: string, language: string): string {
  if (!line) return "";
  try {
    return hljs.highlight(line, { language, ignoreIllegals: true }).value;
  } catch {
    return line.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  }
}

export function highlightLines(code: string, language: string): string[] {
  return code.split("\n").map((l) => highlightLine(l, language));
}
