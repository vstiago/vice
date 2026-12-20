#!/usr/bin/env python3
"""Generate website/docs.html from Vim help documentation (doc/vice.txt).

Pure Python 3.11+ stdlib — zero third-party dependencies.

Usage:
    python scripts/build_vimdoc_html.py
    python scripts/build_vimdoc_html.py --input doc/vice.txt --output website/docs.html
"""

from __future__ import annotations

import argparse
import html
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INPUT = ROOT / "doc" / "vice.txt"
DEFAULT_OUTPUT = ROOT / "website" / "docs.html"

_TAG_RE = re.compile(r"\*([A-Za-z0-9_.:/-]+)\*")
_LINK_RE = re.compile(r"\|([A-Za-z0-9_.:/-]+)\|")
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_ARG_RE = re.compile(r"(\{[A-Za-z0-9_-]+\})")
_SECTION_RULE_RE = re.compile(r"^={20,}\s*$")
_SECTION_HEAD_RE = re.compile(
    r"^(?:(\d+)\.\s+)?([A-Z][A-Z0-9 &/:-]+?)\s+\*([A-Za-z0-9_.:/-]+)\*\s*$"
)
_CMD_DEF_RE = re.compile(r"^(:[^\s].*?)\s{2,}\*([A-Za-z0-9_.:/-]+)\*\s*$")
_OPT_DEF_RE = re.compile(r"^`(g:[A-Za-z0-9_]+)`\s+\(default:\s+`([^`]*)`\)\s*$")
_MODELINE_RE = re.compile(r"^vim:.*$")


def _slug_id(tag: str) -> str:
    """Create a clean, deterministic HTML id from a Vim help tag."""
    return tag.strip().lstrip(":").lower().replace(":", "-")


def _render_inline(text: str, known_tags: set[str]) -> str:
    """Escape HTML and render Vim help inline syntax (`code`, |link|, *tag*, {arg})."""
    parts: list[str] = []
    pos = 0
    # Tokenize inline code first so we don't mangle characters inside backticks.
    for m in _INLINE_CODE_RE.finditer(text):
        if m.start() > pos:
            parts.append(_render_non_code(text[pos : m.start()], known_tags))
        parts.append(f"<code>{html.escape(m.group(1))}</code>")
        pos = m.end()
    if pos < len(text):
        parts.append(_render_non_code(text[pos:], known_tags))
    return "".join(parts)


def _render_non_code(text: str, known_tags: set[str]) -> str:
    """Render |links|, *tags*, and {args} outside backtick spans."""
    escaped = html.escape(text)

    def _repl_link(m: re.Match[str]) -> str:
        tag = m.group(1)
        if tag in known_tags:
            return f'<a class="vimdoc-link" href="#{html.escape(_slug_id(tag))}">{tag}</a>'
        return f'<span class="vimdoc-link">{tag}</span>'

    def _repl_tag(m: re.Match[str]) -> str:
        tag = m.group(1)
        tid = html.escape(_slug_id(tag))
        return f'<a class="vimdoc-tag" id="{tid}" href="#{tid}">*{tag}*</a>'

    escaped = _LINK_RE.sub(_repl_link, escaped)
    escaped = _TAG_RE.sub(_repl_tag, escaped)
    escaped = _ARG_RE.sub(r'<span class="vimdoc-arg">\1</span>', escaped)
    return escaped


@dataclass
class Section:
    title: str
    tag: str
    number: str = ""
    lines: list[str] = field(default_factory=list)


