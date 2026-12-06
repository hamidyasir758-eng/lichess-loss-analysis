# How Chess Games Are Lost

Instead of asking which openings win most often, this project asks **how games are actually lost**.
It uses 6,570,455 Lichess rated games (1 to 3 November 2026) and an interactive Streamlit dashboard
that shows when mistakes happen, how the clock changes them, what happens after a loss,
which openings go with better results for lower-rated players, and which squares see the most
captures and mistakes.

All results describe **links in observational data, not causes**.

## Research questions

| # | Question | Data used |
|---|----------|-----------|
| Q1 | When do mistakes happen (move number, time left)? | Analysed games with clocks |
| Q2 | How does low time change mistakes, by rating band? | Analysed games with clocks |
| Q3 | Do players do worse right after a loss? | All clean games |
| Q4 | Which openings go with better results for the lower-rated player? | All clean games with a rating gap of 100+ |
| Q5 | Which squares see the most captures and mistakes? | Analysed games |

## Data

- Source: [Lichess open database](https://database.lichess.org/), standard rated games, November 2026 (CC0).
- The monthly file is about 30.9 GB, so only the **first 2 GB** was downloaded and streamed (never unzipped).
  It covers 1 Nov 00:00 to 3 Nov 04:45 UTC. A time window keeps each player's consecutive games together (needed for Q3).
- Usernames are hashed with a private random salt during parsing. The salt file is never uploaded.

## Workflow

```mermaid
flowchart TD
    A[Lichess PGN .zst<br/>first 2 GB] --> B[parse_to_parquet.py<br/>stream, hash names]
    B --> C[games table<br/>6.57M rows]
    B --> D[moves table<br/>43.3M rows, analysed games only]
    C --> E[phase3_audit.py<br/>filters + checks]
    E --> F[clean_games.parquet<br/>6.48M games]
    D --> G[phase4a_features.py<br/>win%, mistake labels, time features]
    F --> G
    F --> H[phase4b_player_games.py<br/>previous-game result]
    F --> I[phase4c_openings_squares.py]
    G --> J[Q1 / Q2 analysis<br/>phase5a, 5b, 5b2]
    G --> K[Q5 analysis<br/>phase5e]
    H --> L[Q3 analysis<br/>phase5c, 5c2]
    I --> M[Q4 analysis<br/>phase5d]
    J --> N[Result tables<br/>data/processed/*.parquet]
    K --> N
    L --> N
    M --> N
    N --> O[dashboard/app.py<br/>Streamlit]
```

## Method summary

- **Mistake definition:** engine evaluation converted to a winning chance, win% = 50 + 50 x (2 / (1 + exp(-0.00368208 x cp)) - 1).
  The mover's loss in win% is labelled inaccuracy (5+), mistake (10+) or blunder (15+) points.
  These cut-offs were checked against Lichess's own marks and do not match them perfectly (see the report).
- **Balanced positions:** mistake rates use only moves where the mover's win chance was 20 to 80% before the move.
- **Time left:** clock divided by (base time + 40 x increment).
- **Confidence intervals:** 95%, clustered by player (or by game) where moves or games are related.
- **Q3:** compared between players, then within the same player against their own average
  (leaving out the game itself and the previous game).
- **Q4:** judged against our own baseline (same speed, colour and rating gap), with a Bonferroni correction.

## Repository structure

```
lichess-loss-analysis/
├── dashboard/app.py            Streamlit dashboard (all charts + explanations)
├── src/                        one script per phase (see the workflow above)
├── reports/figures/            standalone HTML charts
├── docs/REPORT.md              results, discussion and limitations
├── data/                       NOT uploaded (raw file, large tables); small result tables only
├── requirements.txt
└── README.md
```

## How to run

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows
pip install -r requirements.txt
streamlit run dashboard\app.py
```

The dashboard reads these small result tables from `data/processed/`:
`q1q2_cells`, `q1_by_moveno`, `q2_adjusted_diff`, `q3_levels`, `q3_diffs`, `q3_within_player`,
`q4_family`, `q4_variation`, `q5_board` (all `.parquet`).

To rebuild everything from scratch, download the first 2 GB of the November 2026 file into `data/raw/`
and run the scripts in `src/` in phase order (parse, audit, 4a, 4b, 4c, 5a, 5b, 5b2, 5c, 5c2, 5d, 5e).

## Main limitations

- Only about 10% of games have engine analysis, and they are not a random sample.
- Only 3 days of one month.
- Observational data: no result here proves a cause.
- Classical games have too little data for firm conclusions.
