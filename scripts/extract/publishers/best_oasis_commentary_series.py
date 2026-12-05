"""Best Oasis market commentary series from the issue MDs.

    python scripts/extract/publishers/best_oasis_commentary_series.py [--apply] [--out CSV]

Rows: the market summary (General Overview when the issue has one) and each country section
(India, Bangladesh, Pakistan, Turkey). The text is the MD's text, so the series carries the
lead paragraphs and keeps tables (exchange rates, HMS scrap, vessels sold) out of the body.

The publisher's MD shape has changed across eras, all handled here:
  - 2026 4-page era:  "# MARKET SUMMARY" + "## INDIA" (or "# INDIA"), "# BANGLADESH", ...
  - 2025 compressed:  "# Highlights of the week", "# India", "# Bangladesh", "# Pakistan", "# T&uuml;rkiye"
  - 2021-2024:        "# INDIA" with "## headline" sub-headings, "# LIST OF VESSELS SOLD THIS WEEK" footer

Rebuilt in full from the MDs on every run (an issue without an MD has no row), written LF.
Rows are keyed by (issue_date, section); a re-run rewrites the same keys in place, so it is
safe to call every ingest (the legacy producer wrote 1031 rows for 2021-2026; the rebuild
keeps every issue that still has an MD and drops none).
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MD_ROOT = ROOT / "data" / "extracted" / "md" / "hellenic" / "demolition" / "best_oasis"
OUT = ROOT / "data" / "extracted" / "series" / "best_oasis_market_commentary_series.csv"
COLUMNS = ["issue_date", "section", "headline", "commentary", "source_file"]

# Country headings across eras: "## INDIA", "# India", "# TÜRKIYE", "# Turkiye", "# Turkey".
# sections() stores the title WITHOUT the '#' prefix, so these match the bare heading text.
# The single legacy-rendered MD (2022-12-28) uses "### India" under "## Country Market Intelligence".
COUNTRY_RX = re.compile(
    r"^(?P<country>India|Bangladesh|Pakistan|T.rkiye|Turkiye|Turkey)\s*$", re.I)
# "## Weekly Market Overview" (legacy generate_markdown format, 2022-12-28)
GENERAL_MD_RX = re.compile(r"^Weekly Market Overview\s*$", re.I)
# the market-summary wrapper (4-page era): "# MARKET SUMMARY"; its country blocks are "## COUNTRY"
MARKET_SUMMARY_RX = re.compile(r"^MARKET SUMMARY\s*$", re.I)
# sections whose content is tables / data, not commentary (stop a country block at these)
STOP_RX = re.compile(
    r"^(?:EXCHANGE RATES:?|PRICE OF HMS|SHIP RECYCLING|LIST OF VESSELS|BUNKER PRICES:?|"
    r"Macro|Indicative Demolition)", re.I)
GENERAL_RX = re.compile(r"^(?:Highlights of the Week|Highlights of the Year\s*\d{4}|Weekly Market Overview|Market Overview)\s*$", re.I)

# Title-case section names used in the series (matches the legacy producer's output).
SECTIONS = {"India": "India", "Bangladesh": "Bangladesh", "Pakistan": "Pakistan",
            "Türkiye": "Turkey", "Turkiye": "Turkey", "Turkey": "Turkey"}


def front_matter(text: str) -> dict[str, str]:
    m = re.match(r"---\r?\n(.*?)\r?\n---\r?\n", text, re.S)
    fm = {}
    for line in (m.group(1).splitlines() if m else []):
        k, _, v = line.partition(":")
        if _ and not line.startswith(" "):
            fm[k.strip()] = v.strip().strip("'\"")
    return fm


def sections(body: str) -> list[tuple[str, int, list[str]]]:
    """[(heading, level, lines under it)] - a '## <subheading>' under a '#' parent is folded
    into the parent as a marker line '## <subheading>' (the country's headline), so the
    2021-2024 era (INDIA + '## headline') and the 2026 era ('## INDIA' under '# MARKET SUMMARY')
    are both handled. A '##' NOT under a '#' parent (the 4-page era's '## INDIA') stays top-level.
    '### <sub>' under a '##' (2022's '### Highlights of the Week', '### Price for Recycling...')
    is folded too. A '##' whose text is itself a '#' tag (2022's '## #PartneringWithTheBest')
    is a logo/boilerplate line, not a heading - skipped."""
    out: list[tuple[str, int, list[str]]] = []
    for line in body.splitlines():
        m = re.match(r"^(#{1,3})\s+(.*?)\s*$", line)
        if not m:
            if out:
                out[-1][2].append(line)
            continue
        title, level = m.group(2), len(m.group(1))
        if title.startswith("#") or title.lower().startswith("partneringwiththebest"):
            continue   # logo/boilerplate tag lines are not content headings
        if not out:
            out.append((title, level, []))
            continue
        plvl = out[-1][1]
        parent_block = plvl == 1 and (COUNTRY_RX.match(out[-1][0]) or MARKET_SUMMARY_RX.match(out[-1][0]))
        if level == 2 and parent_block and not COUNTRY_RX.match(title):
            # 2021-2024: '## <headline>' under a country (or under '# MARKET SUMMARY'): the block's headline
            out[-1][2].append(f"## {title}")
        elif level == 3 and plvl == 2 and not COUNTRY_RX.match(title):
            # 2022: '### Price for Recycling...' under a '## <headline>': a sub-table marker, kept out of the body
            out[-1][2].append(f"### {title}")
        elif level == 3 and parent_block and not COUNTRY_RX.match(title):
            out[-1][2].append(f"### {title}")    # '### Highlights' directly under a country
        else:
            out.append((title, level, []))
    return out


def block(lines: list[str]) -> tuple[str, str]:
    """(headline, body) of one country/overview block. A '## <headline>' that is not a known
    section is the section's headline (2021-2024 era). A table ends the block - the rest of the
    section is data (exchange rates, HMS scrap, crude), not commentary; its fragments must not
    leak into the body."""
    headline, paras = "", []
    for line in lines:
        s = line.strip()
        if not s:
            continue
        if s.startswith("|"):
            break
        if re.match(r"^#{2,3}\s+", s):
            if not headline and not paras:
                headline = s.lstrip("# ").strip()
            continue
        if re.match(r"^(?:[•*\-]|>[ ])", s):
            paras.append(re.sub(r"^[•*\-]\s*", "", s).strip())
            continue
        paras.append(s)
    return headline, "\n\n".join(paras)


def issue_rows(md: Path) -> list[dict[str, str]]:
    text = md.read_bytes().decode("utf-8").replace("\r\n", "\n")
    fm = front_matter(text)
    base = {"issue_date": fm.get("issue_date", ""),
            "source_file": fm.get("source_file", md.stem)}
    body = text.split("\n---\n", 1)[-1]
    secs = sections(body)

    rows: list[dict[str, str]] = []
    general_buf: list[str] = []
    # Walk the headings: a General/Highlights section collects its paragraphs; a country block
    # (known country heading, or a '## COUNTRY' under '# MARKET SUMMARY') becomes a row. Stop a
    # block at a STOP heading (tables/footers).
    for title, level, lines in secs:
        if STOP_RX.match(title):
            continue
        cm = COUNTRY_RX.match(title)
        if cm:
            section = SECTIONS[cm.group("country").title()]
            h, b = block(lines)
            if b:
                rows.append({**base, "section": section, "headline": h, "commentary": b})
            continue
        if MARKET_SUMMARY_RX.match(title) or GENERAL_RX.match(title):
            general_buf.extend(lines)
            continue
        if level == 1:
            # a top-level heading that is not a country/footer/general: nothing to keep,
            # except the single legacy-rendered MD (2022-12-28) whose "# Best Oasis Weekly
            # Ship Recycling Report" wraps a "## Weekly Market Overview" (the overview prose
            # is folded into this section's lines after the marker).
            if any(GENERAL_MD_RX.match(l.strip().lstrip("# ")) for l in lines):
                general_buf.extend(lines)
            continue
        # '##' heading not folded into a parent (a sub-heading outside a country block):
        # collect it under the general overview only when still inside one.
        if general_buf:
            general_buf.extend(lines)
    if general_buf:
        _h, b = block(general_buf)
        if b:
            rows.append({**base, "section": "General Overview", "headline": "", "commentary": b})
    return rows


def build() -> list[dict[str, str]]:
    rows = []
    for md in sorted(MD_ROOT.glob("*/*.md")):
        rows.extend(issue_rows(md))
    # keep the same row order as the legacy producer: date, then India/Bangladesh/Pakistan/Turkey
    order = {"India": 0, "Bangladesh": 1, "Pakistan": 2, "Turkey": 3, "General Overview": 4,
             "Highlights of the Week": 4}
    rows.sort(key=lambda r: (r["issue_date"], order.get(r["section"], 9)))
    return rows


def main_write(dest: Path | None) -> list[dict[str, str]]:
    rows = build()
    issues = {r["issue_date"] for r in rows}
    empty = [r for r in rows if not r["commentary"]]
    print(f"{len(rows)} rows from {len(issues)} issues; {len(empty)} without commentary")
    for r in empty[:10]:
        print(f"  empty: {r['issue_date']} {r['section']}")
    if dest:
        with open(dest, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=COLUMNS, lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        print(f"wrote {dest}")
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--apply", action="store_true", help="write the series CSV")
    ap.add_argument("--out", help="write here instead of the series path")
    a = ap.parse_args()
    main_write(Path(a.out) if a.out else (OUT if a.apply else None))
    return 0


if __name__ == "__main__":
    sys.exit(main())
