"""Backfill weeks into the Banchero secondhand-matrix / VHSS / FX / container-fixtures series.

WHY (measured 2026-10-05): these series were built by
scripts/extract/build_banchero_series.py, which parses HTML <table> elements
from the md tier. The current md tier emits GFM markdown tables instead, so the
builder finds 0 tables on the newest md and cannot advance these series (its
sandboxed re-run reproduces the shipped rows and stops at 2026-09-14). The
modern md consumer (run_banchero_world_class_llama.extract_structured_tables_from_md)
recovers the secondhand/VHSS/FX tables but DROPS their W-o-W / Y-o-Y columns, so
neither existing tool can extend them. Container fixtures were a REPORTED
FIXTURES table through W24 and became a templated PROSE paragraph from W25 on,
which no builder ever consumed.

This script parses the GFM tables (and the fixtures prose) directly from the
canonical md, using the SAME row schema and the SAME date convention as
build_banchero_series.py (report_week = the filename week; issue_date = the ISO
Monday of that week), then UNION-appends only weeks absent from the series.
Existing rows are never rewritten and prefix equality is asserted before writing.

Usage:
  python scripts/extract/publishers/backfill_banchero_matrix_fx_vhss.py --year 2026 --weeks 39 [--dry-run]
"""
import sys, re, json, pathlib, datetime as dt, argparse
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[3]
MD = ROOT / "data" / "extracted" / "md" / "banchero_costa"
SER = ROOT / "data" / "extracted" / "series"

PCT_CLEAN = re.compile(r"[~*#\s]+")
VCLASSES = ("capesize","newcastlemax","kamsarmax","panamax","ultramax","supramax",
            "handysize","vlcc","suezmax","aframax","lr2","lr1","mr")


def pct(tok):
    return re.sub(r"[~*#\s]+", "", str(tok)).replace("+/-", "")


def strip_label(s):
    return str(s).strip().strip("*#").strip()


def stem_week(stem):
    m = re.search(r"((?:19|20)\d\d)[_-]?[Ww](\d{1,2})(?![0-9])", stem)
    if not m:
        return None, None
    y, wk = int(m.group(1)), int(m.group(2))
    return dt.date.fromisocalendar(y, wk, 1).isoformat(), wk


def num(tok):
    if tok is None:
        return None
    t = PCT_CLEAN.sub("", str(tok)).replace(",", "").strip()
    try:
        return float(t)
    except ValueError:
        return None


def num_cell(tok):
    if tok is None:
        return ""
    t = str(tok).replace("*", "").strip()
    if t.startswith("TEU"):
        t = t[3:]
    if t.startswith("@14"):
        t = t[3:]
    return t.replace(",", "").strip()


def cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def parse_gfm_table(lines, header_pred, rows_pred=None):
    """The first GFM table whose header passes header_pred (and whose rows pass rows_pred, when given)."""
    for i, ln in enumerate(lines):
        if not ln.startswith("|"):
            continue
        hdr = cells(ln)
        if not header_pred(hdr):
            continue
        if i + 1 >= len(lines) or not lines[i + 1].strip().startswith("|"):
            continue
        if set(lines[i + 1].replace(" ", "")) - set("|-:"):
            continue
        rows = []
        for ln2 in lines[i + 2:]:
            if not ln2.startswith("|"):
                break
            rows.append(cells(ln2))
        if rows_pred is not None and not rows_pred(rows):
            continue
        return hdr, rows
    return None, []


