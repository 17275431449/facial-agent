// React escapes every text node. Reports cannot execute HTML or external links.
export function Report({ markdown }: { markdown: string }) {
  return <article className="report" aria-label="分析报告">{markdown.split(/\n\s*\n/).map((paragraph, index) => {
    if (paragraph.startsWith('### ')) return <h4 key={index}>{paragraph.slice(4)}</h4>;
    if (paragraph.startsWith('## ')) return <h3 key={index}>{paragraph.slice(3)}</h3>;
    if (paragraph.startsWith('# ')) return <h2 key={index}>{paragraph.slice(2)}</h2>;
    return <p key={index}>{paragraph}</p>;
  })}</article>;
}
