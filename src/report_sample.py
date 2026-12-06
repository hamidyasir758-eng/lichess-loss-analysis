import io
import re
import sys
sys.stdout.reconfigure(encoding="utf-8")   # fixes the printing error

import polars as pl
import zstandard as zstd

df = pl.read_parquet(r"data\interim\sample_summary.parquet")
n = df.height
print("Games in sample:", f"{n:,}")

print("\n===== SPEED (time category) =====")
print(df.group_by("speed").agg(
    pl.len().alias("games"),
    (pl.col("has_eval").mean() * 100).round(1).alias("pct_with_eval"),
).sort("games", descending=True))

print("\n===== TOURNAMENT VS CASUAL =====")
print(df.group_by("is_tournament").agg(pl.len().alias("games")))

print("\n===== TERMINATION =====")
print(df.group_by("Termination").agg(pl.len().alias("games")).sort("games", descending=True))

print("\n===== RESULT =====")
print(df.group_by("Result").agg(pl.len().alias("games")).sort("games", descending=True))

print("\n===== WHITE RATING =====")
print(df.select(pl.col("WhiteElo")).describe())

print("\n===== TOP 8 TIME CONTROLS =====")
print(df.group_by("TimeControl").agg(pl.len().alias("games")).sort("games", descending=True).head(8))

# Find ONE game with evals, to see the exact notation we will parse in Phase 2
print("\n===== ONE GAME WITH EVALS =====")
with open(r"data\raw\lichess_2026-11_first2GB.pgn.zst", "rb") as f:
    reader = zstd.ZstdDecompressor().stream_reader(f)
    text = io.TextIOWrapper(reader, encoding="utf-8", errors="replace")
    headers = []
    for line in text:
        line = line.rstrip("\n")
        if line.startswith("[Event "):
            headers = []
        if line.startswith("["):
            headers.append(line)
        elif "[%eval" in line:
            print("\n".join(headers))
            print()
            print(line[:700])
            break