_FIX_SEP = r"\s*(?:,|—|–|-)\s*"
# The report's fixture prose changed shape twice in 2026. W25..W42: "blt YYYY, NNNN teu, geared,
# Fixed to X for N-M mos at USD R"; W43+: "mos" became "months"; W45+ the report prints
# "YYYY-built, NNNN TEU, gearless — fixed/extended with X for N-M months at USD/EUR R" (dash not comma),
# "fixed for N months to X at USD R per day" (period before the account), and two slips (MACAO:
# "Extended with 16-18 months" with no account; MARTI SPIRIT: "Extended with for 22-25 months");
# PICTOR (W41) has no period at all ("Extended with EIMSKIP at USD R"). One regex covers all four forms.
FIX_RX = re.compile(
    r"(?P<name>[A-Z][A-Za-z0-9 .'&/()\-]+?)\s*,\s*"
    r"(?:(?:blt\s+)?(?P<built>\d{4})(?:-built)?)\s*,\s*"
    r"(?P<teu>[\d,]+)\s*teu\s*,\s*"
    r"(?:(?P<teu14>[\d,]+)\s*@14\s*,\s*)?"
    r"(?P<gear>geared|gearless|gless)" + _FIX_SEP +
    r"(?:"
    r"(?:fixed|extended)\s+(?:to|with)\s+(?P<account_bf>.+?)\s+for\s+"
    r"(?P<period1>\d+(?:\s*-\s*\d+)?)\s*mo(?:n(?:ths?)?|s)?\s+(?:at\s+)?(?P<cur1>USD|EUR|EU|€)\s+(?P<rate1>[\d,]+)"
    r"|fixed\s+for\s+(?P<period2>\d+(?:\s*-\s*\d+)?)\s*mo(?:n(?:ths?)?|s)?\s+to\s+"
    r"(?P<account_af>.+?)\s+(?:at\s+)?(?P<cur2>USD|EUR|EU|€)\s+(?P<rate2>[\d,]+)"
    r"|(?:fixed|extended)\s+(?:to|with)\s+(?:for\s+)?"
    r"(?P<period3>\d+(?:\s*-\s*\d+)?)\s*mo(?:n(?:ths?)?|s)?\s+(?:at\s+)?(?P<cur3>USD|EUR|EU|€)\s+(?P<rate3>[\d,]+)"
    r"|(?:fixed|extended)\s+(?:to|with)\s+(?P<account_yr>.+?)\s+for\s+(?P<years>one|two|three|four|five|six|seven|eight|nine|ten|\d+)\s+years?\s+"
    r"(?:at\s+)?(?P<cur_yr>USD|EUR|EU|€)\s+(?P<rate_yr>[\d,]+)"
    r"|(?:fixed|extended)\s+(?:to|with)\s+(?P<account_np>.+?)\s+"
    r"(?:at\s+)?(?P<cur_np>USD|EUR|EU|€)\s+(?P<rate_np>[\d,]+)"
    r")", re.I)

_YEARS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
_FIX_MARKER = re.compile(r"(?i)(?:\*{0,2})?(?:some\s+)?reported\s+fixtures?:?")


_MON = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}


def fixture_rate(cell):
    """(rate_usd_day, rate_eur_day) of a printed fixture rate: "$10,250/d", "21,800", "43.000" (dot thousands),
    "€ 13.500", "EU 15.500", "(EU) 8,250", "EUR 16,500". The value goes to the column of its printed currency."""
    t = re.sub(r"[*\s()]", "", str(cell or "")).replace("/d", "").replace("/day", "")
    eur = bool(re.match(r"(€|EURO|EUR?|E(?=\d))", t, re.I))
    t = re.sub(r"^(€|EURO|EUR?|E(?=\d)|US\$|USD|\$)", "", t, flags=re.I)
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", t):
        t = re.sub(r"[.,]", "", t)
    try:
        v = str(float(t))
    except ValueError:
        return "", ""
    return ("", v) if eur else (v, "")


def fixture_period(cell):
    """Period in months as printed, except spreadsheet date slips the report itself prints for a range:
    "Nov-13" = 11-13, "9-Nov" = 9-11, "1-Nov" = 1-11, "Dec-14" = 12-14."""
    t = str(cell or "").strip()
    m = re.fullmatch(r"([A-Za-z]{3})-(\d{1,2})", t)
    if m and m.group(1).lower() in _MON:
        return f"{_MON[m.group(1).lower()]}-{m.group(2)}"
    m = re.fullmatch(r"(\d{1,2})-([A-Za-z]{3})", t)
    if m and m.group(2).lower() in _MON:
        return f"{m.group(1)}-{_MON[m.group(2).lower()]}"
    return t


