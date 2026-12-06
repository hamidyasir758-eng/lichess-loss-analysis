"""
How Chess Games Are Lost - Streamlit dashboard
Run from the project folder:   streamlit run dashboard\\app.py
Single file, no local imports. Reads the Parquet files made in Phases 2-5.
"""
from pathlib import Path

import plotly.express as px
import plotly.graph_objects as go
import polars as pl
import streamlit as st

st.set_page_config(page_title="How Chess Games Are Lost", layout="wide")

BASE = next(p for p in Path(__file__).resolve().parents if (p / "data").is_dir())
PROC = BASE / "data" / "processed"

SPEEDS = ["bullet", "blitz", "rapid", "classical"]
DEFAULT_SPEED = "blitz"
SPEED_COLORS = {"bullet": "#D55E00", "blitz": "#0072B2", "rapid": "#009E73", "classical": "#CC79A7"}
BANDS = ["<1000", "1000-1399", "1400-1799", "1800-2199", "2200+"]
BAND_COLORS = {"<1000": "#E69F00", "1000-1399": "#56B4E9", "1400-1799": "#009E73",
               "1800-2199": "#0072B2", "2200+": "#D55E00"}
MR_ORDER = ["01-05", "06-10", "11-15", "16-20", "21-30", "31-40", "41-60", "61+"]
TL_ORDER = ["4: 40%+", "3: 20-40%", "2: 10-20%", "1: 5-10%", "0: <5%"]   # plenty of time -> little
TL_LABEL = {t: t.split(": ")[1] for t in TL_ORDER}
FILES = "abcdefgh"
MIN_LABELLED_SQUARE = 50_000


# ------------------------------------------------------------------ helpers
@st.cache_data(show_spinner=False)
def load(name: str) -> pl.DataFrame:
    path = PROC / name
    if not path.exists():
        raise FileNotFoundError(
            f"{name} was not found in {PROC}. Run the script that creates it first.")
    return pl.read_parquet(path)


def explain(how, found, careful):
    with st.expander("Explanation (read this first)", expanded=True):
        st.markdown("**How to read this chart**")
        for t in how:
            st.markdown(f"- {t}")
        st.markdown("**What we found**")
        for t in found:
            st.markdown(f"- {t}")
        st.markdown("**Be careful**")
        for t in careful:
            st.markdown(f"- {t}")


def safe(fn):
    """Run one tab. If it fails, show the error there and keep the other tabs working."""
    try:
        fn()
    except Exception as e:  # noqa: BLE001
        st.error(f"This tab could not be drawn: {type(e).__name__}: {e}")


