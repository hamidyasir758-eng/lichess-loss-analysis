import sys
import html
from pathlib import Path

import duckdb
import plotly.graph_objects as go
import polars as pl

sys.stdout.reconfigure(encoding="utf-8")

BASE = next(p for p in Path(__file__).resolve().parents if (p / "data").is_dir())
PROC = BASE / "data" / "processed"
FIG = BASE / "reports" / "figures"
FIG.mkdir(parents=True, exist_ok=True)

SPEEDS = ["bullet", "blitz", "rapid", "classical"]
DEFAULT = "blitz"
SPEED_COLORS = {"bullet": "#D55E00", "blitz": "#0072B2", "rapid": "#009E73", "classical": "#CC79A7"}
BANDS = ["<1000", "1000-1399", "1400-1799", "1800-2199", "2200+"]
BAND_COLORS = {"<1000": "#E69F00", "1000-1399": "#56B4E9", "1400-1799": "#009E73",
               "1800-2199": "#0072B2", "2200+": "#D55E00"}
MR_ORDER = ["01-05", "06-10", "11-15", "16-20", "21-30", "31-40", "41-60", "61+"]
TL_MORE_TO_LESS = ["4: 40%+", "3: 20-40%", "2: 10-20%", "1: 5-10%", "0: <5%"]
TL_LABEL = {t: t.split(": ")[1] for t in TL_MORE_TO_LESS}
NOTE = "Balanced positions only (win chance 20-80%). Analysed Lichess games, 1-3 Nov 2026."

# ---------------- short explanations (plain English) ----------------
EXPLAIN = {
    "q1": ("Q1. When do mistakes happen?",
           ["Each line is a game speed. Height = mistakes + blunders per 100 moves.",
            "Heatmap: rows = stage of the game, columns = time left on the player's clock. "
            "Darker = more mistakes. Use the drop-down to change speed.",
            "A mistake = a move that cuts the player's winning chance by 10+ points (Stockfish). "
            "15+ points = blunder."],
           ["Mistakes are rare in the first moves and peak around moves 21-30.",
            "With almost no time left, mistakes are more common than with plenty of time, "
            "even at the same stage of the game."],
           ["Only balanced positions are counted.",
            "Late in long games only good players remain, so the drop is partly selection.",
            "Heatmap cells with fewer than 2,000 moves are blank."]),
    "q2_bars": ("Q2. How much does short time hurt?",
                ["Each bar = extra mistakes per 100 moves when under 10% of the clock is left, "
                 "compared with 20%+ left (same stage of the game).",
                 "Thin lines are 95% confidence intervals. If a line does not touch 0, "
                 "the effect is unlikely to be luck."],
                ["Almost every group makes more mistakes when short of time, usually 3 to 6 extra per 100 moves.",
                 "Biggest effect: bullet players rated 2200+ (about +8.6).",
                 "Classical has very few low-time moves, so do not trust it."],
                ["This is a link, not proof of cause.",
                 "The 10% and 20% cut-offs are our own choice."]),
    "q2_lines": ("Q2. Mistake rate as the clock runs down",
                 ["Each line is a rating band. Left = plenty of time, right = almost none.",
                  "Height = mistakes per 100 moves. Use the drop-down to change speed."],
                 ["Lower-rated players make more mistakes at every time level.",
                  "Most lines rise toward the right (less time = more mistakes)."],
                 ["Not adjusted for move number, so use the bar chart for a fair comparison.",
                  "Points with fewer than 1,000 moves are removed."]),
}

CSS = """body{margin:0;font-family:Segoe UI,Arial,sans-serif;color:#1f2328}
.wrap{max-width:1300px;margin:0 auto;padding:12px 16px 28px}
.ex{border:1px solid #d0d7de;border-radius:10px;background:#f6f8fa;padding:6px 22px 14px;
margin-top:10px;max-width:1000px}.ex h3{margin:10px 0 4px}.ex h4{margin:12px 0 2px;color:#0b5394}
.ex .c h4{color:#a14a00}.ex li{margin:3px 0;font-size:14.5px;line-height:1.4}"""


