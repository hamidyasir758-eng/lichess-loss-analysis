import sys
from pathlib import Path

import duckdb
import polars as pl
from scipy.stats import norm

sys.stdout.reconfigure(encoding="utf-8")
pl.Config.set_tbl_cols(30)
pl.Config.set_tbl_width_chars(220)
pl.Config.set_tbl_rows(60)

BASE = next(p for p in Path(__file__).resolve().parents if (p / "data").is_dir())
PROC = BASE / "data" / "processed"
UP = (PROC / "upset_games.parquet").as_posix()
CLEAN = (PROC / "clean_games.parquet").as_posix()
OUT_FAM = (PROC / "q4_family.parquet").as_posix()
OUT_VAR = (PROC / "q4_variation.parquet").as_posix()
TMP = BASE / "data" / "interim" / "duck_tmp"
TMP.mkdir(parents=True, exist_ok=True)

con = duckdb.connect()
con.execute("SET memory_limit='1500MB'")
con.execute(f"SET temp_directory='{TMP.as_posix()}'")
con.execute("SET preserve_insertion_order=false")


def run(sql):
    cur = con.execute(sql)
    cols = [c[0] for c in cur.description]
    return pl.DataFrame(cur.fetchall(), schema=cols, orient="row")


# one row per game, with the id of the LOWER-rated player (we cluster on that player)
con.execute(f"""
CREATE VIEW g AS
SELECT u.game_id, u.speed, u.family, u.variation, u.lower_is_white, u.gap_bucket,
       u.lower_score AS sc, (u.lower_score = 1.0)::INT AS wn,
       CASE WHEN u.lower_is_white THEN c.white_id ELSE c.black_id END AS pid
FROM read_parquet('{UP}') u
JOIN read_parquet('{CLEAN}') c USING (game_id)
""")

# my own baseline: the average result of the lower-rated player in games with the SAME
# speed, colour and rating-gap bucket. An opening is judged against this, not against Elo.
con.execute("""
CREATE VIEW d AS
SELECT *, sc - avg(sc) OVER w AS d_sc, wn - avg(wn) OVER w AS d_wn
FROM g WINDOW w AS (PARTITION BY speed, lower_is_white, gap_bucket)
""")


def stats(group_cols, min_games):
    cols = ", ".join(group_cols)
    sql = f"""
WITH pp AS (
  SELECT {cols}, pid, count(*) AS n,
         sum(d_sc) AS s_sc, sum(d_wn) AS s_wn, sum(sc) AS r_sc, sum(wn) AS r_wn
  FROM d GROUP BY {cols}, pid),
t AS (
  SELECT {cols}, sum(n) AS games, count(*) AS players,
         sum(s_sc) AS big_s_sc, sum(s_wn) AS big_s_wn,
         sum(r_sc) AS big_r_sc, sum(r_wn) AS big_r_wn
  FROM pp GROUP BY {cols} HAVING sum(n) >= {min_games}),
v AS (
  SELECT {cols},
    sum(power(pp.s_sc - (t.big_s_sc / t.games) * pp.n, 2)) AS ss_sc,
    sum(power(pp.s_wn - (t.big_s_wn / t.games) * pp.n, 2)) AS ss_wn
  FROM pp JOIN t USING ({cols}) GROUP BY {cols})
SELECT {cols}, t.games, t.players,
  100.0 * t.big_r_wn / t.games AS upset_pct,
  100.0 * t.big_s_wn / t.games AS excess_win_pp,
  100.0 * sqrt(t.players::DOUBLE / greatest(t.players - 1, 1) * v.ss_wn) / t.games AS se_win,
  100.0 * t.big_s_sc / t.games AS excess_score_pp,
  100.0 * sqrt(t.players::DOUBLE / greatest(t.players - 1, 1) * v.ss_sc) / t.games AS se_score
FROM t JOIN v USING ({cols})
"""
    df = run(sql)
    m = max(df.height, 1)
    zcrit = float(norm.ppf(1 - 0.05 / (2 * m)))      # Bonferroni over all groups shown
    df = df.with_columns(
        (1.96 * pl.col("se_win")).alias("ci_win"),
        (1.96 * pl.col("se_score")).alias("ci_score"),
        (pl.col("excess_score_pp").abs() > zcrit * pl.col("se_score")).alias("significant"),
    ).with_columns(
        pl.col("upset_pct", "excess_win_pp", "ci_win", "excess_score_pp", "ci_score")
          .round(2)
    ).drop("se_win", "se_score")
    return df, m, zcrit


def show(df, title, cols, n=10):
    print(f"\n===== {title} =====")
    print(df.select(cols).head(n))


print("\n===== Q4-1. BASELINE: lower-rated player's results by gap and colour =====")
print(run("""
SELECT gap_bucket, lower_is_white, count(*) AS games,
  round(100.0 * avg(wn), 2) AS upset_pct, round(100.0 * avg(sc), 2) AS score_pct
FROM d GROUP BY 1, 2 ORDER BY 1, 2
"""))
print("\nCHECK: overall mean of the opening-excess columns (should be 0.00):")
print(run("SELECT round(100 * avg(d_sc), 4) AS mean_excess_score, "
          "round(100 * avg(d_wn), 4) AS mean_excess_win FROM d"))

fam, m1, z1 = stats(["family", "lower_is_white"], 2000)
fam.write_parquet(OUT_FAM)
var, m2, z2 = stats(["family", "variation", "lower_is_white"], 2000)
var.write_parquet(OUT_VAR)

cols = ["family", "lower_is_white", "games", "players", "upset_pct",
        "excess_win_pp", "ci_win", "excess_score_pp", "ci_score", "significant"]
vcols = ["family", "variation"] + cols[1:]

print(f"\n{m1} family+colour groups have 2000+ games (Bonferroni z = {z1:.2f}); "
      f"significant after correction: {int(fam['significant'].sum())}")
show(fam.sort("excess_score_pp", descending=True),
     "Q4-2. FAMILIES: HIGHEST excess score for the lower-rated player", cols)
show(fam.sort("excess_score_pp"),
     "Q4-3. FAMILIES: LOWEST excess score for the lower-rated player", cols)

print(f"\n{m2} family+variation+colour groups have 2000+ games (Bonferroni z = {z2:.2f}); "
      f"significant after correction: {int(var['significant'].sum())}")
show(var.sort("excess_score_pp", descending=True),
     "Q4-4. VARIATIONS: HIGHEST excess score", vcols)
show(var.sort("excess_score_pp"),
     "Q4-5. VARIATIONS: LOWEST excess score", vcols)

print("\n===== Q4-6. SPREAD OF EFFECTS (family+colour groups) =====")
print(fam.select(
    pl.col("excess_score_pp").min().alias("min"),
    pl.col("excess_score_pp").quantile(0.25).alias("p25"),
    pl.col("excess_score_pp").median().alias("median"),
    pl.col("excess_score_pp").quantile(0.75).alias("p75"),
    pl.col("excess_score_pp").max().alias("max"),
    pl.col("ci_score").median().alias("typical_ci_plus_minus")))