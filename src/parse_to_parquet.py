import hashlib
import io
import re
import secrets
import sys
import time
from pathlib import Path

import polars as pl
import zstandard as zstd

sys.stdout.reconfigure(encoding="utf-8")
pl.Config.set_tbl_cols(30)
pl.Config.set_tbl_width_chars(220)

# ------------------------- settings -------------------------
MAX_GAMES = None         # TEST RUN. Change to None for the full file.
GAMES_PER_FILE = 250_000     # rows per games parquet file
MOVE_ROWS_PER_FILE = 1_500_000

HERE = Path(__file__).resolve()
BASE = next(p for p in HERE.parents if (p / "data").is_dir())   # project folder
RAW_PATH = BASE / "data" / "raw" / "lichess_2026-11_first2GB.pgn.zst"
ROOT = BASE / "data" / ("processed_test" if MAX_GAMES else "processed")
GAMES_DIR = ROOT / "games"
MOVES_DIR = ROOT / "moves"
SALT_FILE = BASE / "data" / "interim" / "salt.txt"
for d in (GAMES_DIR, MOVES_DIR, SALT_FILE.parent):
    d.mkdir(parents=True, exist_ok=True)

# ------------------------- anonymisation -------------------------
if SALT_FILE.exists():
    SALT = SALT_FILE.read_text().strip()
else:
    SALT = secrets.token_hex(16)
    SALT_FILE.write_text(SALT)


def anon(name):
    return hashlib.sha256((SALT + name).encode("utf-8")).hexdigest()[:12]


# ------------------------- patterns -------------------------
MOVE_RE = re.compile(r'(?:\d+\.+\s*)?([^\s{}]+)\s*\{([^}]*)\}')
EVAL_RE = re.compile(r'\[%eval ([^\]]+)\]')
CLK_RE = re.compile(r'\[%clk (\d+):(\d+):(\d+(?:\.\d+)?)\]')
DEST_RE = re.compile(r'([a-h][1-8])(?:=[QRBN])?[+#]?$')
SPEEDS = {"ultrabullet", "bullet", "blitz", "rapid", "classical", "correspondence"}

GAME_SCHEMA = {
    "game_id": pl.String, "utc_ts": pl.String,
    "white_id": pl.String, "black_id": pl.String,
    "white_elo": pl.Int32, "black_elo": pl.Int32,
    "white_diff": pl.Int32, "black_diff": pl.Int32,
    "result": pl.String, "termination": pl.String,
    "time_control": pl.String, "base_sec": pl.Int32, "inc_sec": pl.Int32,
    "speed": pl.String, "event_speed": pl.String, "event_kind": pl.String,
    "eco": pl.String, "opening": pl.String,
    "n_plies": pl.Int32, "has_clk": pl.Boolean, "has_eval": pl.Boolean,
}
MOVE_SCHEMA = {
    "game_id": pl.String, "ply": pl.Int16, "san": pl.String,
    "annotation": pl.String, "piece": pl.String, "is_capture": pl.Boolean,
    "dest": pl.String, "eval_cp": pl.Int32, "mate": pl.Int32,
    "clk_sec": pl.Float32,
}
games_buf = {k: [] for k in GAME_SCHEMA}
moves_buf = {k: [] for k in MOVE_SCHEMA}


# ------------------------- helpers -------------------------
def to_int(x):
    try:
        return int(x)
    except (TypeError, ValueError):
        return None


def parse_tc(tc):
    try:
        base, inc = tc.split("+")
        return int(base), int(inc)
    except Exception:
        return None, None


def speed_from(base, inc):
    if base is None:
        return "correspondence"
    total = base + 40 * inc
    if total < 30:
        return "ultrabullet"
    if total < 180:
        return "bullet"
    if total < 480:
        return "blitz"
    if total < 1500:
        return "rapid"
    return "classical"