def _parse_sections(raw: str) -> tuple[str, list[Section]]:
    """Split doc/vice.txt into title subtitle and top-level sections."""
    lines = raw.splitlines()
    subtitle = "Local-first Compiler Explorer for Vim and Neovim"
    start_idx = 0
    if lines and lines[0].startswith("*vice.txt*"):
        subtitle = lines[0].removeprefix("*vice.txt*").strip() or subtitle
        start_idx = 1

    sections: list[Section] = []
    current: Section | None = None
    i = start_idx
    while i < len(lines):
        line = lines[i]
        if _MODELINE_RE.match(line):
            i += 1
            continue
        if _SECTION_RULE_RE.match(line):
            if i + 1 < len(lines):
                m = _SECTION_HEAD_RE.match(lines[i + 1])
                if m:
                    num = m.group(1) or ""
                    title = m.group(2).strip().title()
                    title = title.replace("Api", "API").replace("Neovim Lua", "Neovim Lua")
                    tag = m.group(3)
                    current = Section(title=title, tag=tag, number=num)
                    sections.append(current)
                    i += 2
                    continue
            i += 1
            continue
        if current is not None:
            current.lines.append(line)
        i += 1
    return subtitle, sections


def _collect_tags(raw: str) -> set[str]:
    """Collect all *tag* definitions in the help file."""
    return set(_TAG_RE.findall(raw))


def _render_body_lines(lines: list[str], known_tags: set[str]) -> str:
    """Render lines inside a section into structured HTML."""
    out: list[str] = []
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        stripped = line.strip()

        # Skip blank lines
        if not stripped:
            i += 1
            continue

        # Command definition: `:ViceOpen ...  *:ViceOpen*`
        m_cmd = _CMD_DEF_RE.match(line)
        if m_cmd:
            sig = m_cmd.group(1).strip()
            tag = m_cmd.group(2)
            tid = _slug_id(tag)
            desc_lines: list[str] = []
            i += 1
            while i < n:
                nxt = lines[i]
                if _CMD_DEF_RE.match(nxt) or _OPT_DEF_RE.match(nxt):
                    break
                if nxt and not nxt.startswith(" "):
                    break
                desc_lines.append(nxt)
                i += 1
            body_html = _render_indented_desc(desc_lines, known_tags)
            search_text = html.escape(f"{sig} {tag} {' '.join(desc_lines)}".lower())
            out.append(
                f'<article class="doc-entry cmd-entry" id="{html.escape(tid)}" '
                f'data-search="{search_text}">\n'
                f'  <div class="entry-head">\n'
                f'    <code class="entry-sig">{_render_non_code(sig, known_tags)}</code>\n'
                f'    <a class="vimdoc-tag" href="#{html.escape(tid)}">*{html.escape(tag)}*</a>\n'
                f"  </div>\n"
                f'  <div class="entry-body">{body_html}</div>\n'
                f"</article>"
            )
            continue

        # Option definition: `` `g:vice_foo` (default: `bar`) ``
        m_opt = _OPT_DEF_RE.match(line)
        if m_opt:
            opt_name = m_opt.group(1)
            default_val = m_opt.group(2)
            tid = _slug_id(opt_name)
            desc_lines = []
            i += 1
            while i < n:
                nxt = lines[i]
                if _OPT_DEF_RE.match(nxt) or _CMD_DEF_RE.match(nxt):
                    break
                if nxt and not nxt.startswith(" "):
                    break
                desc_lines.append(nxt)
                i += 1
            body_html = _render_indented_desc(desc_lines, known_tags)
            search_text = html.escape(f"{opt_name} {default_val} {' '.join(desc_lines)}".lower())
            out.append(
                f'<article class="doc-entry opt-entry" id="{html.escape(tid)}" '
                f'data-search="{search_text}">\n'
                f'  <div class="entry-head">\n'
                f'    <code class="entry-sig">{html.escape(opt_name)}</code>\n'
                f'    <span class="opt-default">default: <code>{html.escape(default_val)}</code></span>\n'
                f"  </div>\n"
                f'  <div class="entry-body">{body_html}</div>\n'
                f"</article>"
            )
            continue

        # Code block starting with `>` or `>lang` at end of line
        if re.search(r"(?:^|\s)>[a-zA-Z0-9_]*$", line):
            prefix = re.sub(r"\s*>[a-zA-Z0-9_]*$", "", line).strip()
            if prefix:
                out.append(f"<p>{_render_inline(prefix, known_tags)}</p>")
            code_lines: list[str] = []
            i += 1
            while i < n and lines[i].strip() != "<":
                code_lines.append(lines[i])
                i += 1
            if i < n and lines[i].strip() == "<":
                i += 1
            dedented = _dedent_block(code_lines)
            out.append(f'<pre class="vimdoc-code"><code>{html.escape(dedented)}</code></pre>')
            continue

        # Indented verbatim block (mappings, paths, examples)
        if line.startswith("    "):
            block_lines: list[str] = []
            while i < n and (lines[i].startswith("    ") or not lines[i].strip()):
                if not lines[i].strip():
                    # Look ahead: stop if next non-empty line is not indented
                    j = i + 1
                    while j < n and not lines[j].strip():
                        j += 1
                    if j >= n or not lines[j].startswith("    "):
                        break
                block_lines.append(lines[i])
                i += 1
            dedented = _dedent_block(block_lines)
            out.append(f'<pre class="vimdoc-code"><code>{html.escape(dedented)}</code></pre>')
            continue

        # Regular paragraph
        para_lines: list[str] = []
        while i < n:
            cur = lines[i]
            if not cur.strip():
                break
            if (
                cur.startswith("    ")
                or _CMD_DEF_RE.match(cur)
                or _OPT_DEF_RE.match(cur)
                or re.search(r"(?:^|\s)>[a-zA-Z0-9_]*$", cur)
            ):
                break
            para_lines.append(cur.strip())
            i += 1
        if para_lines:
            joined = " ".join(para_lines)
            out.append(f"<p>{_render_inline(joined, known_tags)}</p>")

    return "\n".join(out)


