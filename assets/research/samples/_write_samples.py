"""One-shot sample writer for Research tab verification. Idempotent."""
import json, os

S = os.path.join(os.path.dirname(os.path.abspath(__file__)))
os.makedirs(S, exist_ok=True)

sentiment = {
    "as_of": "2026-12-04",
    "generated": "2026-12-04T07:00:00Z",
    "dry_bulk": {"label": "Dry Bulk Composite", "gauge": 67, "pct": 67, "prev_4wk": 58, "change_4wk": 9},
    "tanker": {"label": "Tanker Composite", "gauge": 42, "pct": 42, "prev_4wk": 51, "change_4wk": -9},
    "segment_rankings": [
        {"segment": "Capesize", "score": 67, "sentiment": "Bullish", "brokers": 5, "as_of": "2026-12-04"},
        {"segment": "Panamax", "score": 55, "sentiment": "Moderate", "brokers": 4, "as_of": "2026-12-04"},
        {"segment": "VLCC", "score": 42, "sentiment": "Bearish", "brokers": 4, "as_of": "2026-12-04"},
        {"segment": "LR2", "score": 61, "sentiment": "Bullish", "brokers": 3, "as_of": "2026-12-04"},
    ],
    "broker_matrix": [
        {"broker": "Fearnleys", "segment": "Capesize", "gauge": 72, "as_of": "2026-12-04"},
        {"broker": "Fearnleys", "segment": "Panamax", "gauge": 58, "as_of": "2026-12-04"},
        {"broker": "Fearnleys", "segment": "VLCC", "gauge": 40, "as_of": "2026-12-04"},
        {"broker": "Gibson", "segment": "VLCC", "gauge": 45, "as_of": "2026-12-04"},
        {"broker": "Gibson", "segment": "LR2", "gauge": 63, "as_of": "2026-12-04"},
        {"broker": "Seabrokers", "segment": "Capesize", "gauge": 60, "as_of": "2026-12-04"},
    ],
    "divergences": [
        {"broker": "Fearnleys", "segment": "Capesize", "gauge": 72, "market_pctile": 97,
         "note": "Gauge at 72 but market at 97th pctile"}
    ],
    "composite_history": [
        {"date": "2026-09-01", "dry_bulk": 55, "tanker": 48, "bdi": 2410, "bdti": 980},
        {"date": "2026-10-01", "dry_bulk": 60, "tanker": 50, "bdi": 2680, "bdti": 940},
        {"date": "2026-11-01", "dry_bulk": 63, "tanker": 45, "bdi": 2890, "bdti": 890},
        {"date": "2026-12-01", "dry_bulk": 67, "tanker": 42, "bdi": 3229, "bdti": 870},
    ],
    "track_record": [
        {"published": "2026-09-01", "segment": "Capesize", "gauge": 60, "realized_1m_return_pct": 8.4, "direction": "UP", "hit": True},
        {"published": "2026-09-01", "segment": "VLCC", "gauge": 48, "realized_1m_return_pct": -3.1, "direction": "DOWN", "hit": True},
        {"published": "2026-10-01", "segment": "Panamax", "gauge": 58, "realized_1m_return_pct": -1.2, "direction": "UP", "hit": False},
    ],
}
open(os.path.join(S, "sentiment.json"), "w", encoding="utf-8").write(json.dumps(sentiment, indent=2))

timeline = {
    "as_of": "2026-12-04",
    "segments": [
        {"id": "capesize", "label": "Capesize", "title": "Capesize dry bulk market timeline",
         "years": ["2026", "2025"], "file": "timeline/capesize.json"},
        {"id": "tanker", "label": "Tanker", "title": "Tanker market timeline",
         "years": ["2026", "2025"], "file": "timeline/tanker.json"},
    ],
}
open(os.path.join(S, "timeline.json"), "w", encoding="utf-8").write(json.dumps(timeline, indent=2))

tl_cape = {
    "segment": "capesize",
    "label": "Capesize",
    "as_of": "2026-12-04",
    "timeline": [
        {"year": "2026", "quarters": [
            {"quarter": "Q4", "months": [
                {"month": "2026-12", "title": "December 2026", "entries": [
                    {"date": "2026-12-03", "headline": "Capesize rates extend gains on Atlantic demand",
                     "summary": "BDI advanced to 3,229 as Atlantic tightness pulled the C3 west-to-east market higher.",
                     "sources": [{"publisher": "Fearnleys", "title": "Weekly Dry Report", "date": "2026-12-03",
                                 "url": "https://fearnleys.com"}],
                     "tags": ["rates", "atlantic"]},
                    {"date": "2026-12-01", "headline": "December FFA strip opens in backwardation",
                     "summary": "The prompt FFA strip opened $7.8k below the flat, flagging late-cycle heat.",
                     "sources": [{"publisher": "Clarksons", "title": "Dry FFA Brief", "date": "2026-12-01",
                                 "url": "https://clarksons.com"}],
                     "tags": ["ffa"]},
                ]},
                {"month": "2026-11", "title": "November 2026", "entries": [
                    {"date": "2026-11-27", "headline": "Simandou first ore cargoes ramp",
                     "summary": "First long-haul Guinea bauxite ore cargoes scheduled, expanding Cape ton-mile demand.",
                     "sources": [{"publisher": "Gibson", "title": "Bulk Carrier Monthly", "date": "2026-11-27",
                                 "url": "https://gibsons.co.uk"}],
                     "tags": ["simandou", "ton-mile"]},
                ]},
            ]}
        ]}
    ],
}
open(os.path.join(S, "timeline_capesize.json"), "w", encoding="utf-8").write(json.dumps(tl_cape, indent=2))