def parse_fixtures_prose(lines):
    """Fixture prose records, one per line of the CONTAINERSHIP MARKET section.

    The heading varies across eras ("Some reported fixtures:", "Reported fixture:", "*Reported
    fixtures*") and a line can carry several fixtures with the heading mid-sentence in the
    compressed MDs (W22/W27/W29/W30/...), so the marker is stripped and the regex is run per line.
    """
    text = "\n".join(lines)
    # Only look inside the containership section: the secondhand/geared "teu" VHSS table rows do not
    # carry "fixed/extends" verbs, but the fixtures marker text never appears elsewhere anyway.
    m = re.search(r"^#+\s*\*{0,2}CONTAINERSHIP MARKET", text, re.M | re.I)
    if m:
        # Stop only at the next major market section, not CONTAINERSHIP sub-sections
        # (in 2026 W50, ## VHSS and ## FREIGHTOS appear before ## Reported fixtures).
        nxt = re.search(
            r"^#+\s*\*{0,2}(?:NEWBUILDING|INDICATIVE NEWBUILDING|SECONDHAND|DEMOLITION|DRY BULK|FFA|EXCHANGE|COMMODITY|CRUDE|PRODUCT|CAPESIZE|PANAMAX|SUPRAMAX|HANDYSIZE)",
            text[m.end():], re.M | re.I,
        )
        text = text[m.end(): m.end() + nxt.start()] if nxt else text[m.end():]
    out = []
    for ln in text.splitlines():
        s = re.sub(r"[*_]", "", ln).strip()
        mmk = _FIX_MARKER.search(s)
        if mmk:
            s = s[mmk.end():]
        for mm in FIX_RX.finditer(s):
            g = mm.groupdict()
            rate = g["rate1"] or g["rate2"] or g["rate3"] or g["rate_yr"] or g["rate_np"] or ""
            cur = g["cur1"] or g["cur2"] or g["cur3"] or g["cur_yr"] or g["cur_np"] or "USD"
            yrs = g["years"]
            yrs = (_YEARS.index(yrs.lower()) + 1) if yrs and yrs.lower() in _YEARS else (int(yrs) if yrs else None)
            out.append({
                "vessel_name": g["name"].strip(),
                "built": g["built"],
                "teu": g["teu"].replace(",", ""),
                "teu_14": (g["teu14"] or "").replace(",", ""),
                "gear": "YES" if g["gear"] == "geared" else "NO",
                "account": (g["account_bf"] or g["account_af"] or g["account_yr"] or g["account_np"] or "").strip(),
                "period_mos": (str(yrs * 12) if yrs else
                               re.sub(r"\s*-\s*", "-", g["period1"] or g["period2"] or g["period3"] or "")),
                "rate_usd_day": fixture_rate(f"{cur} {rate}")[0],
                "rate_eur_day": fixture_rate(f"{cur} {rate}")[1],
            })
    return out