def _render_indented_desc(desc_lines: list[str], known_tags: set[str]) -> str:
    """Render indented description lines inside a command or option entry."""
    # Trim trailing blank lines
    while desc_lines and not desc_lines[-1].strip():
        desc_lines.pop()
    if not desc_lines:
        return ""

    out: list[str] = []
    para: list[str] = []
    examples: list[str] = []

    def _flush_para() -> None:
        if para:
            out.append(f"<p>{_render_inline(' '.join(para), known_tags)}</p>")
            para.clear()

    def _flush_examples() -> None:
        if examples:
            out.append(
                f'<pre class="vimdoc-code"><code>{html.escape(chr(10).join(examples))}</code></pre>'
            )
            examples.clear()

    for raw in desc_lines:
        if not raw.strip():
            _flush_para()
            _flush_examples()
            continue
        # Deeply indented (12+ spaces) inside a command description -> example snippet
        if raw.startswith("            "):
            _flush_para()
            examples.append(raw.strip())
        else:
            _flush_examples()
            para.append(raw.strip())

    _flush_para()
    _flush_examples()
    return "\n".join(out)


def _dedent_block(lines: list[str]) -> str:
    """Remove common leading whitespace from a code block."""
    while lines and not lines[-1].strip():
        lines.pop()
    while lines and not lines[0].strip():
        lines.pop(0)
    non_empty = [ln for ln in lines if ln.strip()]
    if not non_empty:
        return ""
    indent = min(len(ln) - len(ln.lstrip(" ")) for ln in non_empty)
    return "\n".join(ln[indent:] if len(ln) >= indent else ln.lstrip(" ") for ln in lines)


