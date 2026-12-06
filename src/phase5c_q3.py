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
OUT_LEVELS = (PROC / "q3_levels.parquet").as_posix()
OUT_DIFFS = (PROC / "q3_diffs.parquet").as_posix()
TMP = BASE / "data" / "interim" / "duck_tmp"
TMP.mkdir(parents=True, exist_ok=True)

con = duckdb.connect()
con.execute("SET memory_limit='1500MB'")
con.execute(f"SET temp_directory='{TMP.as_posix()}'")
con.execute("SET preserve_insertion_order=false")

# every game whose player had a previous game within 30 min, same speed
con.execute(f"""
CREATE VIEW e AS
SELECT pid, speed, event_kind, player_games, gap_sec,
  CASE WHEN prev_score = 1.0 THEN 'win'
       WHEN prev_score = 0.0 THEN 'loss'
       ELSE 'draw' END AS prev,
  (score = 1.0)::INT AS w,
  (score - expected) AS ex
FROM read_parquet('{PG}')
WHERE prev_ts IS NOT NULL AND gap_sec BETWEEN 10 AND 1800 AND speed = prev_speed
""")


def run(sql):
    cur = con.execute(sql)
    cols = [c[0] for c in cur.description]
    return pl.DataFrame(cur.fetchall(), schema=cols, orient="row")


def level_sql(measure, where):
    """Mean of `measure` after a win / draw / loss, per speed, player-clustered 95% CI."""
    return f"""
WITH pp AS (
  SELECT speed, prev, pid, count(*) AS cnt, sum({measure}) AS tot
  FROM e WHERE {where} GROUP BY speed, prev, pid),
g AS (
  SELECT speed, prev, sum(cnt) AS big_n, sum(tot) AS big_s, count(*) AS n_players
  FROM pp GROUP BY speed, prev),
v AS (
  SELECT pp.speed, pp.prev,
         sum(power(pp.tot - (g.big_s::DOUBLE / g.big_n) * pp.cnt, 2)) AS ss
  FROM pp JOIN g ON pp.speed = g.speed AND pp.prev = g.prev
  GROUP BY pp.speed, pp.prev)
SELECT g.speed, g.prev AS previous_game, g.big_n AS games, g.n_players AS players,
  round(100.0 * g.big_s / g.big_n, 2) AS mean_pct,
  round(196.0 * sqrt(g.n_players::DOUBLE / greatest(g.n_players - 1, 1) * v.ss) / g.big_n, 2)
    AS ci_plus_minus
FROM g JOIN v ON g.speed = v.speed AND g.prev = v.prev
ORDER BY g.speed, g.prev
"""


def diff_sql(measure, where):
    """(mean after loss) minus (mean after win), per speed, player-clustered 95% CI."""
    return f"""
WITH pp AS (
  SELECT speed, pid,
    count(*) FILTER (WHERE prev = 'win') AS nw,
    coalesce(sum({measure}) FILTER (WHERE prev = 'win'), 0) AS sw,
    count(*) FILTER (WHERE prev = 'loss') AS nl,
    coalesce(sum({measure}) FILTER (WHERE prev = 'loss'), 0) AS sl
  FROM e WHERE {where} AND prev IN ('win', 'loss') GROUP BY speed, pid),
t AS (
  SELECT speed, sum(nw) AS nw_t, sum(sw) AS sw_t, sum(nl) AS nl_t, sum(sl) AS sl_t,
         count(*) AS np
  FROM pp GROUP BY speed),
v AS (
  SELECT pp.speed,
    sum(power((pp.sl - (t.sl_t::DOUBLE / t.nl_t) * pp.nl) / t.nl_t
            - (pp.sw - (t.sw_t::DOUBLE / t.nw_t) * pp.nw) / t.nw_t, 2)) AS ss
  FROM pp JOIN t ON pp.speed = t.speed GROUP BY pp.speed)
SELECT t.speed, t.np AS players, t.nw_t AS games_after_win, t.nl_t AS games_after_loss,
  round(100.0 * t.sw_t / t.nw_t, 2) AS mean_after_win,
  round(100.0 * t.sl_t / t.nl_t, 2) AS mean_after_loss,
  round(100.0 * (t.sl_t::DOUBLE / t.nl_t - t.sw_t::DOUBLE / t.nw_t), 2) AS loss_minus_win_pp,
  round(196.0 * sqrt(t.np::DOUBLE / greatest(t.np - 1, 1) * v.ss), 2) AS ci_plus_minus
FROM t JOIN v ON t.speed = v.speed ORDER BY t.speed
"""


BASE_W = "event_kind = 'casual' AND player_games <= 100"

levels = []
for measure, label in (("w", "WIN RATE (%)"),
                       ("ex", "EXCESS SCORE vs Elo-expected (percentage points)")):
    df = run(level_sql(measure, BASE_W)).with_columns(pl.lit(measure).alias("measure"))
    levels.append(df)
    print(f"\n===== Q3-1. {label} BY PREVIOUS RESULT "
          f"(non-tournament games, players with <=100 games) =====")
    print(df.drop("measure"))
pl.concat(levels).write_parquet(OUT_LEVELS)

variants = {
    "base (non-tournament, <=100 games, gap<=30min)": BASE_W,
    "cap 50 games": "event_kind = 'casual' AND player_games <= 50",
    "cap 200 games": "event_kind = 'casual' AND player_games <= 200",
    "no cap": "event_kind = 'casual'",
    "gap <= 5 min": BASE_W + " AND gap_sec <= 300",
    "tournament games, <=100 games": "event_kind <> 'casual' AND player_games <= 100",
}
diffs = []
for measure in ("w", "ex"):
    for name, where in variants.items():
        d = run(diff_sql(measure, where)).with_columns(
            pl.lit(measure).alias("measure"), pl.lit(name).alias("variant"))
        diffs.append(d)
alld = pl.concat(diffs)
alld.write_parquet(OUT_DIFFS)

first = list(variants)[0]
print("\n===== Q3-2. AFTER LOSS MINUS AFTER WIN, WIN RATE (percentage points) =====")
print(alld.filter((pl.col("measure") == "w") & (pl.col("variant") == first))
      .drop("measure", "variant"))
print("\n===== Q3-3. SAME, BUT EXCESS SCORE vs Elo-expected =====")
print(alld.filter((pl.col("measure") == "ex") & (pl.col("variant") == first))
      .drop("measure", "variant"))
print("\n===== Q3-4. SENSITIVITY: does the answer depend on my choices? (excess score) =====")
print(alld.filter(pl.col("measure") == "ex")
      .select("variant", "speed", "games_after_loss", "loss_minus_win_pp", "ci_plus_minus")
      .sort("speed", "variant"))