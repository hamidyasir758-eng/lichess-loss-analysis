import io
import re
import zstandard as zstd
import polars as pl

PATH = r"data\raw\lichess_2026-11_first2GB.pgn.zst"
MAX_GAMES = 200_000          # sample size for this first look
HEADER_RE = re.compile(r'\[(\w+) "(.*)"\]')

rows = []                    # one small dict per game
first_eval_game = None       # keep one game that has evals, to see the format
current = None


def finish(game):
    """Turn a finished game into a small summary row."""
    moves = game.get("moves", "")
    event = game.get("Event", "")
    parts = event.split()
    row = {
        "speed": parts[1] if len(parts) > 1 else None,   # Bullet, Blitz, Rapid...
        "is_tournament": "tournament" in event.lower(),
        "WhiteElo": game.get("WhiteElo"),
        "BlackElo": game.get("BlackElo"),
        "TimeControl": game.get("TimeControl"),
        "Termination": game.get("Termination"),
        "Result": game.get("Result"),
        "ECO": game.get("ECO"),
        "UTCDate": game.get("UTCDate"),
        "UTCTime": game.get("UTCTime"),
        "has_clk": "[%clk" in moves,
        "has_eval": "[%eval" in moves,
    }
    return row


with open(PATH, "rb") as f:
    reader = zstd.ZstdDecompressor().stream_reader(f)
    text = io.TextIOWrapper(reader, encoding="utf-8", errors="replace")
    try:
        for line in text:
            line = line.rstrip("\n")
            if line.startswith("[Event "):
                # a new game starts: close the previous one
                if current is not None:
                    row = finish(current)
                    rows.append(row)
                    if first_eval_game is None and row["has_eval"]:
                        first_eval_game = current
                    if len(rows) % 50_000 == 0:
                        print(f"  read {len(rows):,} games...")
                    if len(rows) >= MAX_GAMES:
                        current = None
                        break
                current = {}
            if current is None:
                continue
            if line.startswith("["):
                m = HEADER_RE.match(line)
                if m:
                    current[m.group(1)] = m.group(2)
            elif line.strip():
                current["moves"] = line
    except Exception as e:
        print("Stopped early (normal near the cut-off end of the file):", e)

df = pl.DataFrame(rows)
df = df.with_columns(
    pl.col("WhiteElo").cast(pl.Int32, strict=False),
    pl.col("BlackElo").cast(pl.Int32, strict=False),
)
df.write_parquet(r"data\interim\sample_summary.parquet")

n = df.height
print("\n===== BASIC COUNTS =====")
print("Games read:", f"{n:,}")
print("First game time:", df["UTCDate"][0], df["UTCTime"][0])
print("Last game time: ", df["UTCDate"][-1], df["UTCTime"][-1])

print("\n===== CLOCK AND EVAL COVERAGE =====")
print("Games with clocks:", f"{df['has_clk'].sum():,}", f"({100*df['has_clk'].mean():.1f}%)")
print("Games with evals: ", f"{df['has_eval'].sum():,}", f"({100*df['has_eval'].mean():.1f}%)")
print("Games with both:  ", f"{(df['has_clk'] & df['has_eval']).sum():,}")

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

print("\n===== RATINGS (White) =====")
print(df.select(pl.col("WhiteElo")).describe())

print("\n===== TOP 8 TIME CONTROLS =====")
print(df.group_by("TimeControl").agg(pl.len().alias("games")).sort("games", descending=True).head(8))

if first_eval_game is not None:
    print("\n===== ONE GAME THAT HAS EVALS (first 700 characters of moves) =====")
    print(first_eval_game["moves"][:700])
else:
    print("\nNo game with evals found in this sample.")