def build_html(raw_doc: str) -> str:
    """Convert doc/vice.txt text into a complete standalone HTML page."""
    known_tags = _collect_tags(raw_doc)
    subtitle, sections = _parse_sections(raw_doc)

    # Filter out the plain-text CONTENTS section since we build an interactive sidebar TOC
    content_sections = [s for s in sections if s.tag != "vice-contents"]

    sidebar_items: list[str] = []
    section_htmls: list[str] = []

    for sec in content_sections:
        sec_id = _slug_id(sec.tag)
        label = f"{sec.number}. {sec.title}" if sec.number else sec.title
        sidebar_items.append(f'<li><a href="#{html.escape(sec_id)}">{html.escape(label)}</a></li>')
        body = _render_body_lines(sec.lines, known_tags)
        section_htmls.append(
            f'<section class="doc-section" id="{html.escape(sec_id)}">\n'
            f'  <div class="section-head">\n'
            f"    <h2>{html.escape(label)}</h2>\n"
            f'    <a class="vimdoc-tag" href="#{html.escape(sec_id)}">*{html.escape(sec.tag)}*</a>\n'
            f"  </div>\n"
            f"  {body}\n"
            f"</section>"
        )

    sidebar_html = "\n          ".join(sidebar_items)
    main_html = "\n\n        ".join(section_htmls)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>vice — Vim &amp; Neovim Documentation (:help vice)</title>
  <meta name="description" content="Online HTML reference for vice (:help vice) — commands, mappings, configuration options, Neovim Lua API, and security model.">
  <meta name="theme-color" content="#13141c">
  <link rel="canonical" href="https://vstiago.github.io/vice/docs.html">
  <link rel="icon" type="image/svg+xml" href="favicon.svg">

  <!-- Open Graph -->
  <meta property="og:site_name" content="vice">
  <meta property="og:type" content="website">
  <meta property="og:url" content="https://vstiago.github.io/vice/docs.html">
  <meta property="og:title" content="vice — Vim &amp; Neovim Documentation (:help vice)">
  <meta property="og:description" content="Complete searchable reference for vice commands, mappings, options, Lua API, and security boundary.">
  <meta property="og:image" content="https://vstiago.github.io/vice/assets/og-card.png">

  <style>
    :root {{
      --bg: #13141c;
      --bg-elev: #1a1b26;
      --bg-card: #1f2335;
      --bg-code: #16161e;
      --border: #292e42;
      --border-hi: #3b4261;
      --fg: #c0caf5;
      --fg-bright: #e6ecff;
      --fg-muted: #8b95bf;
      --blue: #7aa2f7;
      --cyan: #7dcfff;
      --purple: #bb9af7;
      --green: #9ece6a;
      --amber: #e0af68;
      --red: #f7768e;
      --font-sans: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
      --font-mono: ui-monospace, "JetBrains Mono", "Cascadia Code", "Fira Code", Menlo, Consolas, monospace;
      --radius: 10px;
    }}

    * {{ box-sizing: border-box; }}
    html {{ scroll-behavior: smooth; }}
    body {{
      margin: 0;
      background:
        radial-gradient(900px 500px at 15% -10%, rgba(122, 162, 247, 0.12), transparent 60%),
        radial-gradient(800px 450px at 85% 0%, rgba(187, 154, 247, 0.10), transparent 60%),
        var(--bg);
      color: var(--fg);
      font-family: var(--font-sans);
      line-height: 1.65;
      -webkit-font-smoothing: antialiased;
    }}

    a {{ color: var(--blue); text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}

    code {{
      font-family: var(--font-mono);
      font-size: 0.88em;
      background: rgba(122, 162, 247, 0.1);
      color: var(--cyan);
      padding: 0.15em 0.4em;
      border-radius: 5px;
    }}

    /* Top Nav */
    header.nav {{
      position: sticky;
      top: 0;
      z-index: 50;
      background: rgba(19, 20, 28, 0.88);
      backdrop-filter: blur(12px);
      border-bottom: 1px solid var(--border);
    }}
    .nav-inner {{
      max-width: 1200px;
      margin: 0 auto;
      padding: 0 24px;
      height: 60px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
    }}
    .brand {{
      display: inline-flex;
      align-items: center;
      gap: 10px;
      font-family: var(--font-mono);
      font-weight: 700;
      font-size: 1.05rem;
      color: var(--fg-bright);
    }}
    .brand:hover {{ text-decoration: none; }}
    .brand-badge {{
      font-size: 0.72rem;
      font-weight: 600;
      color: var(--purple);
      background: rgba(187, 154, 247, 0.12);
      border: 1px solid rgba(187, 154, 247, 0.3);
      padding: 2px 8px;
      border-radius: 999px;
    }}
    .nav-links {{
      display: flex;
      align-items: center;
      gap: 20px;
      font-size: 0.92rem;
    }}
    .nav-links a {{ color: var(--fg-muted); }}
    .nav-links a:hover {{ color: var(--fg-bright); text-decoration: none; }}

    /* Layout */
    .docs-shell {{
      max-width: 1200px;
      margin: 0 auto;
      padding: 32px 24px 72px;
      display: grid;
      grid-template-columns: 250px minmax(0, 1fr);
      gap: 36px;
      align-items: start;
    }}

    /* Sidebar */
    aside.sidebar {{
      position: sticky;
      top: 84px;
      background: var(--bg-elev);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 18px;
    }}
    .search-box {{
      position: relative;
      margin-bottom: 16px;
    }}
    .search-box input {{
      width: 100%;
      padding: 9px 12px;
      border-radius: 8px;
      border: 1px solid var(--border);
      background: var(--bg-code);
      color: var(--fg-bright);
      font-family: var(--font-mono);
      font-size: 0.84rem;
      outline: none;
    }}
    .search-box input:focus {{
      border-color: var(--blue);
      box-shadow: 0 0 0 2px rgba(122, 162, 247, 0.2);
    }}
    .search-status {{
      font-size: 0.76rem;
      color: var(--fg-muted);
      margin-top: 6px;
      min-height: 1.1em;
    }}
    .toc-title {{
      font-size: 0.74rem;
      text-transform: uppercase;
      letter-spacing: 0.08em;
      color: var(--fg-muted);
      margin: 0 0 10px;
      font-weight: 700;
    }}
    .toc-list {{
      list-style: none;
      margin: 0;
      padding: 0;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }}
    .toc-list a {{
      display: block;
      padding: 6px 10px;
      border-radius: 6px;
      color: var(--fg);
      font-size: 0.9rem;
    }}
    .toc-list a:hover {{
      background: var(--bg-card);
      color: var(--fg-bright);
      text-decoration: none;
    }}
    .sidebar-meta {{
      margin-top: 18px;
      padding-top: 14px;
      border-top: 1px solid var(--border);
      font-size: 0.8rem;
      color: var(--fg-muted);
    }}

    /* Main Content */
    .doc-hero {{
      margin-bottom: 32px;
      padding-bottom: 20px;
      border-bottom: 1px solid var(--border);
    }}
    .doc-hero h1 {{
      margin: 0 0 8px;
      font-size: clamp(1.7rem, 3vw, 2.2rem);
      color: var(--fg-bright);
      font-family: var(--font-mono);
    }}
    .doc-hero p {{
      margin: 0;
      color: var(--fg-muted);
      font-size: 1rem;
    }}

    .doc-section {{
      margin-bottom: 44px;
      scroll-margin-top: 84px;
    }}
    .section-head {{
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: 12px;
      padding-bottom: 10px;
      margin-bottom: 18px;
      border-bottom: 1px solid var(--border);
    }}
    .section-head h2 {{
      margin: 0;
      font-size: 1.35rem;
      color: var(--fg-bright);
    }}

    .vimdoc-tag {{
      font-family: var(--font-mono);
      font-size: 0.8rem;
      color: var(--purple);
      white-space: nowrap;
    }}
    .vimdoc-link {{
      font-family: var(--font-mono);
      font-size: 0.88em;
      color: var(--blue);
    }}
    .vimdoc-arg {{
      font-family: var(--font-mono);
      color: var(--amber);
    }}

    .doc-entry {{
      background: var(--bg-elev);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 16px 18px;
      margin-bottom: 14px;
      scroll-margin-top: 84px;
      transition: border-color 0.15s ease;
    }}
    .doc-entry:hover {{
      border-color: var(--border-hi);
    }}
    .doc-entry.hidden {{
      display: none;
    }}
    .entry-head {{
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 10px;
      margin-bottom: 8px;
    }}
    .entry-sig {{
      font-size: 0.96rem;
      font-weight: 700;
      color: var(--green);
      background: rgba(158, 206, 106, 0.1);
      padding: 3px 8px;
    }}
    .opt-entry .entry-sig {{
      color: var(--cyan);
      background: rgba(125, 207, 255, 0.1);
    }}
    .opt-default {{
      font-size: 0.82rem;
      color: var(--fg-muted);
    }}
    .entry-body p {{
      margin: 0 0 8px;
    }}
    .entry-body p:last-child {{
      margin-bottom: 0;
    }}

    pre.vimdoc-code {{
      margin: 12px 0;
      padding: 14px 16px;
      background: var(--bg-code);
      border: 1px solid var(--border);
      border-radius: 8px;
      overflow-x: auto;
      font-family: var(--font-mono);
      font-size: 0.85rem;
      line-height: 1.55;
      color: var(--fg);
    }}
    pre.vimdoc-code code {{
      background: none;
      color: inherit;
      padding: 0;
      font-size: inherit;
    }}

    footer {{
      border-top: 1px solid var(--border);
      padding: 28px 24px;
      text-align: center;
      color: var(--fg-muted);
      font-size: 0.88rem;
    }}

    @media (max-width: 860px) {{
      .docs-shell {{
        grid-template-columns: 1fr;
      }}
      aside.sidebar {{
        position: static;
      }}
      .nav-links {{
        gap: 12px;
        font-size: 0.84rem;
      }}
    }}
  </style>
</head>
<body>
  <header class="nav">
    <div class="nav-inner">
      <a class="brand" href="index.html">
        <span>vice</span>
        <span class="brand-badge">:help vice</span>
      </a>
      <nav class="nav-links" aria-label="Primary">
        <a href="index.html">Home</a>
        <a href="#vice-commands">Commands</a>
        <a href="#vice-options">Options</a>
        <a href="#vice-lua">Lua API</a>
        <a href="https://github.com/vstiago/vice">GitHub</a>
      </nav>
    </div>
  </header>

  <div class="docs-shell">
    <aside class="sidebar" aria-label="Documentation Navigation">
      <div class="search-box">
        <input id="doc-search" type="search" placeholder="Filter commands &amp; options (/)" aria-label="Filter commands and options">
        <div id="search-status" class="search-status"></div>
      </div>
      <p class="toc-title">Contents</p>
      <ul class="toc-list">
          {sidebar_html}
      </ul>
      <div class="sidebar-meta">
        Generated directly from <a href="https://github.com/vstiago/vice/blob/main/doc/vice.txt"><code>doc/vice.txt</code></a>.
        In Vim/Neovim, run <code>:help vice</code>.
      </div>
    </aside>

    <main>
      <div class="doc-hero">
        <h1>*vice.txt*</h1>
        <p>{html.escape(subtitle)}</p>
      </div>

        {main_html}
    </main>
  </div>

  <footer>
    <a href="index.html">vice</a> &middot; MIT License &middot;
    <a href="https://github.com/vstiago/vice">github.com/vstiago/vice</a>
  </footer>

  <script>
    (function () {{
      var input = document.getElementById("doc-search");
      var status = document.getElementById("search-status");
      var entries = Array.prototype.slice.call(document.querySelectorAll(".doc-entry"));
      if (!input || !entries.length) return;

      function applyFilter() {{
        var q = input.value.trim().toLowerCase();
        var shown = 0;
        entries.forEach(function (el) {{
          var hay = el.getAttribute("data-search") || "";
          var match = !q || hay.indexOf(q) !== -1;
          el.classList.toggle("hidden", !match);
          if (match) shown += 1;
        }});
        status.textContent = q ? (shown + " of " + entries.length + " entries") : "";
      }}

      input.addEventListener("input", applyFilter);
      document.addEventListener("keydown", function (e) {{
        if (e.key === "/" && document.activeElement !== input && !e.ctrlKey && !e.metaKey && !e.altKey) {{
          e.preventDefault();
          input.focus();
        }} else if (e.key === "Escape" && document.activeElement === input) {{
          input.value = "";
          applyFilter();
          input.blur();
        }}
      }});
    }})();
  </script>
</body>
</html>
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Convert doc/vice.txt to website/docs.html")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT, help="Path to doc/vice.txt")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Path to output HTML")
    args = parser.parse_args(argv)

    raw = args.input.read_text(encoding="utf-8")
    rendered = build_html(raw)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(rendered, encoding="utf-8")
    print(f"Wrote {args.output} ({len(rendered):,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
