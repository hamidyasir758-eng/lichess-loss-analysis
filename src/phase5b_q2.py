import sys
from pathlib import Path

import duckdb
import polars as pl

sys.stdout.reconfigure(encoding="utf-8")
pl.Config.set_tbl_cols(30)
pl.Config.set_tbl_width_chars(200)
pl.Config.set_tbl_rows(130)

BASE = next(p for p in Path(__file__).resolve().parents if (p / "data").is_dir())
PROC = BASE / "data" / "processed"
MOVES = (PROC / "moves_features" / "*.parquet").as_posix()
CLEAN = (PROC / "clean_games.parquet").as_posix()
CELLS = (PROC / "q1q2_cells.parquet").as_posix()
TMP = BASE / "data" / "interim" / "duck_tmp"
TMP.mkdir(parents=True, exist_ok=True)

con = duckdb.connect()
con.execute("SET memory_limit='1500MB'")
con.execute(f"SET temp_directory='{TMP.as_posix()}'")
con.execute("SET preserve_insertion_order=false")

con.execute("""
CREATE MACRO band_rank(x) AS
  CASE x WHEN '<1000' THEN 1 WHEN '1000-1399' THEN 2 WHEN '1400-1799' THEN 3
         WHEN '1800-2199' THEN 4 ELSE 5 END
""")

con.execute(f"""
CREATE VIEW rawm AS
SELECT m.game_id, m.speed, m.mover_band AS band, m.move_no, m.win_before, m.label,
       m.clk_before / NULLIF(g.base_sec + 40 * g.inc_sec, 0) AS clk_norm
FROM read_parquet('{MOVES}') m
JOIN (SELECT game_id, base_sec, inc_sec FROM read_parquet('{CLEAN}')) g
  ON m.game_id = g.game_id
""")

con.execute("""
CREATE VIEW base AS
SELECT game_id, speed, band, move_no, clk_norm,
  CASE WHEN move_no <= 5 THEN '01-05'
       WHEN move_no <= 10 THEN '06-10'
       WHEN move_no <= 15 THEN '11-15'
       WHEN move_no <= 20 THEN '16-20'
       WHEN move_no <= 30 THEN '21-30'
       WHEN move_no <= 40 THEN '31-40'
       WHEN move_no <= 60 THEN '41-60'
       ELSE '61+' END AS mr,
  CASE WHEN clk_norm < 0.05 THEN '0: <5%'
       WHEN clk_norm < 0.10 THEN '1: 5-10%'
       WHEN clk_norm < 0.20 THEN '2: 10-20%'
       WHEN clk_norm < 0.40 THEN '3: 20-40%'
       ELSE '4: 40%+' END AS tl,
  (label IN ('mistake', 'blunder'))::INT AS bad
FROM rawm
WHERE label IS NOT NULL AND clk_norm IS NOT NULL AND clk_norm <= 1.0
  AND win_before BETWEEN 20 AND 80
""")

con.execute(f"""
COPY (SELECT speed, band, mr, tl, count(*) AS n, sum(bad) AS bad_moves
      FROM base GROUP BY ALL) TO '{CELLS}' (FORMAT PARQUET, COMPRESSION ZSTD)
""")
print("Saved:", CELLS)


def q(title, sql):
    print(f"\n===== {title} =====")
    cur = con.execute(sql)
    cols = [c[0] for c in cur.description]
    print(pl.DataFrame(cur.fetchall(), schema=cols, orient="row"))


q("Q1-HEATMAP DATA (blitz): rate by move range and time left", f"""
SELECT mr AS move_range, tl AS time_left, sum(n) AS moves,
       round(100.0 * sum(bad_moves) / sum(n), 2) AS rate_pct
FROM read_parquet('{CELLS}') WHERE speed = 'blitz'
GROUP BY 1, 2 ORDER BY 1, 2
""")

q("Q2-1. RATE BY RATING BAND AND TIME LEFT (moves 11-40, balanced positions, 95% CI)", """
WITH g AS (
  SELECT speed, band, tl, game_id, count(*) AS n, sum(bad) AS b
  FROM base WHERE mr IN ('11-15', '16-20', '21-30', '31-40') GROUP BY ALL),
c AS (
  SELECT speed, band, tl, sum(n) AS n, sum(b) AS b, count(*) AS games
  FROM g GROUP BY ALL),
v AS (
  SELECT g.speed, g.band, g.tl,
         sum(power(g.b - (c.b::DOUBLE / c.n) * g.n, 2)) AS ss
  FROM g JOIN c ON g.speed = c.speed AND g.band = c.band AND g.tl = c.tl
  GROUP BY g.speed, g.band, g.tl)
SELECT c.speed, c.band, c.tl AS time_left, c.n AS moves, c.games,
  round(100.0 * c.b / c.n, 2) AS rate_pct,
  round(196.0 * sqrt(c.games::DOUBLE / greatest(c.games - 1, 1) * v.ss) / c.n, 2) AS ci_plus_minus
FROM c JOIN v ON c.speed = v.speed AND c.band = v.band AND c.tl = v.tl
ORDER BY c.speed, band_rank(c.band), c.tl
""")

q("Q2-2. LOW TIME (<10% left) VS COMFORTABLE (20%+ left), MOVE RANGE HELD FIXED", """
WITH cells AS (
  SELECT speed, band, mr,
    count(*) FILTER (WHERE clk_norm < 0.10) AS n_low,
    sum(bad) FILTER (WHERE clk_norm < 0.10) AS b_low,
    count(*) FILTER (WHERE clk_norm >= 0.20) AS n_hi,
    sum(bad) FILTER (WHERE clk_norm >= 0.20) AS b_hi
  FROM base WHERE mr IN ('11-15', '16-20', '21-30', '31-40') GROUP BY ALL)
SELECT speed, band,
  sum(n_low) AS low_time_moves,
  round(100.0 * sum(b_low)::DOUBLE / sum(n_low), 2) AS rate_low_time,
  round(100.0 * sum(b_hi)::DOUBLE / sum(n_hi), 2) AS rate_comfortable,
  round(100.0 * sum(n_low * (b_low::DOUBLE / n_low - b_hi::DOUBLE / n_hi)) / sum(n_low), 2)
    AS adjusted_diff_pp
FROM cells WHERE n_low >= 200 AND n_hi >= 200
GROUP BY speed, band ORDER BY speed, band_rank(band)
""")