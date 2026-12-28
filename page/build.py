#!/usr/bin/env python3
"""Build the AI4Sec Weekly page from digests/*.md.

    pip install markdown-it-py
    python3 page/build.py

writes page/dist/index.html (the page, with the newest issue in it) and
page/dist/issues/YYYY-MM-DD.json (one per issue). The digests are the source and
are never changed; all wording on the page comes from them. The build stops if a
word or link of a digest would be missing. The look lives in page/template.html.

What it reads in a digest: "## Top picks" and "## Also notable" hold "### " entries,
each a linked title, a byline in *italics*, then paragraphs. "**Finding:**",
"**Method:**" and "**Why it matters:**" get their own place. "## Updates" and
"## Skimmed and skipped" are lists. "## Coverage" is folded away. Any other section
is shown as it is.
"""
import html
import json
import math
import re
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from markdown_it import MarkdownIt

HERE = Path(__file__).resolve().parent
SRC, OUT = HERE.parent / "digests", HERE / "dist"
MONTHS = "January February March April May June July August September October November December".split()

# raw HTML in a digest stays text; straight quotes become curly
md = MarkdownIt("commonmark", {"html": False, "typographer": True}).enable(["table", "smartquotes"])
md.validateLink = lambda url: bool(re.match(r"https?://", url))
esc = html.escape


def block(text):
    out = md.render(text)
    return out.replace("<table>", '<div class="scroll"><table>').replace("</table>", "</table></div>")


def inline(text):
    return md.renderInline(text.strip())


def plain(h):
    return html.unescape(re.sub(r"<[^>]+>", "", h)).strip()


def nice(d, year=True):
    return f"{d.day} {MONTHS[d.month - 1]}" + (f" {d.year}" if year else "")


def start(text):
    """Capital after a label, unless the first word has its own spelling (eBPF, vLLM)."""
    return re.sub(r"^[a-z]+(?=[\s,'’-])", lambda m: m[0][0].upper() + m[0][1:], text)


def spread(text):
    """Older digests put byline, summary and labels on consecutive lines. Make each a paragraph."""
    out, prev = [], ""
    for line in text.split("\n"):
        soft = re.match(r"\s*([-*] |\d+\. |\||>)|\s{2,}", line)
        if prev.strip() and line.strip() and not soft:
            out.append("")
        out.append(line)
        prev = line
    return "\n".join(out)


LABEL = re.compile(r"^\*\*(Finding|Methodology|Method|Why it matters(?: for your work)?):\*\*\s*(.+)$", re.S)


def item(raw, anchor, big):
    head, _, rest = raw.partition("\n")
    m = re.match(r"(?:(\d+)\.\s+)?(.*)$", head.strip())
    num, title = m.group(1), m.group(2)
    link = re.match(r"^\[(.+)\]\((https?://[^\s)]+(?:\([^\s)]*\)[^\s)]*)*)\)(.*)$", title)
    url, tail = (link.group(2), link.group(3)) if link else (None, "")
    title = link.group(1) if link else title

    paras = [p for p in re.split(r"\n\s*\n", spread(rest).strip()) if p.strip() and not re.fullmatch(r"\s*-{3,}\s*", p)]
    by, find, method, why, body = "", [], [], [], []
    if paras:
        p = paras[0].strip()
        lab = re.match(r"^\*\*(?:Authors|Source):\*\*\s*(.+)$", p, re.S)
        wrap = re.match(r"^\*\*(.+)\*\*$", p, re.S) or re.match(r"^\*([^*].*)\*$", p, re.S)
        if lab or wrap:
            by = (lab or wrap).group(1)
            paras = paras[1:]
    for p in paras:
        m = LABEL.match(p.strip())
        if m and m.group(1).startswith("Method"):
            method.append(start(m.group(2)))
        elif m and m.group(1) == "Finding":
            find.append(start(m.group(2)))
        elif m:
            why.append((m.group(1), start(m.group(2))))
        else:
            body.append(re.sub(r"^(\s*\*\*[^*\n]+:\*\* )(.+)", lambda m: m[1] + start(m[2]), p, flags=re.S))
    if not url and by:
        m = re.search(r"\((https?://arxiv[^\s)]+)\)", by)
        url = m and m.group(1)

    t = inline(title)
    h = [f'<section class="item{" big" if big else ""}" id="{anchor}">']
    h.append(f'<h4>{f"<a href={chr(34)}{esc(url)}{chr(34)}>{t}</a>" if url else t}{inline(tail) if tail.strip() else ""}</h4>')
    h.append('<div class="side">' + (f'<p class="n">{num}</p>' if num else "") + (f'<p class="by">{inline(by)}</p>' if by else "") + "</div>")
    h.append('<div class="b">' + "".join(f'<p class="gist">{inline(x)}</p>' for x in find) + block("\n\n".join(body)))
    h += [f'<p class="why"><b>{w}.</b> {inline(x)}</p>' for w, x in why]
    h.append("</div>")
    if method:
        h.append('<div class="how">' + "".join(f"<p><b>Method</b> {inline(x)}</p>" for x in method) + "</div>")
    h.append("</section>")
    return {"title": plain(t), "html": "\n".join(h), "words": len(raw.split())}


