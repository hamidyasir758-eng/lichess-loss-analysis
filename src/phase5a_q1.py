import sys
from pathlib import Path

import duckdb
import polars as pl

sys.stdout.reconfigure(encoding="utf-8")
pl.Config.set_tbl_cols(30)
pl.Config.set_tbl_width_chars(200)
pl.Config.set_tbl_rows(80)

BASE = next(p for p in Path(__file__).resolve().parents if (p / "data").is_dir())
PROC = BASE / "data" / "processed"
MOVES = (PROC / "moves_features" / "*.parquet").as_posix()
CLEAN = (PROC / "clean_games.parquet").as_posix()
TMP = BASE / "data" / "interim" / "duck_tmp"
TMP.mkdir(parents=True, exist_ok=True)

con = duckdb.connect()
con.execute("SET memory_limit='1500MB'")
con.execute(f"SET temp_directory='{TMP.as_posix()}'")
con.execute("SET preserve_insertion_order=false")

con.execute(f"""
CREATE VIEW mv AS
SELECT m.move_no, m.speed, m.label, m.win_before, m.clk_before, m.clk_frac,
       g.base_sec, g.inc_sec,
       m.clk_before / NULLIF(g.base_sec + 40 * g.inc_sec, 0) AS clk_norm,
       (m.label IN ('mistake', 'blunder')) AS bad
FROM read_parquet('{MOVES}') m
JOIN (SELECT game_id, base_sec, inc_sec FROM read_parquet('{CLEAN}')) g
  ON m.game_id = g.game_id
""")


def q(title, sql):
    print(f"\n===== {title} =====")
    cur = con.execute(sql)
    cols = [c[0] for c in cur.description]
    print(pl.DataFrame(cur.fetchall(), schema=cols, orient="row"))


q("A1. IS clk_frac SANE? (moves with a known clock)", """
SELECT count(*) AS moves,
  round(100.0 * avg((clk_frac > 1)::INT), 2) AS pct_frac_over_1,
  round(100.0 * avg((clk_frac > 2)::INT), 3) AS pct_frac_over_2,
  round(max(clk_frac), 1) AS max_frac,
  round(100.0 * avg((clk_norm > 1)::INT), 3) AS pct_norm_over_1,
  round(max(clk_norm), 2) AS max_norm
FROM mv WHERE clk_before IS NOT NULL
""")

q("A2. THE 10 MOST COMMON TIME CONTROLS", """
SELECT base_sec, inc_sec, count(*) AS moves,
  round(100.0 * avg((clk_frac > 1)::INT), 1) AS pct_frac_over_1,
  round(max(clk_frac), 1) AS max_frac,
  round(max(clk_norm), 2) AS max_norm
FROM mv WHERE clk_before IS NOT NULL
GROUP BY 1, 2 ORDER BY moves DESC LIMIT 10
""")

q("A3. TIME CONTROLS WITH THE LARGEST clk_frac (1000+ moves)", """
SELECT base_sec, inc_sec, count(*) AS moves,
  round(max(clk_frac), 1) AS max_frac,
  round(max(clk_norm), 2) AS max_norm
FROM mv WHERE clk_frac IS NOT NULL
GROUP BY 1, 2 HAVING count(*) >= 1000
ORDER BY max_frac DESC NULLS LAST LIMIT 6
""")

MOVE_BIN = """
CASE WHEN move_no <= 5 THEN '01-05'
     WHEN move_no <= 10 THEN '06-10'
     WHEN move_no <= 15 THEN '11-15'
     WHEN move_no <= 20 THEN '16-20'
     WHEN move_no <= 30 THEN '21-30'
     WHEN move_no <= 40 THEN '31-40'
     WHEN move_no <= 60 THEN '41-60'
     ELSE '61+' END
"""

q("B1. Q1: MISTAKE+BLUNDER RATE BY MOVE NUMBER (all vs balanced positions)", f"""
SELECT speed, {MOVE_BIN} AS move_range,
  count(*) AS labelled_moves,
  round(100.0 * avg(bad::INT), 2) AS rate_all,
  count(*) FILTER (WHERE win_before BETWEEN 20 AND 80) AS balanced_moves,
  round(100.0 * avg(bad::INT) FILTER (WHERE win_before BETWEEN 20 AND 80), 2)
    AS rate_balanced
FROM mv WHERE label IS NOT NULL
GROUP BY 1, 2 ORDER BY 1, 2
""")

q("B2. Q1: RATE BY TIME LEFT (clk_norm = clock / (base + 40*inc)), balanced positions only", """
SELECT speed,
  CASE WHEN clk_norm < 0.02 THEN '0: <2%'
       WHEN clk_norm < 0.05 THEN '1: 2-5%'
       WHEN clk_norm < 0.10 THEN '2: 5-10%'
       WHEN clk_norm < 0.20 THEN '3: 10-20%'
       WHEN clk_norm < 0.40 THEN '4: 20-40%'
       ELSE '5: 40%+' END AS time_left,
  count(*) AS moves,
  round(100.0 * avg(bad::INT), 2) AS rate_balanced
FROM mv
WHERE label IS NOT NULL AND clk_norm IS NOT NULL AND win_before BETWEEN 20 AND 80
GROUP BY 1, 2 ORDER BY 1, 2
""")