def parse_doc(md_path):
    stem = md_path.stem
    issue_date, week = stem_week(stem)
    src = f"corpus/01-brokers/banchero_costa/{md_path.parent.name}/{stem}.pdf"
    lines = md_path.read_text(encoding="utf-8").splitlines()
    out = {"secondhand_matrix": [], "vhss": [], "fx": [], "fixtures": []}

    h, rows = parse_gfm_table(
        lines, lambda c: c and c[0].upper() in ("VESSEL CLASS", "CATEGORY", "ROUTE / BENCHMARK") and any(strip_label(x).upper() == "W-O-W" for x in c),
        # "Category" also heads the product tanker tables (2026 W40) and "Route / Benchmark" the 2026 W49 matrix:
        # the matrix is the table that prices vessel classes in usd mln
        lambda rows: any(len(r) > 1 and strip_label(r[0]).lower().startswith(VCLASSES)
                         and r[1].strip().lower() == "usd mln" for r in rows))
    for r in rows:
        vt = strip_label(r[0])
        if not vt.lower().startswith(VCLASSES):
            continue
        cur, prev = num(r[2]), num(r[3])
        if cur is None or not (10.0 <= cur <= 250.0):
            continue
        out["secondhand_matrix"].append({
            "issue_date": issue_date, "report_week": week, "vessel_type": vt,
            "unit": "usd mln", "price_current_usd_m": cur, "price_previous_usd_m": prev,
            "pct_change_wow": pct(r[4]), "pct_change_yoy": pct(r[5]), "source_file": src})

    h, rows = parse_gfm_table(lines, lambda c: c and c[0].upper() == "VHSS")
    for r in rows:
        seg = strip_label(r[0])
        if seg.upper() in ("VHSS", "UNIT", "INDEX"):
            continue
        cur, prev = num(r[2]), num(r[3])
        if cur is None:
            continue
        out["vhss"].append({
            "issue_date": issue_date, "report_week": week, "segment": seg,
            "unit": r[1], "value_current": cur, "value_previous": prev,
            "pct_change_wow": pct(r[4]), "pct_change_yoy": pct(r[5]),
            "source_file": src})

    h, rows = parse_gfm_table(lines, lambda c: c and c[0].upper() == "CURRENCIES")
    for r in rows:
        if not r[0]:
            continue
        out["fx"].append({
            "issue_date": issue_date, "report_week": week, "currency_pair": strip_label(r[0]),
            "rate_current": num(r[1]), "rate_previous": num(r[2]),
            "pct_change_wow": pct(r[3]), "pct_change_yoy": pct(r[4]), "source_file": src})

    # Container fixtures: REPORTED FIXTURES table (<=W24) ...
    h, rows = parse_gfm_table(lines, lambda c: c and c[0].replace("'", "").upper().startswith(("VESSELS NAME", "VESSEL NAME")))
    for r in rows:
        if len(r) < 8 or not re.fullmatch(r"(19|20)\d\d", r[1].strip()):   # (footnote rows: "*I/c October 2025")
            continue
        out["fixtures"].append({
            "vessel_name": re.sub(r"[\s\\*]+$", "", strip_label(r[0])),   # (without footnote marks)
            "built": r[1], "teu": r[2].replace(",", ""),
            "teu_14": num_cell(r[3]), "gear": r[4].upper(), "account": strip_label(r[5]),
            "period_mos": fixture_period(r[6]), "rate_usd_day": fixture_rate(r[7])[0],
            "rate_eur_day": fixture_rate(r[7])[1],
            "issue_date": issue_date, "report_week": week, "source_file": src})
    # ... then the templated PROSE paragraph (>=W25).
    for rec in parse_fixtures_prose(lines):
        rec.update({"issue_date": issue_date, "report_week": week, "source_file": src})
        out["fixtures"].append(rec)
    return out


FAMILIES = {
    "secondhand_matrix": "bancosta_secondhand_matrix_series.csv",
    "vhss": "bancosta_vhss_series.csv",
    "fx": "bancosta_fx_series.csv",
    "fixtures": "bancosta_container_fixtures_series.csv",
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, default=2026)
    ap.add_argument("--weeks", type=int, nargs="+", required=True)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    def pick_md(year, week):
        pat = re.compile(rf"banchero_costa_{year}_W0*{week}_Bancosta-Weekly-{year}-\d+(?!\d)\.md$")
        hits = sorted(p for p in MD.rglob("*.md") if pat.search(p.name))
        return hits[0] if hits else None

    added = {k: [] for k in FAMILIES}
    for wk in args.weeks:
        p = pick_md(args.year, wk)
        if p is None:
            print(f"W{wk}: no canonical md - SKIP")
            continue
        d = parse_doc(p)
        print(f"{p.name}: matrix={len(d['secondhand_matrix'])} vhss={len(d['vhss'])} "
              f"fx={len(d['fx'])} fixtures={len(d['fixtures'])}")
        for k in FAMILIES:
            added[k].extend(d[k])

    report = {}
    for k, f in FAMILIES.items():
        cur = pd.read_csv(SER / f, dtype=str, keep_default_na=False)
        cols = list(cur.columns)
        add = pd.DataFrame(added[k])
        if len(add):
            add = add.reindex(columns=cols).fillna("").astype(str)
            curs = set(map(tuple, cur.astype(str).values))
            add = add[[tuple(r) not in curs for r in add.astype(str).values]]
        else:
            add = cur.iloc[0:0]
        out = pd.concat([cur, add], ignore_index=True)
        assert out.iloc[:len(cur)].astype(str).values.tolist() == cur.astype(str).values.tolist()
        report[f] = {"before": len(cur), "added": len(add), "after": len(out),
                     "weeks": sorted(set(add["report_week"].astype(int))) if len(add) else []}
        if not args.dry_run:
            out.to_csv(SER / f, index=False, lineterminator="\n")
    print(json.dumps(report, indent=1), "(dry-run)" if args.dry_run else "(written)")


if __name__ == "__main__":
    main()
