import sys
from pathlib import Path

import duckdb
import polars as pl

sys.stdout.reconfigure(encoding="utf-8")
pl.Config.set_tbl_cols(30)
pl.Config.set_tbl_width_chars(200)
pl.Config.set_tbl_rows(60)

BASE = next(p for p in Path(__file__).resolve().parents if (p / "data").is_dir())
PROC = BASE / "data" / "processed"
MOVES = (PROC / "moves_features" / "*.parquet").as_posix()
CLEAN = (PROC / "clean_games.parquet").as_posix()
OUT = (PROC / "q2_adjusted_diff.parquet").as_posix()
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

# Per player, per (speed, band, move range): how many moves and how many mistakes/blunders
# when time was LOW (<10% of the clock left) and when it was COMFORTABLE (20%+ left).
# Same filters as phase 5b: balanced positions, moves 11-40, valid clock.
con.execute(f"""
CREATE TABLE pc AS
SELECT speed, band, mr, pid,
  count(*) FILTER (WHERE low) AS nl,
  coalesce(sum(bad) FILTER (WHERE low), 0) AS bl,
  count(*) FILTER (WHERE NOT low) AS nh,
  coalesce(sum(bad) FILTER (WHERE NOT low), 0) AS bh
FROM (
  SELECT m.speed, m.mover_band AS band,
    CASE WHEN m.mover_is_white THEN c.white_id ELSE c.black_id END AS pid,
    CASE WHEN m.move_no <= 15 THEN 'a' WHEN m.move_no <= 20 THEN 'b'
         WHEN m.move_no <= 30 THEN 'c' ELSE 'd' END AS mr,
    (m.clk_before / NULLIF(c.base_sec + 40 * c.inc_sec, 0) < 0.10) AS low,
    (m.label IN ('mistake', 'blunder'))::INT AS bad
  FROM read_parquet('{MOVES}') m
  JOIN read_parquet('{CLEAN}') c ON m.game_id = c.game_id
  WHERE m.label IS NOT NULL AND m.clk_before IS NOT NULL
    AND m.win_before BETWEEN 20 AND 80 AND m.move_no BETWEEN 11 AND 40
    AND m.clk_before / NULLIF(c.base_sec + 40 * c.inc_sec, 0) <= 1.0
    AND (m.clk_before / NULLIF(c.base_sec + 40 * c.inc_sec, 0) < 0.10
         OR m.clk_before / NULLIF(c.base_sec + 40 * c.inc_sec, 0) >= 0.20)
) GROUP BY ALL
""")

sql = """
WITH cc AS (
  SELECT speed, band, mr, sum(nl) AS big_nl, sum(bl) AS big_bl,
         sum(nh) AS big_nh, sum(bh) AS big_bh
  FROM pc GROUP BY ALL HAVING sum(nl) >= 200 AND sum(nh) >= 200),
w AS (
  SELECT *, big_nl::DOUBLE / sum(big_nl) OVER (PARTITION BY speed, band) AS wgt,
         big_bl::DOUBLE / big_nl AS p_low, big_bh::DOUBLE / big_nh AS p_hi
  FROM cc),
infl AS (
  SELECT pc.speed, pc.band, pc.pid,
    sum(w.wgt * ((pc.bl - w.p_low * pc.nl) / w.big_nl
               - (pc.bh - w.p_hi * pc.nh) / w.big_nh)) AS i
  FROM pc JOIN w USING (speed, band, mr)
  GROUP BY pc.speed, pc.band, pc.pid),
est AS (
  SELECT speed, band, sum(wgt * (p_low - p_hi)) AS delta, sum(big_nl) AS low_moves,
         sum(wgt * p_low) AS rate_low, sum(wgt * p_hi) AS rate_comfortable
  FROM w GROUP BY speed, band),
vr AS (
  SELECT speed, band, count(*) AS np, sum(i * i) AS ss FROM infl GROUP BY speed, band)
SELECT e.speed, e.band, v.np AS players, e.low_moves,
  round(100 * e.rate_low, 2) AS rate_low_time,
  round(100 * e.rate_comfortable, 2) AS rate_comfortable,
  round(100 * e.delta, 2) AS adjusted_diff_pp,
  round(196 * sqrt(v.np::DOUBLE / greatest(v.np - 1, 1) * v.ss), 2) AS ci_plus_minus
FROM est e JOIN vr v USING (speed, band)
ORDER BY e.speed, band_rank(e.band)
"""
cur = con.execute(sql)
cols = [c[0] for c in cur.description]
res = pl.DataFrame(cur.fetchall(), schema=cols, orient="row")
res.write_parquet(OUT)

print("\n===== Q2-3. LOW TIME (<10% left) VS COMFORTABLE (20%+ left), WITH 95% CI =====")
print("(move range held fixed; CI clusters on the mover, since one player's moves are related)")
print(res.with_columns((pl.col("adjusted_diff_pp").abs() > pl.col("ci_plus_minus"))
                       .alias("clear_of_zero")))