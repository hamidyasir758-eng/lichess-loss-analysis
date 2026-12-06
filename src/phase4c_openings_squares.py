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
CLEAN = (PROC / "clean_games.parquet").as_posix()
MOVES = (PROC / "moves_features" / "*.parquet").as_posix()
UPSET = (PROC / "upset_games.parquet").as_posix()
OPEN = (PROC / "opening_stats.parquet").as_posix()
SQ = (PROC / "square_stats.parquet").as_posix()
TMP = BASE / "data" / "interim" / "duck_tmp"
TMP.mkdir(parents=True, exist_ok=True)

con = duckdb.connect()
con.execute("SET memory_limit='1500MB'")
con.execute(f"SET temp_directory='{TMP.as_posix()}'")
con.execute("SET preserve_insertion_order=false")

# ---------- Q4: games with a rating gap of at least 100 ----------
con.execute(f"""
COPY (
SELECT game_id, speed, event_kind, termination, eco, opening,
  trim(split_part(opening, ':', 1)) AS family,
  trim(split_part(split_part(opening, ':', 2), ',', 1)) AS variation,
  (white_elo < black_elo) AS lower_is_white,
  least(white_elo, black_elo) AS lower_elo,
  greatest(white_elo, black_elo) AS higher_elo,
  abs(white_elo - black_elo) AS gap,
  CASE WHEN abs(white_elo - black_elo) < 200 THEN '100-199'
       WHEN abs(white_elo - black_elo) < 400 THEN '200-399'
       ELSE '400+' END AS gap_bucket,
  CASE WHEN result = '1/2-1/2' THEN 0.5
       WHEN (result = '1-0') = (white_elo < black_elo) THEN 1.0
       ELSE 0.0 END AS lower_score,
  1.0 / (1.0 + power(10.0, abs(white_elo - black_elo) / 400.0)) AS lower_expected
FROM read_parquet('{CLEAN}')
WHERE abs(white_elo - black_elo) >= 100
) TO '{UPSET}' (FORMAT PARQUET, COMPRESSION ZSTD)
""")

con.execute(f"""
COPY (
SELECT family, variation, speed, lower_is_white, gap_bucket,
  count(*) AS games,
  sum((lower_score = 1.0)::INT) AS lower_wins,
  sum((lower_score = 0.5)::INT) AS draws,
  sum(lower_score) AS score_sum,
  sum(lower_expected) AS expected_sum
FROM read_parquet('{UPSET}')
GROUP BY ALL
) TO '{OPEN}' (FORMAT PARQUET, COMPRESSION ZSTD)
""")

# ---------- Q5: square statistics from analysed games ----------
con.execute(f"""
COPY (
SELECT mover_is_white, dest, mover_band, speed,
  count(*) AS moves,
  sum(is_capture::INT) AS captures,
  count(*) FILTER (WHERE label IS NOT NULL) AS labelled_moves,
  count(*) FILTER (WHERE label IN ('mistake', 'blunder')) AS mistakes_blunders,
  count(*) FILTER (WHERE label = 'blunder') AS blunders
FROM read_parquet('{MOVES}')
WHERE dest IS NOT NULL
GROUP BY ALL
) TO '{SQ}' (FORMAT PARQUET, COMPRESSION ZSTD)
""")
print("Saved: upset_games.parquet, opening_stats.parquet, square_stats.parquet")

con.execute(f"CREATE VIEW up AS SELECT * FROM read_parquet('{UPSET}')")


def q(title, sql):
    print(f"\n===== {title} =====")
    cur = con.execute(sql)
    cols = [c[0] for c in cur.description]
    print(pl.DataFrame(cur.fetchall(), schema=cols, orient="row"))


STATS = """
  count(*) AS games,
  round(100 * avg((lower_score = 1.0)::INT), 2) AS lower_win_pct,
  round(100 * avg(lower_score), 2) AS score_pct,
  round(100 * avg(lower_expected), 2) AS expected_pct,
  round(100 * avg(lower_score - lower_expected), 2) AS excess_pct
"""

q("Q4-1. UPSET GAMES BY GAP (lower-rated player's results)",
  f"SELECT gap_bucket, {STATS} FROM up GROUP BY 1 ORDER BY 1")

q("Q4-2. BY SPEED", f"SELECT speed, {STATS} FROM up GROUP BY 1 ORDER BY 1")

q("Q4-3. BY COLOUR OF THE LOWER-RATED PLAYER",
  f"SELECT lower_is_white, {STATS} FROM up GROUP BY 1 ORDER BY 1")

q("Q4-4. TOP 12 OPENING FAMILIES BY NUMBER OF GAMES",
  f"SELECT family, {STATS} FROM up GROUP BY 1 ORDER BY games DESC LIMIT 12")

q("Q4-5. HOW DEEP CAN THE OPENING TREE GO? (family + variation pairs)", """
WITH c AS (SELECT family, variation, count(*) AS n FROM up GROUP BY 1, 2)
SELECT count(*) AS pairs,
  count(*) FILTER (WHERE n >= 500) AS ge_500_games,
  count(*) FILTER (WHERE n >= 1000) AS ge_1000_games,
  count(*) FILTER (WHERE n >= 2000) AS ge_2000_games,
  round(100.0 * sum(n) FILTER (WHERE n >= 1000) / sum(n), 1) AS pct_games_in_pairs_ge_1000
FROM c
""")

for order, name in (("DESC", "HIGHEST"), ("ASC", "LOWEST")):
    q(f"Q4-6. PREVIEW ONLY, NOT A RESULT: {name} excess score (families with 3000+ games)",
      f"""SELECT family, lower_is_white, {STATS} FROM up
          GROUP BY 1, 2 HAVING count(*) >= 3000 ORDER BY excess_pct {order} LIMIT 8""")

q("Q5-1. TOP 10 SQUARES BY CAPTURES", f"""
SELECT dest, sum(captures) AS captures,
  round(100.0 * sum(captures) / sum(sum(captures)) OVER (), 2) AS pct_of_captures
FROM read_parquet('{SQ}') GROUP BY dest ORDER BY captures DESC LIMIT 10
""")

q("Q5-2. TOP 10 SQUARES BY NUMBER OF MISTAKES + BLUNDERS", f"""
SELECT dest, sum(mistakes_blunders) AS mistakes_blunders,
  round(100.0 * sum(mistakes_blunders) / sum(sum(mistakes_blunders)) OVER (), 2) AS pct_of_all
FROM read_parquet('{SQ}') GROUP BY dest ORDER BY mistakes_blunders DESC LIMIT 10
""")

q("Q5-3. TOP 10 SQUARES BY MISTAKE RATE (100,000+ labelled moves)", f"""
SELECT dest, sum(labelled_moves) AS labelled_moves,
  sum(mistakes_blunders) AS mistakes_blunders,
  round(100.0 * sum(mistakes_blunders) / sum(labelled_moves), 2) AS mistake_rate_pct
FROM read_parquet('{SQ}') GROUP BY dest
HAVING sum(labelled_moves) >= 100000 ORDER BY mistake_rate_pct DESC LIMIT 10
""")

q("Q5-4. SANITY", f"""
SELECT (SELECT sum(moves) FROM read_parquet('{SQ}')) AS moves_in_square_stats,
  (SELECT count(*) FROM read_parquet('{MOVES}') WHERE dest IS NOT NULL) AS moves_with_dest,
  (SELECT count(*) FROM read_parquet('{MOVES}') WHERE dest IS NULL) AS moves_without_dest,
  (SELECT count(DISTINCT dest) FROM read_parquet('{SQ}')) AS squares_present
""")