"""Rewrite a jsonl.gz whose writer was killed mid-member (keeps every readable line)."""
import gzip, json, sys
p = sys.argv[1]
rows = []
try:
    with gzip.open(p, "rt", encoding="utf-8") as f:
        for l in f:
            if l.strip():
                try:
                    json.loads(l); rows.append(l if l.endswith("\n") else l + "\n")
                except json.JSONDecodeError:
                    break
except EOFError:
    pass
with gzip.open(p, "wt", encoding="utf-8") as f:
    f.writelines(rows)
print(f"[gz_repair] {p}: kept {len(rows)} lines")
