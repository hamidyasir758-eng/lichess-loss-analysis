import sys
from pathlib import Path

import duckdb
import polars as pl

sys.stdout.reconfigure(encoding="utf-8")
pl.Config.set_tbl_cols(30)
pl.Config.set_tbl_width_chars(200)
pl.Config.set_tbl_rows(40)

HERE = Path(__file__).resolve()
BASE = next(p for p in HERE.parents if (p / "data").is_dir())
G = (BASE / "data" / "processed" / "games" / "*.parquet").as_posix()
M = (BASE / "data" / "processed" / "moves" / "*.parquet").as_posix()
OUT = (BASE / "data" / "processed" / "clean_games.parquet").as_posix()

con = duckdb.connect()
con.execute("SET memory_limit='2GB'")
con.execute(f"CREATE VIEW games AS SELECT * FROM read_parquet('{G}')")
con.execute(f"CREATE VIEW moves AS SELECT * FROM read_parquet('{M}')")

# Provisional rating bands (we can change them after seeing the counts)
con.execute("""
CREATE MACRO band(e) AS
  CASE WHEN e < 1000 THEN '<1000'
       WHEN e < 1400 THEN '1000-1399'
       WHEN e < 1800 THEN '1400-1799'
       WHEN e < 2200 THEN '1800-2199'
       ELSE '2200+' END
""")

con.execute("""
CREATE VIEW clean AS
SELECT *,
       (has_clk AND has_eval) AS use_for_mistakes,
       band(white_elo) AS white_band,
       band(black_elo) AS black_band,
       abs(white_elo - black_elo) AS elo_gap
FROM games
WHERE result IN ('1-0', '0-1', '1/2-1/2')
  AND termination NOT IN ('Abandoned', 'Unterminated', 'Rules infraction')
  AND speed IN ('bullet', 'blitz', 'rapid', 'classical')
""")

BAND_ORDER = ("CASE b WHEN '<1000' THEN 1 WHEN '1000-1399' THEN 2 "
              "WHEN '1400-1799' THEN 3 WHEN '1800-2199' THEN 4 ELSE 5 END")


def q(title, sql):
    print(f"\n===== {title} =====")
    cur = con.execute(sql)
    cols = [c[0] for c in cur.description]
    rows = cur.fetchall()
    print(pl.DataFrame(rows, schema=cols, orient="row"))


q("1. DUPLICATE CHECK", """
SELECT count(*) AS total_rows, count(DISTINCT game_id) AS distinct_game_ids FROM games
""")

q("2. FILTER WATERFALL (how many games survive each step)", """
WITH f AS (
  SELECT (result IN ('1-0','0-1','1/2-1/2')) AS ok_result,
         (termination NOT IN ('Abandoned','Unterminated','Rules infraction')) AS ok_term,
         (speed IN ('bullet','blitz','rapid','classical')) AS ok_speed,
         has_clk, has_eval
  FROM games)
SELECT count(*) AS all_games,
  count(*) FILTER (WHERE ok_result) AS s1_valid_result,
  count(*) FILTER (WHERE ok_result AND ok_term) AS s2_proper_ending,
  count(*) FILTER (WHERE ok_result AND ok_term AND ok_speed) AS s3_main_speeds,
  count(*) FILTER (WHERE ok_result AND ok_term AND ok_speed AND has_clk AND has_eval)
      AS s4_analysed_with_clock
FROM f
""")

q("3. ANALYSED vs NOT ANALYSED (is the 10% a fair sample?)", """
SELECT use_for_mistakes, count(*) AS games,
  round(avg(white_elo), 0) AS avg_white_elo,
  round(avg(black_elo), 0) AS avg_black_elo,
  round(100 * avg((result = '1-0')::INT), 1) AS white_win_pct,
  round(100 * avg((termination = 'Time forfeit')::INT), 1) AS pct_time_forfeit,
  round(100 * avg((event_kind <> 'casual')::INT), 1) AS pct_tournament,
  round(avg(n_plies), 1) AS avg_plies
FROM clean GROUP BY 1 ORDER BY 1
""")

q("4. SAME COMPARISON INSIDE EACH SPEED (average rating)", """
SELECT speed, use_for_mistakes, count(*) AS games,
  round(avg((white_elo + black_elo) / 2.0), 0) AS avg_rating
FROM clean GROUP BY 1, 2 ORDER BY 1, 2
""")

q("5. RATING BANDS: player-sides (all clean vs analysed)", f"""
WITH s AS (
  SELECT white_band AS b, use_for_mistakes AS u FROM clean
  UNION ALL
  SELECT black_band, use_for_mistakes FROM clean)
SELECT b AS band, count(*) AS all_player_sides,
       count(*) FILTER (WHERE u) AS analysed_player_sides
FROM s GROUP BY b ORDER BY {BAND_ORDER}
""")

q("6. RATING GAP BETWEEN PLAYERS (is Q4 possible?)", """
SELECT CASE WHEN elo_gap < 100 THEN '0-99'
            WHEN elo_gap < 200 THEN '100-199'
            WHEN elo_gap < 400 THEN '200-399'
            ELSE '400+' END AS rating_gap,
       count(*) AS games
FROM clean GROUP BY 1 ORDER BY min(elo_gap)
""")

q("7. GAMES PER PLAYER (is Q3 possible? bots?)", """
WITH p AS (SELECT white_id AS pid FROM clean UNION ALL SELECT black_id FROM clean),
c AS (SELECT pid, count(*) AS n FROM p GROUP BY pid)
SELECT count(*) AS players,
  count(*) FILTER (WHERE n >= 2) AS with_2plus_games,
  count(*) FILTER (WHERE n >= 5) AS with_5plus_games,
  count(*) FILTER (WHERE n >= 20) AS with_20plus_games,
  median(n) AS median_games,
  quantile_cont(n, 0.99) AS p99_games,
  max(n) AS max_games
FROM c
""")

q("8. MOVES TABLE SANITY", """
SELECT count(*) AS moves,
  round(100 * avg((clk_sec IS NULL)::INT), 2) AS pct_clk_missing,
  round(100 * avg((eval_cp IS NULL AND mate IS NULL)::INT), 2) AS pct_eval_missing
FROM moves
""")

q("9. MOVES WITHOUT A MATCHING GAME (should be 0)", """
SELECT count(*) AS orphan_games
FROM (SELECT DISTINCT game_id FROM moves) m ANTI JOIN games g USING (game_id)
""")

q("10. DO MOVE COUNTS MATCH n_plies? (mismatches should be ~0)", """
WITH mx AS (SELECT game_id, max(ply) AS mp FROM moves GROUP BY game_id)
SELECT count(*) AS games_checked,
       count(*) FILTER (WHERE g.n_plies <> mx.mp) AS mismatches
FROM games g JOIN mx USING (game_id)
""")

con.execute(f"COPY (SELECT * FROM clean) TO '{OUT}' (FORMAT PARQUET, COMPRESSION ZSTD)")
n = con.execute(f"SELECT count(*) FROM read_parquet('{OUT}')").fetchone()[0]
print(f"\nSaved clean_games.parquet with {n:,} games -> {OUT}")