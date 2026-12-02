import DOMPurify from "dompurify";
import { marked } from "marked";
import { useMemo } from "react";

/** The agent answers in markdown -- including tables of resources and rates,
 *  which the old hand-rolled renderer printed as raw pipes. marked handles the
 *  real grammar; DOMPurify means model output still cannot inject markup. */
marked.setOptions({ gfm: true, breaks: true });

const PURIFY = {
  ALLOWED_TAGS: [
    "p", "br", "strong", "em", "del", "code", "pre", "blockquote",
    "ul", "ol", "li", "h1", "h2", "h3", "h4", "h5", "h6",
    "table", "thead", "tbody", "tr", "th", "td", "hr", "a", "span",
  ],
  ALLOWED_ATTR: ["href", "title", "align"],
  // Anything that is not a plain link is stripped rather than rendered.
  ALLOWED_URI_REGEXP: /^(?:https?:|mailto:|#)/i,
};

// Any link the model emits opens in a new tab, without handing the opener over.
DOMPurify.addHook("afterSanitizeAttributes", (node) => {
  if (node.tagName === "A") {
    node.setAttribute("target", "_blank");
    node.setAttribute("rel", "noopener noreferrer");
  }
});

export function Markdown({ text }: { text: string }) {
  const html = useMemo(() => {
    const raw = marked.parse(text ?? "", { async: false }) as string;
    return DOMPurify.sanitize(raw, PURIFY);
  }, [text]);

  return <div className="md" dangerouslySetInnerHTML={{ __html: html }} />;
}