# ------------------------------------------------------------------ Q1
def tab_q1():
    st.subheader("Q1. When do mistakes happen?")
    cells = load("q1q2_cells.parquet")
    byno = load("q1_by_moveno.parquet")

    fig = go.Figure()
    for sp in SPEEDS:
        d = byno.filter((pl.col("speed") == sp) & (pl.col("n") >= 2000)
                        & (pl.col("move_no") <= 80)).sort("move_no")
        if d.height == 0:
            continue
        fig.add_trace(go.Scatter(
            x=d["move_no"].to_list(), y=(100 * d["bad"] / d["n"]).to_list(),
            mode="lines", name=sp, line=dict(color=SPEED_COLORS[sp], width=2.5),
            customdata=d["n"].to_list(),
            hovertemplate="move %{x}<br>%{y:.1f}% mistakes<br>%{customdata:,} moves<extra>" + sp + "</extra>"))
    fig.update_layout(template="plotly_white", height=430, title="Mistake rate by move number",
                      xaxis_title="Move number (each player's move)",
                      yaxis_title="Mistakes + blunders (% of moves)", margin=dict(t=60, b=50))
    st.plotly_chart(fig)

    speed = st.selectbox("Speed for the heatmap", SPEEDS, index=SPEEDS.index(DEFAULT_SPEED), key="q1_speed")
    c = (cells.filter(pl.col("speed") == speed).group_by("mr", "tl")
         .agg(n=pl.col("n").sum(), bad=pl.col("bad_moves").sum()))
    look = {(r["mr"], r["tl"]): r for r in c.iter_rows(named=True)}
    z, txt, nn = [], [], []
    for mr in MR_ORDER:
        zr, tr, nr = [], [], []
        for tl in TL_ORDER:
            r = look.get((mr, tl))
            ok = r is not None and r["n"] >= 2000
            zr.append(100 * r["bad"] / r["n"] if ok else None)
            tr.append(f"{100 * r['bad'] / r['n']:.0f}" if ok else "")
            nr.append(r["n"] if r is not None else 0)
        z.append(zr)
        txt.append(tr)
        nn.append(nr)
    hm = go.Figure(go.Heatmap(
        z=z, x=[TL_LABEL[t] for t in TL_ORDER], y=MR_ORDER, text=txt, texttemplate="%{text}",
        customdata=nn, colorscale="YlOrRd", zmin=0, zmax=35, xgap=2, ygap=2,
        colorbar=dict(title="% of moves"),
        hovertemplate="moves %{y}, time left %{x}<br>%{z:.1f}% mistakes<br>%{customdata:,} moves<extra></extra>"))
    hm.update_layout(template="plotly_white", height=480,
                     title=f"Mistake rate by stage of game and time left ({speed})",
                     xaxis_title="Time left on own clock (share of starting time)",
                     yaxis=dict(title="Move range", autorange="reversed", type="category"),
                     margin=dict(t=60, b=50))
    st.plotly_chart(hm)

    explain(
        how=["Top chart: one line per game speed. Height = mistakes + blunders per 100 moves.",
             "Heatmap: rows = stage of the game, columns = time left on the player's own clock "
             "(plenty on the left, almost none on the right). Darker = more mistakes.",
             "A mistake is a move that cuts the player's winning chance by 10+ points (Stockfish). "
             "15+ points is a blunder."],
        found=["Mistakes are rare in the first moves and are most common around moves 21-30.",
               "At the same stage of the game, mistakes are more common when the clock is almost empty.",
               "Bullet (fastest) has the highest mistake rate at most stages."],
        careful=["Only balanced positions are counted (win chance 20-80% before the move).",
                 "Late in long games only players who played well are still in balanced positions, "
                 "so the fall in the line is partly selection.",
                 "Heatmap cells with fewer than 2,000 moves are left blank."])


# ------------------------------------------------------------------ Q2
def tab_q2():
    st.subheader("Q2. How much does short time hurt, by rating?")
    diff = load("q2_adjusted_diff.parquet")
    cells = load("q1q2_cells.parquet")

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
            text=[f"{v:+.1f}" for v in ys], textposition="outside",
            customdata=[[look[b]["low_moves"], look[b]["players"]] for b in xs],
            hovertemplate="%{x}: %{y:+.2f} points<br>%{customdata[0]:,} low-time moves, "
                          "%{customdata[1]:,} players<extra>" + sp + "</extra>"))
    fig.add_hline(y=0, line_color="#333", line_width=1)
    fig.update_layout(template="plotly_white", barmode="group", height=500,
                      title="Extra mistakes when time is short (<10% of clock left vs 20%+ left)",
                      xaxis_title="Rating band of the player", legend_title="Speed",
                      yaxis_title="Extra mistakes per 100 moves (percentage points)",
                      margin=dict(t=70, b=60))
    st.plotly_chart(fig)
    explain(
        how=["Each bar = extra mistakes per 100 moves when less than 10% of the clock is left, "
             "compared with 20%+ left, at the same stage of the game.",
             "Thin lines are 95% confidence intervals. If a line does not touch 0, the effect is "
             "unlikely to be luck."],
        found=["16 of 17 groups make clearly more mistakes when short of time, usually 3 to 6 extra per 100 moves.",
               "Biggest effect: bullet players rated 2200+ (about +8.6).",
               "In rapid, the rating bands are too close to tell apart."],
        careful=["This is a link, not proof of cause: positions with little time can also be harder.",
                 "Classical has very few low-time moves. Do not draw conclusions from it.",
                 "The 10% and 20% cut-offs are our own choice."])

    st.markdown("---")
    speed = st.selectbox("Speed", SPEEDS, index=SPEEDS.index(DEFAULT_SPEED), key="q2_speed")
    d = (cells.filter(pl.col("mr").is_in(["11-15", "16-20", "21-30", "31-40"]) & (pl.col("speed") == speed))
         .group_by("band", "tl").agg(n=pl.col("n").sum(), bad=pl.col("bad_moves").sum()))
    ln = go.Figure()
    for b in BANDS:
        rows = {r["tl"]: r for r in d.filter(pl.col("band") == b).iter_rows(named=True)}
        keep = [t for t in TL_ORDER if t in rows and rows[t]["n"] >= 1000]
        if not keep:
            continue
        ln.add_trace(go.Scatter(
            x=[TL_LABEL[t] for t in keep], y=[100 * rows[t]["bad"] / rows[t]["n"] for t in keep],
            mode="lines+markers", name=b, line=dict(color=BAND_COLORS[b], width=2.5),
            customdata=[rows[t]["n"] for t in keep],
            hovertemplate="time left %{x}<br>%{y:.1f}% mistakes<br>%{customdata:,} moves<extra>" + b + "</extra>"))
    ln.update_layout(template="plotly_white", height=470,
                     title=f"Mistake rate as the clock runs down ({speed})",
                     xaxis=dict(title="Time left on own clock", categoryorder="array",
                                categoryarray=[TL_LABEL[t] for t in TL_ORDER]),
                     yaxis_title="Mistakes + blunders (% of moves)", legend_title="Rating band",
                     margin=dict(t=60, b=50))
    st.plotly_chart(ln)
    explain(
        how=["Each line is a rating band. Left = plenty of time, right = almost none.",
             "Height = mistakes per 100 moves."],
        found=["Lower-rated players make more mistakes at every time level.",
               "Most lines rise toward the right: less time, more mistakes."],
        careful=["Not adjusted for move number (moves with lots of time are mostly earlier moves). "
                 "Use the bar chart above for a fair comparison.",
                 "Only moves 11-40 in balanced positions. Points with fewer than 1,000 moves are removed."])


