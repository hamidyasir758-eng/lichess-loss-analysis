import io
import re
import sys
from pathlib import Path

import duckdb
import polars as pl
import zstandard as zstd

sys.stdout.reconfigure(encoding="utf-8")
pl.Config.set_tbl_cols(30)
pl.Config.set_tbl_width_chars(200)
pl.Config.set_tbl_rows(40)

HERE = Path(__file__).resolve()
BASE = next(p for p in HERE.parents if (p / "data").is_dir())
G = (BASE / "data" / "processed" / "games" / "*.parquet").as_posix()
M = (BASE / "data" / "processed" / "moves" / "*.parquet").as_posix()
CLEAN = (BASE / "data" / "processed" / "clean_games.parquet").as_posix()
RAW = BASE / "data" / "raw" / "lichess_2026-11_first2GB.pgn.zst"

con = duckdb.connect()
con.execute("SET memory_limit='2GB'")
con.execute(f"CREATE VIEW games AS SELECT * FROM read_parquet('{G}')")
con.execute(f"CREATE VIEW moves AS SELECT * FROM read_parquet('{M}')")
con.execute("""
CREATE VIEW mx AS
SELECT g.game_id, g.n_plies, g.termination, g.speed, g.utc_ts, m.mp
FROM games g
JOIN (SELECT game_id, max(ply) AS mp FROM moves GROUP BY game_id) m USING (game_id)
""")


def q(title, sql):
    print(f"\n===== {title} =====")
    cur = con.execute(sql)
    cols = [c[0] for c in cur.description]
    print(pl.DataFrame(cur.fetchall(), schema=cols, orient="row"))


q("A. SIZE OF THE DIFFERENCE (n_plies minus parsed plies)", """
SELECT n_plies - mp AS diff, count(*) AS games
FROM mx WHERE n_plies <> mp GROUP BY 1 ORDER BY games DESC LIMIT 10
""")

q("B. MISMATCH SHARE BY TERMINATION", """
SELECT termination, count(*) AS games,
  count(*) FILTER (WHERE n_plies <> mp) AS mismatches,
  round(100.0 * count(*) FILTER (WHERE n_plies <> mp) / count(*), 2) AS pct
FROM mx GROUP BY 1 ORDER BY games DESC
""")

q("C. TIME FORFEIT SHARE INSIDE EACH SPEED (analysed vs not)", f"""
SELECT speed, use_for_mistakes AS analysed, count(*) AS games,
  round(100 * avg((termination = 'Time forfeit')::INT), 1) AS pct_time_forfeit
FROM read_parquet('{CLEAN}') GROUP BY 1, 2 ORDER BY 1, 2
""")

# D. look at the raw text of the 5 earliest mismatched games
rows = con.execute("""
SELECT game_id, n_plies, mp FROM mx WHERE n_plies <> mp ORDER BY utc_ts LIMIT 5
""").fetchall()
want = {r[0]: r for r in rows}
print("\n===== D. FIRST 5 MISMATCHED GAMES: RAW TEXT =====")

with open(RAW, "rb") as f:
    reader = zstd.ZstdDecompressor().stream_reader(f)
    text = io.TextIOWrapper(reader, encoding="utf-8", errors="replace")
    cur = None
    for line in text:
        if line.startswith("[Site "):
            cur = line.strip().rstrip("]").rstrip('"').rsplit("/", 1)[-1]
        elif cur in want and line.strip() and not line.startswith("["):
            gid, n_pl, mp = want.pop(cur)
            stripped = re.sub(r"\{[^}]*\}", " ", line)
            tokens = [t for t in stripped.split()
                      if not re.match(r"^\d+\.+$", t)
                      and t not in ("1-0", "0-1", "1/2-1/2", "*")]
            print(f"\n--- game {gid}")
            print("comments in text:", line.count("{"),
                  "| real moves in text:", len(tokens),
                  "| parsed plies:", mp)
            print("START:", line[:250].rstrip())
            print("END:  ", line.rstrip()[-250:])
            cur = None
            if not want:
                break