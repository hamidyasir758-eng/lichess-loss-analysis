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
PG = (PROC / "player_games.parquet").as_posix()
OUT = (PROC / "q3_within_player.parquet").as_posix()
TMP = BASE / "data" / "interim" / "duck_tmp"
TMP.mkdir(parents=True, exist_ok=True)

con = duckdb.connect()
con.execute("SET memory_limit='1500MB'")
con.execute(f"SET temp_directory='{TMP.as_posix()}'")
con.execute("SET preserve_insertion_order=false")

MIN_GAMES = 10   # a player needs at least this many games in the speed


def run(sql):
    cur = con.execute(sql)
    cols = [c[0] for c in cur.description]
    return pl.DataFrame(cur.fetchall(), schema=cols, orient="row")


def one(speed, cap):
    """Within-player estimate for one speed and one games cap.

    For every game that follows a game of the same player (same speed, non-tournament,
    within 30 min) we compute  y = excess score of this game minus the mean excess
    score of that player's OTHER games, leaving out this game AND the previous game.
    Leaving out both is what removes the finite-sample bias of within-player streak
    comparisons (the Miller-Sanjurjo problem).
    """
    sql = f"""
WITH sub AS (
  SELECT pid, game_id, score - expected AS ex, gap_sec, prev_game_id, prev_ts, prev_score
  FROM read_parquet('{PG}')
  WHERE event_kind = 'casual' AND speed = '{speed}' AND player_games <= {cap}),
tot AS (SELECT pid, count(*) AS n, sum(ex) AS s FROM sub GROUP BY pid),
r AS (
  SELECT a.pid,
    CASE WHEN a.prev_score = 1.0 THEN 'win'
         WHEN a.prev_score = 0.0 THEN 'loss' ELSE 'draw' END AS prev,
    a.ex - (t.s - a.ex - b.ex) / (t.n - 2) AS y
  FROM sub a
  JOIN sub b ON a.prev_game_id = b.game_id AND a.pid = b.pid
  JOIN tot t ON a.pid = t.pid
  WHERE a.prev_ts IS NOT NULL AND a.gap_sec BETWEEN 10 AND 1800 AND t.n >= {MIN_GAMES}),
pp AS (
  SELECT pid,
    count(*) FILTER (WHERE prev = 'win') AS nw,
    coalesce(sum(y) FILTER (WHERE prev = 'win'), 0) AS sw,
    count(*) FILTER (WHERE prev = 'loss') AS nl,
    coalesce(sum(y) FILTER (WHERE prev = 'loss'), 0) AS sl,
    count(*) AS na, sum(y) AS sa
  FROM r GROUP BY pid),
t AS (
  SELECT sum(nw) AS nw_t, sum(sw) AS sw_t, sum(nl) AS nl_t, sum(sl) AS sl_t,
         sum(na) AS na_t, sum(sa) AS sa_t, count(*) AS np
  FROM pp),
v AS (
  SELECT sum(power((pp.sl - (t.sl_t::DOUBLE / t.nl_t) * pp.nl) / t.nl_t
                 - (pp.sw - (t.sw_t::DOUBLE / t.nw_t) * pp.nw) / t.nw_t, 2)) AS ss
  FROM pp, t)
SELECT '{speed}' AS speed, {cap} AS cap, t.np AS players,
  t.nw_t AS games_after_win, t.nl_t AS games_after_loss,
  round(100.0 * t.sa_t / t.na_t, 3) AS overall_mean_y_check,
  round(100.0 * t.sw_t / t.nw_t, 2) AS after_win_pp,
  round(100.0 * t.sl_t / t.nl_t, 2) AS after_loss_pp,
  round(100.0 * (t.sl_t::DOUBLE / t.nl_t - t.sw_t::DOUBLE / t.nw_t), 2) AS loss_minus_win_pp,
  round(196.0 * sqrt(t.np::DOUBLE / greatest(t.np - 1, 1) * v.ss), 2) AS ci_plus_minus
FROM t, v
"""
    return run(sql)


frames = []
for speed in ("blitz", "bullet", "rapid", "classical"):
    for cap in (50, 100, 200):
        try:
            frames.append(one(speed, cap))
        except Exception as e:
            print(f"skipped {speed} cap {cap}: {type(e).__name__}: {e}")

res = pl.concat(frames, how="vertical_relaxed")
res.write_parquet(OUT)

print("\n===== Q3-5. WITHIN-PLAYER: each game vs the player's OWN baseline =====")
print("(percentage points of score above/below the player's usual level;")
print(" loss_minus_win_pp < 0 means: worse right after a loss than right after a win)")
print(res.filter(pl.col("cap") == 100)
      .select("speed", "players", "games_after_win", "games_after_loss",
              "overall_mean_y_check", "after_win_pp", "after_loss_pp",
              "loss_minus_win_pp", "ci_plus_minus"))

print("\n===== Q3-6. SENSITIVITY TO THE GAMES CAP =====")
print(res.select("speed", "cap", "players", "games_after_loss",
                 "loss_minus_win_pp", "ci_plus_minus").sort("speed", "cap"))