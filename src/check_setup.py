import io
import zstandard as zstd
import chess, polars, pandas, duckdb, pyarrow, plotly, streamlit, scipy, statsmodels

print("Libraries OK")
print("python-chess:", chess.__version__)
print("polars:", polars.__version__)
print("duckdb:", duckdb.__version__)

path = r"data\raw\lichess_2026-11_first2GB.pgn.zst"

with open(path, "rb") as f:
    reader = zstd.ZstdDecompressor().stream_reader(f)
    text = io.TextIOWrapper(reader, encoding="utf-8")
    for i, line in enumerate(text):
        print(line.rstrip())
        if i >= 25:
            break