def block(title, items, cls=""):
    lis = "".join(f"<li>{html.escape(i)}</li>" for i in items)
    return f'<div class="{cls}"><h4>{title}</h4><ul>{lis}</ul></div>'


def write_page(name, key, figs):
    title, how, found, careful = EXPLAIN[key]
    parts = []
    for i, f in enumerate(figs):
        parts.append(f.to_html(full_html=False, include_plotlyjs=(True if i == 0 else False)))
    ex = ('<div class="ex"><h3>Explanation</h3>' + block("How to read it", how)
          + block("What we found", found) + block("Be careful", careful, "c") + "</div>")
    page = (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{html.escape(title)}</title>"
            f"<style>{CSS}</style></head><body><div class='wrap'>{''.join(parts)}{ex}</div></body></html>")
    path = FIG / f"{name}.html"
    path.write_text(page, encoding="utf-8")
    print("saved", path)


# ---------------- data ----------------
cells = pl.read_parquet(PROC / "q1q2_cells.parquet")
diff = pl.read_parquet(PROC / "q2_adjusted_diff.parquet")

byno_path = PROC / "q1_by_moveno.parquet"
if not byno_path.exists():
    moves = (PROC / "moves_features" / "*.parquet").as_posix()
    con = duckdb.connect()
    con.execute("SET memory_limit='1500MB'")
    con.execute(f"""COPY (SELECT speed, move_no, count(*) AS n,
        count(*) FILTER (WHERE label IN ('mistake','blunder')) AS bad
        FROM read_parquet('{moves}')
        WHERE label IS NOT NULL AND win_before BETWEEN 20 AND 80
        GROUP BY ALL) TO '{byno_path.as_posix()}' (FORMAT PARQUET)""")
byno = pl.read_parquet(byno_path)


# ---------------- Q1 ----------------
def q1_lines():
    fig = go.Figure()
    for sp in SPEEDS:
        d = byno.filter((pl.col("speed") == sp) & (pl.col("n") >= 2000)
                        & (pl.col("move_no") <= 80)).sort("move_no")
        fig.add_trace(go.Scatter(
            x=d["move_no"].to_list(), y=(100 * d["bad"] / d["n"]).to_list(),
            mode="lines", name=sp, line=dict(color=SPEED_COLORS[sp], width=2.5)))
    fig.update_layout(template="plotly_white", width=1000, height=450,
                      title="Q1. Mistake rate by move number",
                      xaxis_title="Move number", yaxis_title="Mistakes + blunders (% of moves)",
                      margin=dict(t=60, b=50))
    return fig


def q1_heat():
    fig = go.Figure()
    for sp in SPEEDS:
        c = (cells.filter(pl.col("speed") == sp).group_by("mr", "tl")
             .agg(n=pl.col("n").sum(), bad=pl.col("bad_moves").sum()))
        look = {(r["mr"], r["tl"]): r for r in c.iter_rows(named=True)}
        z, txt = [], []
        for mr in MR_ORDER:
            zr, tr = [], []
            for tl in TL_MORE_TO_LESS:
                r = look.get((mr, tl))
                ok = r is not None and r["n"] >= 2000
                zr.append(100 * r["bad"] / r["n"] if ok else None)
                tr.append(f"{100 * r['bad'] / r['n']:.0f}" if ok else "")
            z.append(zr)
            txt.append(tr)
        fig.add_trace(go.Heatmap(
            z=z, x=[TL_LABEL[t] for t in TL_MORE_TO_LESS], y=MR_ORDER,
            text=txt, texttemplate="%{text}", colorscale="YlOrRd", zmin=0, zmax=35,
            xgap=2, ygap=2, visible=(sp == DEFAULT), colorbar=dict(title="% of moves")))
    buttons = [dict(label=sp, method="update",
                    args=[{"visible": [j == i for j in range(len(SPEEDS))]}])
               for i, sp in enumerate(SPEEDS)]
    fig.update_layout(template="plotly_white", width=1000, height=500,
                      title="Q1. Mistake rate by stage of game and time left (choose speed)",
                      xaxis_title="Time left on own clock (share of starting time)",
                      yaxis=dict(title="Move range", autorange="reversed", type="category"),
                      updatemenus=[dict(buttons=buttons, active=SPEEDS.index(DEFAULT),
                                        x=1.0, y=1.18, xanchor="right", yanchor="top")],
                      margin=dict(t=90, b=60))
    return fig