# ------------------------------------------------------------------ Q3
def tab_q3():
    st.subheader("Q3. Do players do worse right after a loss?")
    levels = load("q3_levels.parquet")
    diffs = load("q3_diffs.parquet")
    within = load("q3_within_player.parquet")

    measure = st.radio("Measure", ["Win rate (%)", "Score above what ratings predict (points)"],
                       horizontal=True, key="q3_measure")
    m = "w" if measure.startswith("Win") else "ex"
    lv = levels.filter(pl.col("measure") == m)
    fig = go.Figure()
    colors = {"win": "#2E8B57", "draw": "#8A8A8A", "loss": "#C0392B"}
    names = {"win": "after a win", "draw": "after a draw", "loss": "after a loss"}
    for prev in ["win", "draw", "loss"]:
        look = {r["speed"]: r for r in lv.filter(pl.col("previous_game") == prev).iter_rows(named=True)}
        xs = [s for s in SPEEDS if s in look]
        if not xs:
            continue
        fig.add_trace(go.Bar(
            name=names[prev], x=xs, y=[look[s]["mean_pct"] for s in xs], marker_color=colors[prev],
            error_y=dict(type="data", array=[look[s]["ci_plus_minus"] for s in xs]),
            customdata=[[look[s]["games"], look[s]["players"]] for s in xs],
            hovertemplate="%{x}: %{y:.2f}<br>%{customdata[0]:,} games, %{customdata[1]:,} players<extra>"
                          + names[prev] + "</extra>"))
    fig.update_layout(template="plotly_white", barmode="group", height=480,
                      title="Result of a game, by the result of the player's previous game",
                      xaxis_title="Game speed", legend_title="Previous game",
                      yaxis_title=measure, margin=dict(t=70, b=60))
    if m == "ex":
        fig.add_hline(y=0, line_color="#333", line_width=1)
    st.plotly_chart(fig)
    explain(
        how=["Each bar is the average result of a player's game, split by how their previous game ended "
             "(next game within 30 minutes, same speed, non-tournament, players with up to 100 games).",
             "Option 2 compares the result with what the two players' ratings predict (Elo formula). "
             "Thin lines are 95% intervals."],
        found=["Players score less right after a loss than right after a win, in every speed."],
        careful=["Players who just won are often in better form, so this compares different kinds of players. "
                 "The next chart removes that.",
                 "Players who quit after a loss are not in this data.",
                 "Intervals are clustered by player but ignore that each game appears for both players, "
                 "so do not trust differences of about 0.1."])

    st.markdown("---")
    cap = st.radio("Players with at most this many games", [50, 100, 200], index=1,
                   horizontal=True, key="q3_cap")
    
    prefix = {50: "cap 50", 100: "base", 200: "cap 200"}[cap]
    base = diffs.filter((pl.col("measure") == "ex") & pl.col("variant").str.starts_with(prefix))
    wi = within.filter(pl.col("cap") == cap)
    f2 = go.Figure()
    for label, df, color in (("Between players (vs rating prediction)", base, "#7F7F7F"),
                             ("Same player vs their own average", wi, "#0072B2")):
        look = {r["speed"]: r for r in df.iter_rows(named=True)}
        xs = [s for s in SPEEDS if s in look]
        if not xs:
            continue
        f2.add_trace(go.Bar(
            name=label, x=xs, y=[look[s]["loss_minus_win_pp"] for s in xs], marker_color=color,
            error_y=dict(type="data", array=[look[s]["ci_plus_minus"] for s in xs]),
            text=[f"{look[s]['loss_minus_win_pp']:+.2f}" for s in xs], textposition="outside"))
    f2.add_hline(y=0, line_color="#333", line_width=1)
    f2.update_layout(template="plotly_white", barmode="group", height=480,
                     title="Score after a loss minus score after a win",
                     xaxis_title="Game speed", legend_title="Comparison",
                     yaxis_title="Difference (percentage points)", margin=dict(t=70, b=60))
    st.plotly_chart(f2)
    explain(
        how=["Each bar = (score after a loss) minus (score after a win). Below 0 = worse after a loss.",
             "Grey bars compare different players. Blue bars compare each player with their own "
             "average, which removes differences in skill between players."],
        found=["Blue bars are below 0 for blitz, bullet and rapid, and their intervals do not touch 0: "
               "the same player does slightly worse right after a loss (about 1 point in blitz, "
               "0.7 in bullet, 1.9 in rapid at the 100-game setting).",
               "Changing the games limit (50, 100, 200) does not change the direction."],
        careful=["This is what happens AFTER a loss. It does not prove the loss caused it: tiredness, "
                 "time of day and long sessions look the same in this data.",
                 "Classical has too few players: its interval includes 0, so no conclusion.",
                 "Players' games right after another game are slightly better than their average "
                 "(a small offset in the data), so trust the differences, not single levels."])

    with st.expander("Does the answer depend on my choices? (score above rating prediction)"):
        t = (diffs.filter(pl.col("measure") == "ex")
             .select("variant", "speed", "games_after_loss", "loss_minus_win_pp", "ci_plus_minus")
             .sort("speed", "variant"))
        st.dataframe(t.to_pandas(), hide_index=True)