def process_game(g):
    """Add one finished game to the buffers. Returns its timestamp text."""
    moves = g.get("moves", "")
    event = g.get("Event", "")
    low = event.lower()
    parts = low.split()
    ev_speed = parts[1] if len(parts) > 1 and parts[1] in SPEEDS else None
    kind = "swiss" if "swiss" in low else ("tournament" if "tournament" in low else "casual")
    tc = g.get("TimeControl", "-")
    base, inc = parse_tc(tc)
    gid = g.get("Site", "").rsplit("/", 1)[-1]
    ts = g.get("UTCDate", "") + " " + g.get("UTCTime", "")
    has_eval = "[%eval" in moves

    b = games_buf
    b["game_id"].append(gid)
    b["utc_ts"].append(ts)
    b["white_id"].append(anon(g.get("White", "?")))
    b["black_id"].append(anon(g.get("Black", "?")))
    b["white_elo"].append(to_int(g.get("WhiteElo")))
    b["black_elo"].append(to_int(g.get("BlackElo")))
    b["white_diff"].append(to_int(g.get("WhiteRatingDiff")))
    b["black_diff"].append(to_int(g.get("BlackRatingDiff")))
    b["result"].append(g.get("Result"))
    b["termination"].append(g.get("Termination"))
    b["time_control"].append(tc)
    b["base_sec"].append(base)
    b["inc_sec"].append(inc)
    b["speed"].append(speed_from(base, inc))
    b["event_speed"].append(ev_speed)
    b["event_kind"].append(kind)
    b["eco"].append(g.get("ECO"))
    b["opening"].append(g.get("Opening"))
    b["n_plies"].append(moves.count("{"))      # valid when the game has clocks
    b["has_clk"].append("[%clk" in moves)
    b["has_eval"].append(has_eval)

    if has_eval:
        m = moves_buf
        ply = 0
        for mt in MOVE_RE.finditer(moves):
            san_raw = mt.group(1)
            san = san_raw.rstrip("?!")
            if not san:
                continue
            ply += 1
            comment = mt.group(2)
            first = san[0]
            if first in "abcdefgh":
                piece = "P"
            elif first in "KQRBN":
                piece = first
            else:
                piece = "K"                     # castling
            if first == "O":
                dest = None
            else:
                dm = DEST_RE.search(san)
                dest = dm.group(1) if dm else None
            cp = None
            mate = None
            ev = EVAL_RE.search(comment)
            if ev:
                v = ev.group(1)
                try:
                    if v.startswith("#"):
                        mate = int(v[1:])
                    else:
                        cp = round(float(v) * 100)
                except ValueError:
                    pass
            ck = CLK_RE.search(comment)
            clk = (int(ck.group(1)) * 3600 + int(ck.group(2)) * 60
                   + float(ck.group(3))) if ck else None
            m["game_id"].append(gid)
            m["ply"].append(ply)
            m["san"].append(san)
            m["annotation"].append(san_raw[len(san):] or None)
            m["piece"].append(piece)
            m["is_capture"].append("x" in san)
            m["dest"].append(dest)
            m["eval_cp"].append(cp)
            m["mate"].append(mate)
            m["clk_sec"].append(clk)
    return ts


def flush(buf, schema, folder, idx):
    if not buf["game_id"]:
        return idx
    df = pl.DataFrame(buf, schema=schema)
    df.write_parquet(folder / f"part_{idx:04d}.parquet", compression="zstd")
    for v in buf.values():
        v.clear()
    return idx + 1


# ------------------------- main pass -------------------------
print("Project folder:", BASE)
print("Writing to:", ROOT)
print("Mode:", f"TEST ({MAX_GAMES:,} games)" if MAX_GAMES else "FULL FILE")