scorecard = {
    "as_of": "2026-12-04",
    "forecasts": [
        {"segment": "Capesize", "horizon": "3M", "published": "2026-11-20", "direction": "UP", "target": 3400,
         "target_label": "BDI 3,400", "rationale": "Atlantic tightness + restocking pull", "confidence": "Medium",
         "broker": "Fearnleys", "verification": {"as_of": "2026-12-04", "status": "pending", "outcome": None}},
        {"segment": "VLCC", "horizon": "3M", "published": "2026-11-20", "direction": "DOWN", "target": 1180,
         "target_label": "BDTI 1,180", "rationale": "OPEC+ quota rollback", "confidence": "Low",
         "broker": "Gibson", "verification": {"as_of": "2026-12-04", "status": "hit", "outcome": 1210}},
    ],
}
open(os.path.join(S, "scorecard.json"), "w", encoding="utf-8").write(json.dumps(scorecard, indent=2))

desk = {
    "as_of": "2026-12-04",
    "questions": [
        {"id": "q1", "question": "What is driving the recent Capesize backwardation?",
         "answer": "Near-term Atlantic cargo flow has tightened prompt supply, while the forward curve prices in a seasonal soft patch after Chinese new year restocking completes.",
         "sources": [{"publisher": "Fearnleys", "title": "Weekly Dry Report", "date": "2026-11-27",
                     "url": "https://fearnleys.com"}],
         "tags": ["capesize", "ffa"], "updated": "2026-12-01"},
        {"id": "q2", "question": "How are Red Sea diversions still supporting tanker ton-miles?",
         "answer": "Bab el-Mandeb rerouting persists; Suezmax and Aframax VLCC hauls around the Cape add ~30% distance on the eastbound leg.",
         "sources": [{"publisher": "Gibson", "title": "Tanker Weekly", "date": "2026-11-28",
                     "url": "https://gibsons.co.uk"}],
         "tags": ["tanker", "red-sea"], "updated": "2026-11-28"},
    ],
}
open(os.path.join(S, "desk.json"), "w", encoding="utf-8").write(json.dumps(desk, indent=2))

links = {
    "as_of": "2026-12-04",
    "groups": [
        {"label": "Broker Research", "links": [
            {"label": "Fearnleys Weekly Dry", "url": "https://fearnleys.com", "publisher": "Fearnleys", "date": "2026-12-04"},
            {"label": "Gibson Tanker Monthly", "url": "https://gibsons.co.uk", "publisher": "Gibson", "date": "2026-12-01"},
        ]}
    ],
}
open(os.path.join(S, "links.json"), "w", encoding="utf-8").write(json.dumps(links, indent=2))

deals = {
    "as_of": "2026-12-04",
    "deals": [
        {"id": "d1", "date": "2026-12-02", "type": "S&P", "vessel": "Capesize 180k dwt 2015-built", "price": 28.5,
         "buyer": "UIL", "seller": "Zodiac", "broker": "Fearnleys", "notes": "SS/DD due 2027", "url": "https://fearnleys.com"},
        {"id": "d2", "date": "2026-11-30", "type": "S&P", "vessel": "MR1 38k dwt 2012-built", "price": 17.0,
         "buyer": "Danaos", "seller": "TMS", "broker": "Gibson", "notes": "BWTS fitted", "url": "https://gibsons.co.uk"},
    ],
}
open(os.path.join(S, "deals.json"), "w", encoding="utf-8").write(json.dumps(deals, indent=2))

broker_index = {
    "as_of": "2026-12-04",
    "publishers": [
        {"id": "fearnleys", "label": "Fearnleys", "series_file": "broker_series/fearnleys.json", "latest": "2026-12-04"}
    ],
}
open(os.path.join(S, "broker_series.json"), "w", encoding="utf-8").write(json.dumps(broker_index, indent=2))

broker_fearn = {
    "publisher": "fearnleys",
    "label": "Fearnleys",
    "as_of": "2026-12-04",
    "series": [
        {"id": "capesize_5y", "label": "Capesize 5-yr Secondhand", "unit": "$m", "latest": 28.5,
         "latest_date": "2026-02-15", "staleness_days": 293,
         "points": [{"date": "2026-02-15", "value": 28.5}]},
        {"id": "cape_nb", "label": "Capesize Newbuild", "unit": "$m", "latest": 71.0,
         "latest_date": "2026-12-01", "staleness_days": 3,
         "points": [{"date": "2026-12-01", "value": 71.0}]},
    ],
}
open(os.path.join(S, "broker_series_fearnleys.json"), "w", encoding="utf-8").write(json.dumps(broker_fearn, indent=2))

health = {
    "as_of": "2026-12-04",
    "pipelines": [
        {"id": "ffa_live", "label": "FFA Live Recorder", "status": "GREEN", "latest": "2026-12-04",
         "expected_cadence_hours": 12, "lag_hours": 3, "detail": "Last tick 06:42 UTC"},
        {"id": "broker_reports", "label": "Broker Report Ingest", "status": "AMBER", "latest": "2026-12-02",
         "expected_cadence_hours": 24, "lag_hours": 40, "detail": "Fearnleys weekly parsed"},
        {"id": "kb_embed", "label": "KB Embedding Build", "status": "RED", "latest": "2026-11-20",
         "expected_cadence_hours": 168, "lag_hours": 336, "detail": "Embedding job failed"},
    ],
}
open(os.path.join(S, "e2e_freshness.json"), "w", encoding="utf-8").write(json.dumps(health, indent=2))

print("samples written:", sorted(os.listdir(S)))