# ------------------------------------------------------------------ Q4
def tab_q4():
    st.subheader("Q4. Openings and the lower-rated player")
    fam = load("q4_family.parquet")
    var = load("q4_variation.parquet")

    side = st.radio("The lower-rated player has", ["White", "Black"], horizontal=True, key="q4_side")
    is_white = side == "White"
    metric_name = st.radio(
        "Colour the boxes by",
        ["Score vs baseline (points)", "Upset rate: lower-rated player wins (%)"],
        horizontal=True, key="q4_metric")
    use_excess = metric_name.startswith("Score")
    col = "excess_score_pp" if use_excess else "upset_pct"

    f = fam.filter(pl.col("lower_is_white") == is_white)
    if f.height == 0:
        st.warning("No openings with enough games for this choice.")
        return

    # ---- 1. treemap of the 25 most played families
    top = f.sort("games", descending=True).head(25).to_dicts()
    vals = [r[col] for r in top]
    marker = dict(colors=vals, colorscale="RdBu" if use_excess else "YlOrRd",
                  colorbar=dict(title="points" if use_excess else "%"))
    if use_excess:
        lim = max(abs(x) for x in vals) or 1
        marker.update(cmin=-lim, cmax=lim)
    tm = go.Figure(go.Treemap(
        labels=[r["family"] for r in top], parents=[""] * len(top),
        values=[r["games"] for r in top], marker=marker,
        text=[f"{v:+.1f}" if use_excess else f"{v:.1f}%" for v in vals],
        texttemplate="%{label}<br>%{text}", textposition="middle center",
        hovertemplate="%{label}<br>%{text}<br>%{value:,} games<extra></extra>"))
    tm.update_layout(height=520, margin=dict(t=40, b=10, l=10, r=10),
                     title=f"25 most played opening families (lower-rated player has {side})")
    st.plotly_chart(tm)
    explain(
        how=["Each box is one opening family. A bigger box means more games.",
             "Colour (option 1): how the lower-rated player scored compared with other games of the same "
             "speed, colour and rating gap. Blue = better than baseline, red = worse. "
             "Option 2 shows the plain upset rate (share of games the lower-rated player won).",
             "Only the 25 most played families are shown."],
        found=["Openings differ by a few points: family effects range from about -3.6 to +3.9.",
               "The same family often flips sign when the lower-rated player changes colour, so most of the "
               "effect is about which colour the opening favours, not about helping weaker players."],
        careful=["Players choose their own openings, so this shows a link, not a cause.",
                 "Read results as 'better or worse than an average opening'.",
                 "Winner's curse: the most extreme boxes are partly luck."])

    # ---- 2. drill down: variations of one family
    st.markdown("---")
    fams = [r["family"] for r in f.sort("games", descending=True).to_dicts()]
    pick = st.selectbox("Choose a family to see its variations", fams, key="q4_family_pick")
    v = (var.filter((pl.col("lower_is_white") == is_white) & (pl.col("family") == pick))
         .with_columns(pl.when(pl.col("variation").is_null() | (pl.col("variation") == ""))
                       .then(pl.lit("(no variation)")).otherwise(pl.col("variation")).alias("variation"))
         .sort("excess_score_pp"))
    if v.height == 0:
        st.info("This family has no variation with 2,000+ games for this colour.")
    else:
        rows = v.to_dicts()
        vb = go.Figure(go.Bar(
            x=[r["excess_score_pp"] for r in rows], y=[r["variation"] for r in rows], orientation="h",
            marker_color=["#C0392B" if r["significant"] else "#B0B0B0" for r in rows],
            error_x=dict(type="data", array=[r["ci_score"] for r in rows]),
            customdata=[[r["games"]] for r in rows],
            hovertemplate="%{y}<br>%{x:+.2f} points<br>%{customdata[0]:,} games<extra></extra>"))
        vb.add_vline(x=0, line_color="#333", line_width=1)
        vb.update_layout(template="plotly_white", height=max(300, 40 * len(rows) + 120),
                         title=f"{pick}: variations (lower-rated player has {side})",
                         xaxis_title="Score vs baseline (percentage points)",
                         margin=dict(t=60, b=50, l=200))
        st.plotly_chart(vb)
        st.caption("Red bars are clearly different from zero even after correcting for many comparisons. "
                   "Grey bars could be luck. Lines are 95% intervals.")

    # ---- 3. all families, ranked
    st.markdown("---")
    rows = f.sort("excess_score_pp").to_dicts()
    bar = go.Figure(go.Bar(
        x=[r["excess_score_pp"] for r in rows], y=[r["family"] for r in rows], orientation="h",
        marker_color=["#C0392B" if r["significant"] else "#B0B0B0" for r in rows],
        error_x=dict(type="data", array=[r["ci_score"] for r in rows]),
        customdata=[[r["games"], r["upset_pct"]] for r in rows],
        hovertemplate="%{y}<br>%{x:+.2f} points<br>%{customdata[0]:,} games, "
                      "upset rate %{customdata[1]:.1f}%<extra></extra>"))
    bar.add_vline(x=0, line_color="#333", line_width=1)
    bar.update_layout(template="plotly_white", height=max(450, 22 * len(rows) + 120),
                      title=f"All opening families, lower-rated player has {side} "
                            "(red = clear after correcting for many comparisons)",
                      xaxis_title="Score vs baseline (percentage points)",
                      margin=dict(t=70, b=50, l=220))
    st.plotly_chart(bar)
    explain(
        how=["Each bar is one opening family. A bar to the right means the lower-rated player scored better "
             "than baseline. Thin lines are 95% intervals.",
             "Red bars stay clearly different from 0 even after correcting for looking at many openings."],
        found=["Some families are clearly different, but the effects are small (a few points)."],
        careful=["Same cautions as above. Observational data only."])