# ---------------- Q2 ----------------
def q2_bars():
    fig = go.Figure()
    for sp in SPEEDS:
        look = {r["band"]: r for r in diff.filter(pl.col("speed") == sp).iter_rows(named=True)}
        xs = [b for b in BANDS if b in look]
        if not xs:
            continue
        ys = [look[b]["adjusted_diff_pp"] for b in xs]
        fig.add_trace(go.Bar(
            name=sp, x=xs, y=ys, marker_color=SPEED_COLORS[sp],
            error_y=dict(type="data", array=[look[b]["ci_plus_minus"] for b in xs]),
            text=[f"{v:+.1f}" for v in ys], textposition="outside"))
    fig.add_hline(y=0, line_color="#333", line_width=1)
    fig.update_layout(template="plotly_white", barmode="group", width=1000, height=500,
                      title="Q2. Extra mistakes when time is short (<10% left vs 20%+ left)",
                      xaxis_title="Rating band", legend_title="Speed",
                      yaxis_title="Extra mistakes per 100 moves", margin=dict(t=70, b=60))
    return fig


def q2_lines():
    d = (cells.filter(pl.col("mr").is_in(["11-15", "16-20", "21-30", "31-40"]))
         .group_by("speed", "band", "tl").agg(n=pl.col("n").sum(), bad=pl.col("bad_moves").sum()))
    fig = go.Figure()
    for sp in SPEEDS:
        for b in BANDS:
            rows = {r["tl"]: r for r in d.filter((pl.col("speed") == sp)
                    & (pl.col("band") == b)).iter_rows(named=True)}
            keep = [t for t in TL_MORE_TO_LESS if t in rows and rows[t]["n"] >= 1000]
            fig.add_trace(go.Scatter(
                x=[TL_LABEL[t] for t in keep],
                y=[100 * rows[t]["bad"] / rows[t]["n"] for t in keep],
                mode="lines+markers", name=b, line=dict(color=BAND_COLORS[b], width=2.5),
                visible=(sp == DEFAULT)))
    nb = len(BANDS)
    buttons = [dict(label=sp, method="update",
                    args=[{"visible": [j // nb == i for j in range(len(SPEEDS) * nb)]}])
               for i, sp in enumerate(SPEEDS)]
    fig.update_layout(template="plotly_white", width=1000, height=500,
                      title="Q2. Mistake rate as the clock runs down (choose speed)",
                      xaxis=dict(title="Time left on own clock", categoryorder="array",
                                 categoryarray=[TL_LABEL[t] for t in TL_MORE_TO_LESS]),
                      yaxis_title="Mistakes + blunders (% of moves)", legend_title="Rating band",
                      updatemenus=[dict(buttons=buttons, active=SPEEDS.index(DEFAULT),
                                        x=1.0, y=1.18, xanchor="right", yanchor="top")],
                      margin=dict(t=90, b=60))
    return fig


write_page("q1_mistakes", "q1", [q1_lines(), q1_heat()])
write_page("q2_adjusted_difference", "q2_bars", [q2_bars()])
write_page("q2_rate_by_time_left", "q2_lines", [q2_lines()])
print("DONE:", NOTE)