n_games, g_idx, m_idx = 0, 0, 0
t0 = time.time()
current = None
try:
    with open(RAW_PATH, "rb") as f:
        reader = zstd.ZstdDecompressor().stream_reader(f)
        text = io.TextIOWrapper(reader, encoding="utf-8", errors="replace")
        for line in text:
            if line.startswith("[Event "):
                if current is not None:
                    ts = process_game(current)
                    n_games += 1
                    if len(games_buf["game_id"]) >= GAMES_PER_FILE:
                        g_idx = flush(games_buf, GAME_SCHEMA, GAMES_DIR, g_idx)
                    if len(moves_buf["game_id"]) >= MOVE_ROWS_PER_FILE:
                        m_idx = flush(moves_buf, MOVE_SCHEMA, MOVES_DIR, m_idx)
                    if n_games % 100_000 == 0:
                        el = time.time() - t0
                        print(f"  {n_games:>10,} games | {el/60:6.1f} min | "
                              f"{n_games/el:,.0f} games/s | now at {ts}")
                    if MAX_GAMES and n_games >= MAX_GAMES:
                        current = None
                        break
                current = {}
            if current is None:
                continue
            if line.startswith("["):
                k, _, v = line[1:].rstrip().rstrip("]").partition(' "')
                current[k] = v[:-1] if v.endswith('"') else v
            elif line.strip():
                current["moves"] = line
except (zstd.ZstdError, EOFError) as e:
    print(f"Reached the cut-off end of the file ({type(e).__name__}): {e}")
# NOTE: the last game still in `current` is dropped on purpose, because in a
# partial file it is usually incomplete.

g_idx = flush(games_buf, GAME_SCHEMA, GAMES_DIR, g_idx)
m_idx = flush(moves_buf, MOVE_SCHEMA, MOVES_DIR, m_idx)
elapsed = time.time() - t0
print(f"\nDONE. {n_games:,} games in {elapsed/60:.1f} min "
      f"({n_games/elapsed:,.0f} games/s). Files: {g_idx} games, {m_idx} moves.")

# ------------------------- validation -------------------------
games = pl.scan_parquet(str(GAMES_DIR / "*.parquet"))
moves = pl.scan_parquet(str(MOVES_DIR / "*.parquet"))
print("\n===== VALIDATION =====")
n_g = games.select(pl.len()).collect().item()
n_e = games.select(pl.col("has_eval").sum()).collect().item()
n_m = moves.select(pl.len()).collect().item()
n_mg = moves.select(pl.col("game_id").n_unique()).collect().item()
print(f"Games rows: {n_g:,} | games with evals: {n_e:,} ({100*n_e/n_g:.1f}%)")
print(f"Move rows: {n_m:,} across {n_mg:,} games (should equal games with evals)")
print(games.select(pl.col("utc_ts").min().alias("first_game"),
                   pl.col("utc_ts").max().alias("last_game")).collect())

nn = games.filter(pl.col("event_speed").is_not_null()).select(pl.len()).collect().item()
mm = games.filter(pl.col("event_speed").is_not_null()
                  & (pl.col("event_speed") != pl.col("speed"))).select(pl.len()).collect().item()
print(f"\nSpeed rule check: {mm:,} mismatches out of {nn:,} games with an Event speed")

print("\nGames by speed:")
print(games.group_by("speed").agg(
    pl.len().alias("games"),
    (pl.col("has_eval").mean() * 100).round(1).alias("pct_eval"),
).sort("games", descending=True).collect())

print("\nMissing values per games column:")
print(games.null_count().collect())

print("\nSample games (names are hashed):")
print(games.select("game_id", "white_id", "black_id", "white_elo", "black_elo",
                   "speed", "result", "has_eval").head(5).collect())

print("\nSample moves:")
print(moves.head(8).collect())

cov = moves.select((pl.col("eval_cp").is_not_null()
                    | pl.col("mate").is_not_null()).mean()).collect().item()
print(f"\nShare of analysed-game plies that have an eval: {100*cov:.1f}%")
print("Mate evals:", moves.select(pl.col("mate").is_not_null().sum()).collect().item())
print("\nLichess annotations on moves:")
print(moves.group_by("annotation").agg(pl.len().alias("n")).sort("n", descending=True).collect())