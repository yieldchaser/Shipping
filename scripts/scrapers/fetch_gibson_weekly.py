"""
Gibson Shipbrokers Weekly Freight Rate & Intelligence Harvester.

Fetches latest weekly online reports from gibsons.co.uk, extracts the rolling
330-day Chart.js wpDataCharts freight rate curves, and appends new daily observations
to data/clarksons/gibson_tanker_rates_continuous_daily.csv and .json.
"""

import os
import re
import csv
import json
import subprocess
import requests
from pathlib import Path
from datetime import datetime

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DATA_DIR = REPO_ROOT / "data" / "clarksons"
CSV_PATH = DATA_DIR / "gibson_tanker_rates_continuous_daily.csv"
JSON_PATH = DATA_DIR / "gibson_tanker_rates_continuous_daily.json"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
}

def http_get_content(url, timeout=12):
    """Fetch URL with requests, falling back to system curl if requests times out or fails."""
    try:
        r = requests.get(url, headers=HEADERS, timeout=timeout)
        if r.status_code == 200:
            return r.text
    except Exception:
        pass
    # Fallback to curl
    curl_bin = "curl.exe" if os.name == "nt" else "curl"
    try:
        res = subprocess.run(
            [curl_bin, "-s", "-L", "--compressed", "-A", HEADERS["User-Agent"], url],
            capture_output=True,
            timeout=timeout + 10
        )
        if res.returncode == 0 and res.stdout:
            raw = res.stdout
            import gzip
            if raw.startswith(b"\x1f\x8b"):
                return gzip.decompress(raw).decode("utf-8", errors="ignore")
            return raw.decode("utf-8", errors="ignore")
    except Exception as e:
        print(f"  [Error] curl fallback failed for {url}: {e}")
    return None

ROUTE_SLUG_MAP = {
    "Mid East/China 270kt": "vlcc_mideast_china_270kt",
    "Mid East/Singapore 80kt": "aframax_mideast_singapore_80kt",
    "Baltic/UKC 100kt": "aframax_baltic_ukc_100kt",
    "Cross-Med 80kt": "aframax_cross_med_80kt",
    "WA/UKC 130kt": "suezmax_wa_ukc_130kt",
    "Caribbean/USAC 70kt": "aframax_caribbean_usac_70kt",
    "Mid East/Japan 75kt": "lr2_mideast_japan_75kt",
    "Mid East/Japan 55kt": "lr1_mideast_japan_55kt",
    "Mid East/UKC 90kt": "lr2_mideast_ukc_90kt",
    "Cont/USAC 37kt": "mr_cont_usac_37kt",
    "USG/Cont 38kt": "mr_usg_cont_38kt",
    "Cross-UKC 30kt": "handy_cross_ukc_30kt",
    "Cross-Med 30kt": "handy_cross_med_30kt",
    "Caribs/USG 38kt": "mr_caribs_usg_38kt",
    "Singapore/E Aus 35kt": "mr_singapore_e_aus_35kt",
    "USG/Brazil 38kt": "mr_usg_brazil_38kt",
    "Mid East/Red Sea 80kt": "aframax_mideast_red_sea_80kt",
    "USG/UKC 70kt": "aframax_usg_ukc_70kt",
    "Cross-Med 130kt": "suezmax_cross_med_130kt",
    "SKorea/USWC 50kt": "mr_skorea_uswc_50kt",
    "UKC/USAC 60kt": "panamax_ukc_usac_60kt",
    "USG/Caribs 38kt": "mr_usg_caribs_38kt",
    "USG/ECSA 38kt": "mr_usg_ecsa_38kt",
    "USG/WCSA 38kt": "mr_usg_wcsa_38kt",
    "USG/Chile 38kt": "mr_usg_chile_38kt",
    "USG/POrt 38kt": "mr_usg_port_38kt",
    "USG/Japan 38kt": "mr_usg_japan_38kt"
}