# an opening paragraph about how the run went, not about the week's papers
RUN = re.compile(r"arXiv was reachable|egress proxy|No confirmed posts from monitored")


def parse(path):
    day = date.fromisoformat(path.stem)
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    parts = re.split(r"^## +(.+)$", text, flags=re.M)
    lead, notes = [], []
    first = re.sub(r"^# .*$", "", parts[0], count=1, flags=re.M)
    for p in re.split(r"\n\s*\n", spread(first)):
        p = p.strip()
        if not p or re.fullmatch(r"-{3,}", p):
            continue
        dull = re.match(r"(\*\*)?(Window|Covering|Coverage|\d{4}-\d\d-\d\d \|)|[-*] |>", p) or RUN.search(p)
        (notes if dull else lead).append(p)
    items, body, about = [], [], [block("\n\n".join(notes))] if notes else []
    for name, sec in zip(parts[1::2], parts[2::2]):
        name = name.strip().capitalize()
        chunks = re.split(r"^### +", sec, flags=re.M)
        loose = "\n".join(l for l in chunks[0].split("\n") if not re.fullmatch(r"\s*-{3,}\s*", l)).strip()
        if name in ("Top picks", "Also notable"):
            body.append(f'<h3>{name}</h3>' + (f'<div class="loose">{block(loose)}</div>' if loose else ""))
            for c in chunks[1:]:
                it = item(c, f"{day}-p{len(items) + 1}", big=not items)
                items.append(it)
                body.append(it["html"])
        elif not re.match("Skimmed|Coverage|Sources", name):
            loose = "### ".join([loose, *chunks[1:]])
            body.append(f'<h3>{name}</h3><div class="loose{" updates" if name == "Updates" else ""}">{block(loose)}</div>')
        else:
            loose = "### ".join([loose, *chunks[1:]])
            if name.startswith("Skimmed"):
                body.append(f'<details class="skip"><summary>{name}</summary><div class="fold">{block(loose)}</div></details>')
            else:
                about.append(block(loose))

    if about:
        body.append('<details class="src"><summary>Coverage</summary><div class="fold">' + "".join(about) + "</div></details>")
    h = [f'<header class="top"><h2>{nice(day)}</h2></header>']
    if lead:
        h.append('<div class="lead">' + block("\n\n".join(lead)) + "</div>")
    page = "\n".join(h + body)
    check(path.name, text, page)
    return {"day": day, "items": items, "html": page}


def check(name, text, page):
    """Stop if a word or link of the digest is not on the page. Headings and labels may differ."""
    text = re.sub(r"^#{1,2} .*$", "", text, flags=re.M)
    text = re.sub(r"\*\*(Authors|Source|Finding|Method|Methodology):\*\*", "", text)
    full = md.render(text)
    words = lambda h: Counter(re.findall(r"\w+", plain(re.sub(r"<[^>]+>", " ", h)).lower()))
    links = lambda h: Counter(re.findall(r'href="([^"]+)"', h))
    lost = (words(full) - words(page)) + (links(full) - links(page))
    if lost:
        sys.exit(f"{name}: not on the page: {dict(lost)}")


# ---------------------------------------------------------------- the keys
def poly(cx, cy, r, n, turn=0.0):
    return "M" + "L".join(f"{cx + r * math.sin(turn + 2 * math.pi * i / n):.1f} {cy - r * math.cos(turn + 2 * math.pi * i / n):.1f}" for i in range(n)) + "Z"


def disc(cx, cy, r, ry=None):
    ry = ry or r
    return f"M{cx - r} {cy}a{r} {ry} 0 1 0 {2 * r} 0a{r} {ry} 0 1 0 {-2 * r} 0Z"


BOWS = [  # one head per month
    disc(17, 27, 12),
    "M6 17h22v20H6Z",
    poly(17, 25, 14, 3, math.pi),
    disc(17, 27, 14, 10.5),
    disc(17, 20, 7.5) + disc(10.5, 30, 7.5) + disc(23.5, 30, 7.5),
    poly(17, 27, 12.5, 6),
    disc(17, 27, 13.5),
    poly(17, 27, 14.5, 4),
    "M5 16h24v9q0 11-12 15q-12-4-12-15Z",
    poly(17, 27, 13, 8, math.pi / 8),
    disc(17, 20, 7) + disc(17, 34, 7) + disc(10, 27, 7) + disc(24, 27, 7),
    "M4 18q13-5 26 0v17q-13 5-26 0Z",
]