# ------------------------------------------------------------------ Q5
def tab_q5():
    st.subheader("Q5. Which squares see captures and mistakes?")
    board = load("q5_board.parquet")

    who = st.radio("Moves made by", ["White", "Black"], horizontal=True, key="q5_who")
    metric = st.radio("Show", ["Captures (% of this colour's captures)",
                               "Mistake rate (% of moves)",
                               "Mistake rate vs similar moves (points)"], key="q5_metric")
    b = board.filter(pl.col("mover_is_white") == (who == "White"))
    if metric.startswith("Captures"):
        col, scale, mid = "capture_share_pct", "YlOrRd", None
    elif metric.startswith("Mistake rate (%"):
        col, scale, mid = "mistake_rate_pct", "YlOrRd", None
    else:
        col, scale, mid = "excess_pp", "RdBu_r", 0
    needs_min = col != "capture_share_pct"

    z = [[None] * 8 for _ in range(8)]
    txt = [[""] * 8 for _ in range(8)]
    nn = [[0] * 8 for _ in range(8)]
    for r in b.iter_rows(named=True):
        fi, ri = int(r["file_no"]) - 1, int(r["rank_no"]) - 1
        if not (0 <= fi < 8 and 0 <= ri < 8):
            continue
        nn[ri][fi] = r["labelled"]
        val = r[col]
        if val is None or (needs_min and r["labelled"] < MIN_LABELLED_SQUARE):
            continue
        z[ri][fi] = val
        txt[ri][fi] = f"{val:.1f}"
    vals = [x for row in z for x in row if x is not None]
    kw = {}
    if mid is not None and vals:
        lim = max(abs(min(vals)), abs(max(vals)))
        kw = dict(zmin=-lim, zmax=lim)
    hm = go.Figure(go.Heatmap(
        z=z, x=list(FILES), y=list(range(1, 9)), text=txt, texttemplate="%{text}",
        colorscale=scale, xgap=2, ygap=2, customdata=nn,
        hovertemplate="square %{x}%{y}<br>value %{z:.2f}<br>%{customdata:,} analysed moves<extra></extra>",
        **kw))
    hm.update_layout(template="plotly_white", height=680,
                     title=f"{who}'s moves: {metric}",
                     xaxis=dict(title="File", side="bottom", fixedrange=True),
                     yaxis=dict(title="Rank (1 = White's side)", dtick=1, fixedrange=True,
                                scaleanchor="x", scaleratio=1),
                     margin=dict(t=70, b=50))
    st.plotly_chart(hm)
    explain(
        how=["The grid is the chessboard seen from White's side (rank 1 at the bottom, files a-h across).",
             "A square is where the moved piece landed. Captures: share of all captures made by this colour. "
             "Mistake rate: mistakes + blunders per 100 moves landing there.",
             "'Vs similar moves' removes the effect of WHICH piece moved and WHEN in the game, so it shows what "
             "is special about the square. Red = more mistakes than expected, blue = fewer."],
        found=["Captures are concentrated in the centre (d4, d5, e4, e5 are about a quarter of all captures).",
               "Mistakes are NOT concentrated in the centre. They are more common on the g and h files "
               "(king side), and rank 7 of the mover's own side is the most dangerous.",
               "About half to two thirds of the differences between squares is explained by which piece "
               "moves there and at what stage."],
        careful=["Only the 650,510 analysed games; all speeds and ratings are mixed.",
                 "Mistakes are counted only in balanced positions (win chance 20-80%).",
                 "Mistake views leave out squares with fewer than 50,000 analysed moves.",
                 "No confidence intervals here: ignore differences of about 1 point.",
                 "Castling moves are not included."])


