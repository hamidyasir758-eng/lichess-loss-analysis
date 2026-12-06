import sys
from pathlib import Path

import duckdb

sys.stdout.reconfigure(encoding="utf-8")
BASE = next(p for p in Path(__file__).resolve().parents if (p / "data").is_dir())
F = (BASE / "data" / "processed" / "moves_features" / "*.parquet").as_posix()

con = duckdb.connect()
cols = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{F}')").fetchall()]
print("Columns:", cols)
print("win_before present:", "win_before" in cols)
print("clk_frac present:  ", "clk_frac" in cols)
print(con.execute(f"""
SELECT round(min(win_before), 1), round(max(win_before), 1),
       round(min(clk_frac), 3), round(max(clk_frac), 3)
FROM read_parquet('{F}')
""").fetchall())