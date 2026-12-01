import { StudyMarkdownImage } from "./StudyImageRoom";
import { InteractiveCode } from "./InteractiveLearning";
import ReactMarkdown, { type Components } from "react-markdown";
import { memo, isValidElement, type ReactElement } from "react";
import { PythonCode } from "./PythonCode";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import "katex/dist/katex.min.css";

// Models also use LaTeX's \(…\) and \[…\]. Normalize only prose;
// fenced blocks and inline code must retain their literal source.
export function normalizeMathDelimiters(source: string): string {
  let fence: { char: string; length: number } | null = null;
  const lines = source.replace(/\ue200[^\ue200\ue201]*\ue201/g, "").split(/(?<=\n)/);
  let result = "";
  let prose = "";
  function flush() {
    let index = 0, plain = '';
    function flushPlain() {
      result += plain.replace(/((?<![\\*])\*\*[^*\n]+[：，。！？；、）】》])\*\*(?=\p{Script=Han})/gu, '$1**\u200a');
      plain = '';
    }
    while (index < prose.length) {
      if (prose[index] === "`") {
        const run = /^`+/.exec(prose.slice(index))![0];
        let end = prose.indexOf(run, index + run.length);
        while (end >= 0 && (prose[end - 1] === "`" || prose[end + run.length] === "`")) {
          end = prose.indexOf(run, end + run.length);
        }
        if (end >= 0) {
          flushPlain();
          result += prose.slice(index, end + run.length);
          index = end + run.length;
          continue;
        }
      }
      if (prose[index] === '$' && prose[index - 1] !== '\\') {
        const token = prose[index + 1] === '$' ? '$$' : '$';
        const end = prose.indexOf(token, index + token.length);
        if (end >= 0 && (token === '$$' || !prose.slice(index, end).includes('\n'))) {
          flushPlain();
          result += prose.slice(index, end + token.length);
          index = end + token.length;
          continue;
        }
      }
      const opener = prose.slice(index, index + 2);
      if (opener === "\\(" || opener === "\\[") {
        const end = prose.indexOf(opener === "\\(" ? "\\)" : "\\]", index + 2);
        if (end >= 0) {
          flushPlain();
          const math = prose.slice(index + 2, end).trim();
          result += opener === "\\(" ? `$${math}$` : `\n\n$$\n${math}\n$$\n\n`;
          index = end + 2;
          continue;
        }
      }
      if (prose.slice(index, index + 2) === "\\\\") {
        plain += "\\\\";
        index += 2;
      } else plain += prose[index++];
    }
    flushPlain();
    prose = "";
  }
  for (const line of lines) {
    const marker = /^ {0,3}(`{3,}|~{3,})(.*)/.exec(line);
    if (fence) {
      result += line;
      if (marker && marker[1][0] === fence.char && marker[1].length >= fence.length && !marker[2].trim()) fence = null;
    } else if (marker) {
      flush();
      fence = { char: marker[1][0], length: marker[1].length };
      result += line;
    } else if (/^(?: {4}|\t)/.test(line)) {
      flush();
      result += line;
    } else prose += line;
  }
  flush();
  return result;
}

// Allow the Markdown parser to resolve fences, including those nested in lists
// and quoted examples, before aliasing LaTeX to KaTeX's language-math handler.
function normalizeMarkdownNodes() {
  type MarkdownNode = { type: string; value?: string; lang?: string | null; children?: MarkdownNode[] };
  function visit(node: MarkdownNode) {
    // Markdown has already distinguished prose from code, including nested fences.
    if (node.type === 'text' && node.value?.includes('cite')) {
      node.value = node.value.replace(/\bcite[ \t]+turn\d+(?:search|view|news|image|fetch)\d*\b(?:\(\))?/g, '');
    }
    if (node.type === 'code' && /^(latex|math)$/i.test(node.lang ?? '')) node.lang = 'math';
    node.children?.forEach(visit);
  }
  return visit;
}

const markdownComponents: Components = { img: ({ src, alt, title }) =>
  <StudyMarkdownImage src={typeof src === 'string' ? src : ''} alt={alt ?? ''} title={title} />, pre: ({children: block}) => {
      if (isValidElement(block)) {
        const props=(block as ReactElement<{className?:string;children?:string}>).props;
        if (/^language-(nautilus-ui|open-generative-ui)$/.test(props.className ?? '') && typeof props.children === 'string') return <InteractiveCode code={props.children} />;
        if (/^language-(python|py|python3)$/.test(props.className??'') && typeof props.children==='string') return <PythonCode code={props.children}/>;
      }
      return <pre>{block}</pre>;
    }, a: ({ children: label, ...props }) => <a {...props} target="_blank" rel="noreferrer">{label}</a> };

export function renderLearningMarkdown(source: string) {
  return ReactMarkdown({
    remarkPlugins: [remarkGfm, remarkMath, normalizeMarkdownNodes],
    rehypePlugins: [[rehypeKatex, { trust: false, strict: "ignore", throwOnError: false, maxExpand: 1000 }]],
    components: markdownComponents, children: normalizeMathDelimiters(source),
  });
}

function LearningMarkdown({ children }: { children: string }) {
  return renderLearningMarkdown(children);
}

export default memo(LearningMarkdown);