# ------------------------------------------------------------------ page
st.title("How Chess Games Are Lost")
st.caption("Lichess rated games, 1-3 November 2026 (6,570,455 games). Mistake charts use the "
           "650,510 clean games that have both engine analysis and clock data. "
           "Results show links, not causes.")

t1, t2, t3, t4, t5, t6 = st.tabs(["Q1 When", "Q2 Time pressure", "Q3 After a loss",
                                  "Q4 Openings", "Q5 Squares", "About"])
with t1:
    safe(tab_q1)
with t2:
    safe(tab_q2)
with t3:
    safe(tab_q3)
with t4:
    safe(tab_q4)
with t5:
    safe(tab_q5)
with t6:
    st.markdown("""
**Data.** First 2 GB of the Lichess November 2026 standard rated games file (CC0), 1 Nov 00:00 to 3 Nov 04:45 UTC.
Usernames are hashed, so no real names are stored.

**Mistake definition.** The engine score is turned into a winning chance. A move that lowers the mover's winning
chance by 5 / 10 / 15 points is an inaccuracy / mistake / blunder. Only about 10% of games have engine analysis,
and they are not a random sample (more rapid and classical, fewer time forfeits).

**Limitations.** Observational data, so results show links and not causes. Balanced positions only for mistake rates.
Classical has little data. Rating-based expected scores are biased in this data (the lower-rated player does
better than the Elo formula says), so Q4 uses its own baseline.
""")