def load_existing_dataset():
    date_map = {}
    existing_cols = ["Date"]
    if CSV_PATH.exists():
        with open(CSV_PATH, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            existing_cols = list(reader.fieldnames) if reader.fieldnames else ["Date"]
            for row in reader:
                d = row.get("Date") or row.get("date")
                if not d:
                    continue
                cleaned_row = {}
                for k, v in row.items():
                    if k in ("Date", "date"):
                        cleaned_row["Date"] = v
                    else:
                        try:
                            cleaned_row[k] = float(v) if v and v.strip() else None
                        except ValueError:
                            cleaned_row[k] = v
                date_map[d] = cleaned_row
    return date_map, existing_cols

def parse_date_gibson(dstr):
    if not dstr or not isinstance(dstr, str):
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d %b %Y"):
        try:
            return datetime.strptime(dstr.strip(), fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return None

_SLASH_DATE = re.compile(r"^\s*(\d{1,2})/(\d{1,2})/(\d{4})\s*$")


def parse_chart_labels(labels, pub_date=None):
    """Parse a chart's x-axis labels into ISO dates.

    Gibson charts mix day-first (26/11/2026) and month-first (3/12/2026 = 12 Mar)
    labels. Parsing every label day-first silently swaps day and month whenever
    both parts are <= 12 (3/12/2026 -> 3 Dec instead of 12 Mar). The order is
    therefore inferred per chart: a component > 12 settles it; otherwise pick the
    order that keeps the (chronological) series monotonic, then the one that does
    not run past the report's publication date, then default to day-first.
    """
    matches = [_SLASH_DATE.match(l) if isinstance(l, str) else None for l in labels]
    if not any(matches):
        return [parse_date_gibson(l) for l in labels]
    firsts = [int(m.group(1)) for m in matches if m]
    seconds = [int(m.group(2)) for m in matches if m]

    def build(order):
        out = []
        for l, m in zip(labels, matches):
            if not m:
                out.append(parse_date_gibson(l))
                continue
            a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            day, month = (a, b) if order == "dmy" else (b, a)
            try:
                out.append(datetime(y, month, day).strftime("%Y-%m-%d"))
            except ValueError:
                out.append(None)
        return out

    if max(firsts) > 12 and max(seconds) <= 12:
        return build("dmy")
    if max(seconds) > 12 and max(firsts) <= 12:
        return build("mdy")
    if max(firsts) > 12 and max(seconds) > 12:
        return build("dmy")

    dmy, mdy = build("dmy"), build("mdy")

    def violations(seq):
        v = [d for d in seq if d]
        return sum(1 for x, y in zip(v, v[1:]) if y < x)

    vd, vm = violations(dmy), violations(mdy)
    if vd != vm:
        return dmy if vd < vm else mdy
    if pub_date:
        limit = str(pub_date)[:10]
        late_d = sum(1 for d in dmy if d and d > limit)
        late_m = sum(1 for d in mdy if d and d > limit)
        if late_d != late_m:
            return dmy if late_d < late_m else mdy
    return dmy


def fetch_latest_gibson_rates():
    print("Fetching latest Gibson reports...")
    api_url = "https://www.gibsons.co.uk/wp-json/wp/v2/report?_fields=id,date,slug,title,link&per_page=10"
    api_raw = http_get_content(api_url, timeout=15)
    if not api_raw:
        print("Gibson API error: Failed to fetch report list")
        return
    try:
        reports = json.loads(api_raw)
    except Exception as e:
        print(f"Error parsing Gibson API JSON: {e}")
        return

    # Sync newly published online reports into gibson_all_reports_catalog.json
    cat_path = DATA_DIR / "gibson_all_reports_catalog.json"
    if cat_path.exists():
        try:
            cat_data = json.loads(cat_path.read_text(encoding="utf-8"))
            online_list = cat_data.get("online_reports", [])
            known_slugs = {r.get("slug") for r in online_list if r.get("slug")}
            added_cat = 0
            for rep in reports:
                slug = rep.get("slug") or ""
                if slug and slug not in known_slugs:
                    online_list.insert(0, {
                        "id": rep.get("id"),
                        "date": rep.get("date", ""),
                        "slug": slug,
                        "title": rep.get("title", {}).get("rendered", "") if isinstance(rep.get("title"), dict) else str(rep.get("title", "")),
                        "link": rep.get("link", ""),
                    })
                    known_slugs.add(slug)
                    added_cat += 1
            if added_cat > 0:
                cat_data["online_reports"] = online_list
                cat_path.write_text(json.dumps(cat_data, indent=2), encoding="utf-8", newline="\n")
                print(f"Added {added_cat} new Gibson online report(s) to {cat_path.name}")
        except Exception as ce:
            print(f"Warning: could not update {cat_path.name}: {ce}")

    date_map, existing_cols = load_existing_dataset()
    initial_count = len(date_map)
    new_obs = 0
    all_cols_set = set(existing_cols)

    for rep in reports:
        link = rep.get("link")
        title = rep.get("title", {}).get("rendered", "")
        print(f"Checking report: {title} ({link})")
        html = http_get_content(link, timeout=15)
        if not html:
            print(f"  Failed to fetch report HTML: {link}")
            continue

        parts = html.split("wpDataCharts[")
        for p in parts[1:]:
            cid_match = re.match(r"^(\d+)\]\s*=\s*", p)
            if not cid_match:
                continue
            script_end = p.find("</script>")
            if script_end == -1:
                continue
            block = p[cid_match.end():script_end].strip().rstrip(";")
            
            labels_m = re.search(r'\"labels\":(\[[^\]]+\])', block)
            if not labels_m:
                continue
            try:
                raw_labels = json.loads(labels_m.group(1))
            except Exception:
                continue
            iso_dates = parse_chart_labels(raw_labels, rep.get("date"))
            # Ignore charts that are not daily time series (e.g. category bar charts)
            valid_dates = [d for d in iso_dates if d is not None]
            if not valid_dates or (len(valid_dates) / len(iso_dates)) < 0.8:
                continue

            ds_pattern = re.compile(r'\"label\":\"([^\"]+)\".+?\"data\":(\[[^\]]+\])')
            datasets = ds_pattern.findall(block)
            
            for ds_lbl, ds_raw in datasets:
                col_name = ds_lbl.replace("\\/", "/").strip()
                # Only track recognized tanker rate routes or existing columns
                if col_name not in ROUTE_SLUG_MAP and col_name not in all_cols_set:
                    continue
                all_cols_set.add(col_name)
                try:
                    vals = json.loads(ds_raw)
                except Exception:
                    continue
                for d, val in zip(iso_dates, vals):
                    if not d:
                        continue
                    if d not in date_map:
                        date_map[d] = {"Date": d}
                    if val is not None and str(val).strip() != "":
                        try:
                            date_map[d][col_name] = float(val)
                            new_obs += 1
                        except (ValueError, TypeError):
                            pass

    if date_map:
        # Keep only valid ISO dates (YYYY-MM-DD)
        sorted_dates = sorted(d for d in date_map.keys() if re.match(r"^\d{4}-\d{2}-\d{2}$", d))
        cols = ["Date"] + [c for c in existing_cols if c != "Date" and "\\" not in c] + [c for c in sorted(all_cols_set) if c not in existing_cols and c != "Date" and "\\" not in c]
        final_rows = []
        for d in sorted_dates:
            row = {"Date": d}
            for c in cols[1:]:
                row[c] = date_map[d].get(c)
            final_rows.append(row)

        with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
            writer.writeheader()
            writer.writerows(final_rows)

        with open(JSON_PATH, "w", encoding="utf-8", newline="\n") as f:
            json.dump(final_rows, f, indent=2)

        print(f"Gibson update finished: {len(final_rows)} total dates (from {initial_count}, added/updated {new_obs} rate points).")

    # Incrementally trigger HTML report parser to update Markdown, tables, and Excel
    try:
        from extract.publishers.run_gibson_html import run_gibson_html_pipeline
        run_gibson_html_pipeline()
    except Exception as e:
        # Fallback direct path
        try:
            import sys
            sys.path.insert(0, str(REPO_ROOT / "scripts"))
            from extract.publishers.run_gibson_html import run_gibson_html_pipeline
            run_gibson_html_pipeline()
        except Exception as e2:
            print(f"  [Note] HTML extraction trigger note: {e2}")

if __name__ == "__main__":
    fetch_latest_gibson_rates()
