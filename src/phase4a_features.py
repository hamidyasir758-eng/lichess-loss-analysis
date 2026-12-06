import sys
from pathlib import Path

import duckdb
import polars as pl

sys.stdout.reconfigure(encoding="utf-8")
pl.Config.set_tbl_cols(30)
pl.Config.set_tbl_width_chars(200)
pl.Config.set_tbl_rows(60)

HERE = Path(__file__).resolve()
BASE = next(p for p in HERE.parents if (p / "data").is_dir())
PROC = BASE / "data" / "processed"
CLEAN = (PROC / "clean_games.parquet").as_posix()
MOVE_FILES = sorted((PROC / "moves").glob("*.parquet"))
OUT_DIR = PROC / "moves_features"
OUT_DIR.mkdir(exist_ok=True)
for old in OUT_DIR.glob("*.parquet"):
    old.unlink()
TMP = BASE / "data" / "interim" / "duck_tmp"
TMP.mkdir(parents=True, exist_ok=True)

con = duckdb.connect()
con.execute("SET memory_limit='1500MB'")
con.execute("SET preserve_insertion_order=false")
con.execute(f"SET temp_directory='{TMP.as_posix()}'")
con.execute("""
CREATE MACRO band(e) AS
  CASE WHEN e < 1000 THEN '<1000'
       WHEN e < 1400 THEN '1000-1399'
       WHEN e < 1800 THEN '1400-1799'
       WHEN e < 2200 THEN '1800-2199'
       ELSE '2200+' END
""")

SQL = """
COPY (
WITH m AS (
  SELECT m.game_id, m.ply, m.san, m.annotation, m.piece, m.is_capture, m.dest,
         m.eval_cp, m.mate, m.clk_sec,
         g.speed, g.base_sec, g.inc_sec, g.white_elo, g.black_elo, g.result
  FROM read_parquet('{part}') m
  JOIN read_parquet('{clean}') g USING (game_id)
  WHERE g.use_for_mistakes
),
w AS (
  SELECT *,
    (ply % 2 = 1) AS mover_is_white,
    CASE WHEN mate IS NOT NULL THEN
           CASE WHEN mate > 0 THEN 100.0
                WHEN mate < 0 THEN 0.0
                WHEN ply % 2 = 1 THEN 100.0 ELSE 0.0 END
         WHEN eval_cp IS NOT NULL THEN
           50 + 50 * (2 / (1 + exp(-0.00368208 * eval_cp)) - 1)
    END AS win_white
  FROM m
),
l AS (
  SELECT *,
    lag(win_white) OVER (PARTITION BY game_id ORDER BY ply) AS prev_win_white,
    lag(clk_sec, 2) OVER (PARTITION BY game_id ORDER BY ply) AS prev_own_clk
  FROM w
),
f AS (
  SELECT *,
    coalesce(prev_own_clk, CASE WHEN ply <= 2 THEN base_sec END) AS clk_before,
    CASE WHEN prev_win_white IS NULL OR win_white IS NULL THEN NULL
         WHEN mover_is_white THEN prev_win_white - win_white
         ELSE win_white - prev_win_white END AS win_loss
  FROM l
)
SELECT
  game_id, ply, (ply + 1) // 2 AS move_no, mover_is_white,
  CASE WHEN mover_is_white THEN white_elo ELSE black_elo END AS mover_elo,
  band(CASE WHEN mover_is_white THEN white_elo ELSE black_elo END) AS mover_band,
  speed, san, annotation, piece, is_capture, dest, eval_cp, mate,
  clk_sec AS clk_after, clk_before,
  greatest(0, clk_before + inc_sec - clk_sec) AS think_time,
  CASE WHEN clk_before IS NULL THEN NULL
       WHEN clk_before < 5 THEN '0: <5s'
       WHEN clk_before < 10 THEN '1: 5-10s'
       WHEN clk_before < 30 THEN '2: 10-30s'
       WHEN clk_before < 60 THEN '3: 30-60s'
       WHEN clk_before < 180 THEN '4: 1-3min'
       ELSE '5: 3min+' END AS tp_bucket,
         CASE WHEN prev_win_white IS NULL THEN NULL
       WHEN mover_is_white THEN prev_win_white
       ELSE 100 - prev_win_white END AS win_before,
  clk_before / NULLIF(base_sec, 0) AS clk_frac,
  win_loss,
  CASE WHEN win_loss IS NULL THEN NULL
       WHEN win_loss >= 15 THEN 'blunder'
       WHEN win_loss >= 10 THEN 'mistake'
       WHEN win_loss >= 5 THEN 'inaccuracy'
       ELSE 'ok' END AS label,
  CASE WHEN result = '1/2-1/2' THEN 0.5
       WHEN (result = '1-0') = mover_is_white THEN 1.0
       ELSE 0.0 END AS mover_score
FROM f
) TO '{out}' (FORMAT PARQUET, COMPRESSION ZSTD)
"""

