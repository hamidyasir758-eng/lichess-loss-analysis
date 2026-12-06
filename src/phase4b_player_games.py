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
OUT = (PROC / "player_games.parquet").as_posix()
TMP = BASE / "data" / "interim" / "duck_tmp"
TMP.mkdir(parents=True, exist_ok=True)

con = duckdb.connect()
con.execute("SET memory_limit='1500MB'")
con.execute(f"SET temp_directory='{TMP.as_posix()}'")
con.execute("SET preserve_insertion_order=false")

con.execute(f"""
CREATE VIEW sides AS
SELECT game_id, strptime(utc_ts, '%Y.%m.%d %H:%M:%S') AS ts,
       white_id AS pid, TRUE AS is_white,
       white_elo AS elo, black_elo AS opp_elo,
       CASE result WHEN '1-0' THEN 1.0 WHEN '0-1' THEN 0.0 ELSE 0.5 END AS score,
       speed, time_control, termination, event_kind
FROM read_parquet('{CLEAN}')
UNION ALL
SELECT game_id, strptime(utc_ts, '%Y.%m.%d %H:%M:%S'),
       black_id, FALSE, black_elo, white_elo,
       CASE result WHEN '0-1' THEN 1.0 WHEN '1-0' THEN 0.0 ELSE 0.5 END,
       speed, time_control, termination, event_kind
FROM read_parquet('{CLEAN}')
""")

print("Building player_games.parquet (this can take a few minutes)...")
con.execute(f"""
COPY (
SELECT *,
  date_diff('second', prev_ts, ts) AS gap_sec,
  1.0 / (1.0 + power(10.0, (opp_elo - elo) / 400.0)) AS expected
FROM (
  SELECT s.*,
    count(*) OVER (PARTITION BY pid) AS player_games,
    lag(game_id) OVER w AS prev_game_id,
    lag(ts) OVER w AS prev_ts,
    lag(ts, 2) OVER w AS prev2_ts,
    lag(score) OVER w AS prev_score,
    lag(score, 2) OVER w AS prev2_score,
    lag(speed) OVER w AS prev_speed
  FROM sides s
  WINDOW w AS (PARTITION BY pid ORDER BY ts, game_id)
)
) TO '{OUT}' (FORMAT PARQUET, COMPRESSION ZSTD)
""")
print("Saved:", OUT)

con.execute(f"CREATE VIEW p AS SELECT * FROM read_parquet('{OUT}')")
con.execute("""
CREATE VIEW e AS
SELECT * FROM p
WHERE prev_ts IS NOT NULL AND gap_sec BETWEEN 10 AND 1800 AND speed = prev_speed
""")


def q(title, sql):
    print(f"\n===== {title} =====")
    cur = con.execute(sql)
    cols = [c[0] for c in cur.description]
    print(pl.DataFrame(cur.fetchall(), schema=cols, orient="row"))


q("1. SIZE", "SELECT count(*) AS player_sides, count(DISTINCT pid) AS players FROM p")

q("2. GAP FROM THE PLAYER'S PREVIOUS GAME (start to start)", """
SELECT CASE WHEN prev_ts IS NULL THEN '0: no previous game in window'
            WHEN gap_sec < 10 THEN '1: under 10 sec (should be ~0)'
            WHEN gap_sec <= 300 THEN '2: 10 sec - 5 min'
            WHEN gap_sec <= 900 THEN '3: 5-15 min'
            WHEN gap_sec <= 1800 THEN '4: 15-30 min'
            WHEN gap_sec <= 3600 THEN '5: 30-60 min'
            ELSE '6: over 60 min' END AS gap,
       count(*) AS player_sides,
       round(100.0 * count(*) / sum(count(*)) OVER (), 1) AS pct
FROM p GROUP BY 1 ORDER BY 1
""")

q("3. HEAVY PLAYERS (possible bots or marathon accounts)", """
WITH c AS (SELECT pid, max(player_games) AS n FROM p GROUP BY pid)
SELECT th.t AS more_than_games,
       count(*) FILTER (WHERE c.n > th.t) AS players,
       round(100.0 * (sum(c.n) FILTER (WHERE c.n > th.t))::DOUBLE / sum(c.n)::DOUBLE, 1)
         AS pct_of_all_player_sides
FROM c CROSS JOIN (VALUES (50), (100), (150), (200), (300), (500)) AS th(t)
GROUP BY th.t ORDER BY th.t
""")

q("4. GAMES USABLE FOR Q3 (previous game within 30 min, same speed)", """
SELECT speed,
       count(*) AS eligible,
       count(*) FILTER (WHERE event_kind = 'casual') AS casual_only,
       count(*) FILTER (WHERE event_kind = 'casual' AND player_games <= 100)
         AS casual_not_heavy
FROM e GROUP BY speed ORDER BY speed
""")

q("5. PREVIEW ONLY, NOT A RESULT (casual games, players with <= 100 games)", """
SELECT speed,
       CASE WHEN prev_score = 1.0 THEN 'after win'
            WHEN prev_score = 0.0 THEN 'after loss'
            ELSE 'after draw' END AS previous_game,
       count(*) AS games,
       round(100 * avg((score = 1.0)::INT), 2) AS win_pct,
       round(100 * avg(score), 2) AS mean_score_pct,
       round(100 * avg(expected), 2) AS expected_pct,
       round(100 * avg(score - expected), 2) AS excess_pct,
       round(avg(elo - opp_elo), 1) AS avg_rating_edge
FROM e WHERE event_kind = 'casual' AND player_games <= 100
GROUP BY 1, 2 ORDER BY 1, 2
""")