def key(issue):
    """One cut per entry, in reading order from the head. A longer entry cuts deeper."""
    pitch, top, left, right = 6.6, 43, 11.5, 23.0
    x, y, d = right, top, []
    sizes = [it["words"] for it in issue["items"]]
    low, high = min(sizes), max(sizes)
    for it in issue["items"]:
        deep = 1.6 + 6.0 * ((it["words"] - low) / (high - low) if high > low else 0.5)
        d.append(f"L{x} {y + 1.2:.1f}L{x - deep:.1f} {y + 3:.1f}V{y + 4.4:.1f}L{x} {y + 6.2:.1f}")
        y += pitch
    end = y + 4
    blade = f"M{left} 36H{right}V{top}" + "".join(d) + f"V{end:.1f}L{left + 4} {end + 6:.1f}L{left} {end + 2:.1f}Z"
    hole = 7.5 if issue["day"].month == 7 else 3.6
    cy = 27 if issue["day"].month == 7 else 20
    return (f'<svg width="42" height="{(end + 8) * 42 / 34:.0f}" viewBox="0 0 34 {end + 8:.0f}" aria-hidden="true"><g class="key">'
            f'<path d="{BOWS[issue["day"].month - 1]}"/><path d="{blade}"/>'
            f'<path class="cut" d="M14.6 44V{end - 2:.1f}"/><circle class="hole" cx="17" cy="{cy}" r="{hole}"/></g>'
            f'<circle class="peg" cx="17" cy="{cy - hole + 2.2:.1f}" r="2.2"/></svg>')


def rack(issues):
    slots, prev = [], None
    for i in issues:  # newest first
        if prev:
            gap = round((prev - i["day"]).days / 7) - 1
            slots += [(prev - timedelta(days=7 * (k + 1)), None) for k in range(gap)]
        slots.append((i["day"], i))
        prev = i["day"]
    out, month = [], None
    for day, i in slots:
        if (day.year, day.month) != month:
            new_year = month and month[0] != day.year  # name a past year once, at its latest month
            month = (day.year, day.month)
            name = MONTHS[day.month - 1] + (f" {day.year}" if new_year else "")
            out.append(("</ol></li>" if out else "") + f'<li><span class="m">{name}</span><ol>')
        if i:
            first = esc(i["items"][0]["title"])
            out.append(f'<li><a href="#{day}" title="{first}" aria-label="{nice(day)}. {first}" draggable="false"><span class="d">{day.day}</span>{key(i)}</a></li>')
        else:
            out.append(f'<li><span class="none"><span class="d">{day.day}</span><svg width="42" height="37" viewBox="0 0 34 30" aria-hidden="true">'
                       '<circle class="peg" cx="17" cy="18.6" r="2.2"/></svg></span></li>')
    return "\n".join(out) + "</ol></li>"


def rows(issues):
    out, month = [], None
    for i in issues:
        d = i["day"]
        if (d.year, d.month) != month:
            month = (d.year, d.month)
            out.append(("</ol>" if out else "") + f"<h4>{MONTHS[d.month - 1]} {d.year}</h4><ol>")
        out.append(f'<li><a href="#{d}"><b>{d.day}</b><span>{esc(i["items"][0]["title"])}</span></a></li>')
    return "\n".join(out) + "</ol>"


def main():
    issues = sorted((parse(p) for p in SRC.glob("????-??-??.md")), key=lambda i: i["day"], reverse=True)
    if not issues:
        sys.exit("no digests found")
    empty = [str(i["day"]) for i in issues if not i["items"]]
    if empty:
        sys.exit(f"no entries found in {', '.join(empty)}: each entry needs a '### ' heading")
    page = (HERE / "template.html").read_text(encoding="utf-8")
    fill = {"RACK": rack(issues), "ISSUE": issues[0]["html"], "ROWS": rows(issues), "LATEST": str(issues[0]["day"])}
    page = re.sub(r"\{\{(\w+)\}\}", lambda m: fill[m.group(1)], page)
    (OUT / "issues").mkdir(parents=True, exist_ok=True)
    (OUT / "index.html").write_text(page, encoding="utf-8")
    for i in issues:
        record = json.dumps({"date": str(i["day"]), "html": i["html"]}, ensure_ascii=False)
        (OUT / "issues" / f"{i['day']}.json").write_text(record + "\n", encoding="utf-8")
    print(f"{len(issues)} issues, {sum(len(i['items']) for i in issues)} entries, latest {fill['LATEST']}")


if __name__ == "__main__":
    main()
