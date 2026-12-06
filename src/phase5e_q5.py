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
OUT = (PROC / "q5_board.parquet").as_posix()
TMP = BASE / "data" / "interim" / "duck_tmp"
TMP.mkdir(parents=True, exist_ok=True)

MIN_LABELLED = 50_000   # squares with fewer labelled moves (per colour) are not ranked

con = duckdb.connect()
con.execute("SET memory_limit='1500MB'")
con.execute(f"SET temp_directory='{TMP.as_posix()}'")
con.execute("SET preserve_insertion_order=false")


def run(sql):
    cur = con.execute(sql)
    cols = [c[0] for c in cur.description]
    return pl.DataFrame(cur.fetchall(), schema=cols, orient="row")


# Small summary table: square x piece x move range x colour.
# Captures use ALL moves. Mistake rates use only "balanced" positions (win% 20-80 before
# the move), because in already-decided positions a mistake can hardly show up.
con.execute(f"""
CREATE TABLE agg AS
SELECT dest, piece, mover_is_white,
  CASE WHEN move_no <= 10 THEN '1-10' WHEN move_no <= 20 THEN '11-20'
       WHEN move_no <= 30 THEN '21-30' WHEN move_no <= 40 THEN '31-40'
       ELSE '41+' END AS mr,
  count(*) AS moves_all,
  count(*) FILTER (WHERE is_capture) AS captures,
  count(*) FILTER (WHERE label IS NOT NULL AND win_before BETWEEN 20 AND 80) AS lab,
  count(*) FILTER (WHERE label IN ('mistake', 'blunder')
                   AND win_before BETWEEN 20 AND 80) AS bad
FROM read_parquet('{MOVES}')
WHERE dest IS NOT NULL
GROUP BY ALL
""")

# expected mistake rate of a move, given only WHICH PIECE moved, WHEN in the game, and by
# which colour (nothing about the square). Squares are then judged against this.
con.execute("""
CREATE TABLE cell AS
SELECT piece, mr, mover_is_white, sum(bad)::DOUBLE / sum(lab) AS rate
FROM agg GROUP BY ALL HAVING sum(lab) > 0
""")

board = run("""
SELECT a.dest AS square, a.mover_is_white,
  ascii(substr(a.dest, 1, 1)) - 96 AS file_no,
  substr(a.dest, 2, 1)::INT AS rank_no,
  sum(a.moves_all) AS moves, sum(a.captures) AS captures,
  sum(a.lab) AS labelled, sum(a.bad) AS bad,
  sum(a.lab * coalesce(c.rate, 0)) AS expected_bad
FROM agg a LEFT JOIN cell c USING (piece, mr, mover_is_white)
GROUP BY a.dest, a.mover_is_white
""").with_columns(
    pl.when(pl.col("mover_is_white")).then(pl.col("rank_no"))
      .otherwise(9 - pl.col("rank_no")).alias("rel_rank")
).with_columns(
    (100 * pl.col("captures") / pl.col("captures").sum().over("mover_is_white"))
      .alias("capture_share_pct"),
    (100 * pl.col("bad") / pl.col("labelled")).alias("mistake_rate_pct"),
    (100 * pl.col("expected_bad") / pl.col("labelled")).alias("expected_rate_pct"),
).with_columns(
    (pl.col("mistake_rate_pct") - pl.col("expected_rate_pct")).alias("excess_pp")
)
board.write_parquet(OUT)

print("\n===== Q5-0. CHECKS =====")
print("moves landing on a square:", f"{int(board['moves'].sum()):,}",
      "| squares per colour:", board.filter(pl.col("mover_is_white")).height,
      "and", board.filter(~pl.col("mover_is_white")).height)
print("captures on d5 (all colours):", f"{int(board.filter(pl.col('square') == 'd5')['captures'].sum()):,}",
      "  (Phase 4c printed 730,198)")
print("captures on e5 (all colours):", f"{int(board.filter(pl.col('square') == 'e5')['captures'].sum()):,}",
      "  (Phase 4c printed 655,590)")

for who, flag in (("WHITE", True), ("BLACK", False)):
    b = board.filter(pl.col("mover_is_white") == flag)
    ranked = b.filter(pl.col("labelled") >= MIN_LABELLED)
    cols = ["square", "captures", "capture_share_pct", "labelled", "bad",
            "mistake_rate_pct", "expected_rate_pct", "excess_pp"]
    rnd = {c: pl.col(c).round(2) for c in
           ("capture_share_pct", "mistake_rate_pct", "expected_rate_pct", "excess_pp")}
    print(f"\n===== Q5-1. {who} MOVES: TOP 8 SQUARES BY CAPTURES =====")
    print(b.sort("captures", descending=True).head(8).with_columns(**rnd).select(cols))
    print(f"\n===== Q5-2. {who} MOVES: HIGHEST MISTAKE RATE (balanced positions) =====")
    print(ranked.sort("mistake_rate_pct", descending=True).head(8).with_columns(**rnd).select(cols))
    print(f"\n===== Q5-3. {who} MOVES: HIGHEST EXCESS vs piece and move-range mix =====")
    print(ranked.sort("excess_pp", descending=True).head(8).with_columns(**rnd).select(cols))
    print(f"\n===== Q5-3b. {who} MOVES: LOWEST EXCESS =====")
    print(ranked.sort("excess_pp").head(5).with_columns(**rnd).select(cols))

print("\n===== Q5-4. HOW MUCH OF THE SQUARE DIFFERENCE IS JUST PIECE/PHASE MIX? =====")
sp = (board.filter(pl.col("labelled") >= MIN_LABELLED)
      .group_by("mover_is_white")
      .agg(pl.len().alias("squares"),
           pl.col("mistake_rate_pct").std().round(2).alias("sd_raw_rate"),
           pl.col("excess_pp").std().round(2).alias("sd_excess_after_mix"))
      .sort("mover_is_white"))
print(sp)

print("\n===== Q5-5. BY RANK FROM THE MOVER'S OWN SIDE (1 = own back rank, 8 = opponent's) =====")
rk = (board.group_by("mover_is_white", "rel_rank")
      .agg(pl.col("captures").sum(), pl.col("labelled").sum(), pl.col("bad").sum(),
           pl.col("expected_bad").sum())
      .with_columns(
          (100 * pl.col("bad") / pl.col("labelled")).round(2).alias("mistake_rate_pct"),
          (100 * (pl.col("bad") - pl.col("expected_bad")) / pl.col("labelled")).round(2)
            .alias("excess_pp"))
      .select("mover_is_white", "rel_rank", "captures", "labelled",
              "mistake_rate_pct", "excess_pp")
      .sort("mover_is_white", "rel_rank"))
print(rk)

print("\n===== Q5-6. BY FILE (a=1 ... h=8) =====")
fl = (board.group_by("mover_is_white", "file_no")
      .agg(pl.col("captures").sum(), pl.col("labelled").sum(), pl.col("bad").sum(),
           pl.col("expected_bad").sum())
      .with_columns(
          (100 * pl.col("bad") / pl.col("labelled")).round(2).alias("mistake_rate_pct"),
          (100 * (pl.col("bad") - pl.col("expected_bad")) / pl.col("labelled")).round(2)
            .alias("excess_pp"))
      .select("mover_is_white", "file_no", "captures", "labelled",
              "mistake_rate_pct", "excess_pp")
      .sort("mover_is_white", "file_no"))
print(fl)