print(f"Processing {len(MOVE_FILES)} move files, one at a time...")
for i, part in enumerate(MOVE_FILES):
    out = OUT_DIR / f"part_{i:04d}.parquet"
    con.execute(SQL.format(part=part.as_posix(), clean=CLEAN, out=out.as_posix()))
    print(f"  {i + 1}/{len(MOVE_FILES)} done")

OUT = (OUT_DIR / "*.parquet").as_posix()
con.execute(f"CREATE VIEW f AS SELECT * FROM read_parquet('{OUT}')")


def q(title, sql):
    print(f"\n===== {title} =====")
    cur = con.execute(sql)
    cols = [c[0] for c in cur.description]
    print(pl.DataFrame(cur.fetchall(), schema=cols, orient="row"))


q("1. SIZE", "SELECT count(*) AS move_rows, count(DISTINCT game_id) AS games FROM f")

q("2. OUR LABELS (all moves)", """
SELECT coalesce(label, '(no loss: first ply or missing eval)') AS label, count(*) AS moves,
  round(100.0 * count(*) / sum(count(*)) OVER (), 2) AS pct
FROM f GROUP BY 1 ORDER BY moves DESC
""")

q("3. CALIBRATION: our label vs LICHESS mark (share of each Lichess mark)", """
SELECT coalesce(annotation, '(none)') AS lichess_mark, label, count(*) AS n,
  round(100.0 * count(*) / sum(count(*)) OVER (
        PARTITION BY coalesce(annotation, '(none)')), 1) AS pct_of_mark
FROM f WHERE label IS NOT NULL GROUP BY 1, 2 ORDER BY 1, 2
""")

q("4. WIN% LOSS RANGE PER LICHESS MARK (should rise with severity)", """
SELECT coalesce(annotation, '(none)') AS lichess_mark, count(*) AS n,
  round(approx_quantile(win_loss, 0.05), 1) AS p05,
  round(approx_quantile(win_loss, 0.50), 1) AS median,
  round(approx_quantile(win_loss, 0.95), 1) AS p95
FROM f WHERE win_loss IS NOT NULL GROUP BY 1 ORDER BY median
""")

q("5. FIRST LOOK AT Q2: share of moves that are mistake/blunder, by speed and time left", """
SELECT speed, tp_bucket, count(*) AS moves,
  round(100.0 * avg((label IN ('mistake','blunder'))::INT), 2) AS pct_mistake_or_blunder
FROM f WHERE label IS NOT NULL AND tp_bucket IS NOT NULL
GROUP BY 1, 2 ORDER BY 1, 2
""")

q("6. MISSING VALUES", """
SELECT round(100.0 * avg((clk_before IS NULL)::INT), 2) AS pct_clk_before_null,
       round(100.0 * avg((win_loss IS NULL)::INT), 2) AS pct_win_loss_null,
       round(100.0 * avg((think_time IS NULL)::INT), 2) AS pct_think_time_null
FROM f
""")

q("7. THINK TIME (seconds)", """
SELECT round(avg(think_time), 2) AS mean,
       round(approx_quantile(think_time, 0.5), 2) AS median,
       round(approx_quantile(think_time, 0.99), 1) AS p99,
       round(max(think_time), 1) AS max
FROM f
""")