import katex from "katex";

function escapeHtml(value: string): string {
  return value.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

/** Render lesson/chat Markdown with inline and display LaTeX. */
export function mdToHtml(md: string, citationCount = 0): string {
  const fragments: string[] = [];
  const stash = (html: string, block = false) => {
    const index = fragments.push(html) - 1;
    const token = "\0" + (block ? "BLOCK" : "INLINE") + index + "\0";
    return block ? "\n\n" + token + "\n\n" : token;
  };

  // Consume code and escaped dollars before looking for math delimiters.
  const protectedText = /(^ {0,3}\x60{3,}[^\n]*\n([\s\S]*?)(?:^ {0,3}\x60{3,}[ \t]*(?=\n|$)|(?![\s\S])))|(\x60[^\x60\n]+\x60)|(\\\$)|\\\[([\s\S]+?)\\\]|\$\$([\s\S]+?)\$\$|\\\(([^\n]+?)\\\)|\$(?![\s$])((?:\\.|[^\\$\n\x60])+?)(?<!\s)\$(?![\d$])/gm;
  const markdown = md.replace(/\r\n?/g, "\n").replaceAll("\0", "\uFFFD");
  let s = escapeHtml(markdown.replace(protectedText, (match, fence, codeBlock, code, escapedDollar, bracket, dollars, paren, inline) => {
    if (fence) return stash("<pre><code>" + escapeHtml(codeBlock) + "</code></pre>", true);
    if (code) return stash("<code>" + escapeHtml(code.slice(1, -1)) + "</code>");
    if (escapedDollar) return stash("$");
    const display = bracket ?? dollars;
    const tex = display ?? paren ?? inline;
    try {
      return stash(katex.renderToString(tex, { displayMode: display !== undefined, throwOnError: true }), display !== undefined);
    } catch {
      return stash(escapeHtml(match), display !== undefined);
    }
  }));

  s = s.replace(/^### (.*)$/gm, "<h4>$1</h4>\n");
  s = s.replace(/^#{1,2} (.*)$/gm, "<h3>$1</h3>\n");
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/(^|\W)\*([^*\n]+)\*(?=\W|$)/g, "$1<em>$2</em>");
  if (citationCount) {
    s = s.replace(/\[([1-9]\d*)\](?!\()/g, (match, number) => Number(number) <= citationCount
      ? '<button type="button" class="inline-citation" data-citation="' + number + '" aria-label="Open source ' + number + '">' + match + "</button>"
      : match);
  }

  function list(pattern: RegExp, itemPrefix: RegExp, tag: "ul" | "ol") {
    s = s.replace(pattern, (match) => {
      const items = match.trim().split("\n").map((line) => "<li>" + line.replace(itemPrefix, "") + "</li>");
      return "\n\n<" + tag + ">" + items.join("") + "</" + tag + ">\n\n";
    });
  }
  list(/(?:^[-*] .*(?:\n|$))+/gm, /^[-*] /, "ul");
  list(/(?:^\d+\. .*(?:\n|$))+/gm, /^\d+\. /, "ol");

  return s.split(/\n{2,}/)
    .map((part) => part.trim())
    .filter(Boolean)
    .map((part) => (/^(?:<(?:h3|h4|ul|ol)\b|\x00BLOCK\d+\x00$)/.test(part)
      ? part : "<p>" + part.replace(/\n/g, "<br/>") + "</p>"))
    .join("")
    .replace(/\x00(?:BLOCK|INLINE)(\d+)\x00/g, (token, index) => fragments[Number(index)] ?? token);
}
