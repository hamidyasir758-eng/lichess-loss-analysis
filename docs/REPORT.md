# Results, Discussion and Limitations

All numbers below come from the project's own outputs. Percentage points are written "points".
Intervals are 95% confidence intervals.

## 1. Data and sample

| Step | Games |
|------|------:|
| Games parsed (1 Nov 00:00 to 3 Nov 04:45 UTC) | 6,570,455 |
| Valid result | 6,569,821 |
| Proper ending (not abandoned, unterminated, rules infraction) | 6,553,968 |
| Main speeds (bullet, blitz, rapid, classical) = clean sample | 6,477,143 |
| Clean games with both clocks and engine analysis | 650,510 |

- No duplicate game IDs. The move table has 43,294,791 rows from 658,135 analysed games.
- **Analysed games are not a random sample.** Their average rating is lower (1579 vs 1635), they contain more rapid
  games, and time forfeits are 2 to 3 points less common inside each speed. Mistake results are therefore reported
  per speed.

## 2. Mistake definition and its check

An engine score becomes a winning chance. The loss in winning chance after a move gives a label:
inaccuracy (5+ points), mistake (10+), blunder (15+).

The first version of these cut-offs was too strict. Comparing with Lichess's own marks showed the problem
(for example, Lichess's `?!` fell almost entirely into our "ok"), and the cut-offs were halved.
After that the labels follow Lichess's marks in order: median loss is 0.4 (no mark), 6.2 (`?!`), 11.3 (`?`), 31.4 (`??`).
Agreement is good but not perfect: 86.2% of Lichess blunders (`??`) are also our blunders, but `?` is spread out.
Our labels flag 11.4% of moves as mistake or blunder, against 15.4% for Lichess's `?` and `??`.
We use our own continuous definition as the main one.

## 3. Q1: When do mistakes happen?

- In the first 5 moves, mistakes are rare (about 3% to 5%), mostly because of known opening moves.
- In balanced positions the rate peaks at moves 21 to 30: bullet 26.29%, rapid 23.17%, blitz 21.69%, classical 20.62%.
  It falls to 8.76%, 7.47%, 7.26% and 6.35% from move 61.
- Time matters at the same stage of the game. In blitz, with 40%+ of the clock left versus under 5% left:
  moves 16-20 go from 20.00% to 28.74%, moves 21-30 from 20.99% to 28.17%, moves 31-40 from 19.34% to 24.78%.
- Looking at time left alone, without the stage of the game, gave misleading patterns, because plenty of time and early moves go together.

## 4. Q2: How low time changes mistakes, by rating

Extra mistakes + blunders per 100 moves with under 10% of the clock left versus 20%+ left, same stage of the game,
balanced positions, moves 11 to 40:

| Band | Blitz | Bullet | Rapid |
|------|------:|-------:|------:|
| <1000 | +4.76 ±1.36 | +4.64 ±1.97 | +4.91 ±2.61 |
| 1000-1399 | +4.26 ±0.62 | +5.64 ±0.88 | +3.77 ±1.19 |
| 1400-1799 | +3.73 ±0.43 | +5.07 ±0.74 | +3.62 ±0.74 |
| 1800-2199 | +4.35 ±0.40 | +5.40 ±0.72 | +3.34 ±0.66 |
| 2200+ | +5.53 ±0.51 | +8.62 ±1.24 | +4.02 ±1.24 |

- 16 of 17 groups are clearly above zero. Classical 1400-1799 (+0.68 ±3.51) is not; classical has too few low-time moves.
- The largest effect is bullet 2200+. In rapid the bands overlap, so no band difference can be claimed.
- Moves with a clock value above the starting time scale (about 7,300 moves) were removed as data errors.

## 5. Q3: After a loss

Between players, score compared with the rating-based expectation (after a loss minus after a win):

| Speed | Difference |
|-------|-----------:|
| Blitz | -1.33 ±0.11 |
| Bullet | -1.25 ±0.13 |
| Rapid | -3.48 ±0.19 |
| Classical | -1.26 ±1.17 |

Within the same player, against that player's own average (players with up to 100 games):

| Speed | Difference | Players |
|-------|-----------:|--------:|
| Blitz | -0.93 ±0.12 | 165,097 |
| Bullet | -0.67 ±0.13 | 96,125 |
| Rapid | -1.91 ±0.21 | 65,940 |
| Classical | -1.20 ±1.59 | 1,570 |

- The direction is the same in blitz, bullet and rapid, and it does not change with a limit of 50, 100 or 200 games.
  Classical has too little data (its interval includes zero).
- About 54% to 70% of the between-player gap remains within players, so part of the raw gap was a difference between
  kinds of players.
- Tournament games show a weaker effect and were kept separate.
- This does not show that a loss causes worse play. Tiredness, time of day and session length look the same here,
  and players who stop after a loss are not in the data.
- In the within-player data, games played soon after another game score slightly higher than a player's average
  (about +0.24 to +0.45 points). This offset is probably in both groups, so only the differences are used.

## 6. Q4: Openings and the lower-rated player

- The Elo formula did not fit this data: the lower-rated player scored more than expected at every gap
  (100-199: 37.91% vs 32.10%; 200-399: 26.05% vs 16.98%; 400+: 14.46% vs 4.28%).
  Colour mattered too (+8.54 as White, +5.50 as Black). So openings are judged against our own baseline
  (same speed, colour and gap bucket), not against Elo.
- After a Bonferroni correction, 17 of 89 family-and-colour groups and 19 of 113 variation groups are clearly different
  from the baseline. Family effects range from -3.55 to +3.94 points, and the typical interval is about ±1.1.
- The same family often flips sign with the colour of the lower-rated player, for example Queen's Gambit Accepted
  (+3.94 as White, -3.22 as Black). This suggests the effect is mainly about which colour an opening favours,
  not about helping weaker players. This is our interpretation and was not tested separately.
- The top single entry (Scotch Game, lower-rated White, +6.38 ±1.81) is probably overstated, because it was picked
  as the largest of many noisy estimates (winner's curse).
- Players choose their own openings, so these are links, not effects of the opening itself.

## 7. Q5: Squares

- Captures are concentrated in the centre: d4, d5, e4 and e5 hold about a quarter of each colour's captures.
- Mistakes are not concentrated there. After removing the effect of which piece moved and when, excess mistakes are highest
  on the g and h files and on the mover's own rank 7, and about zero in the centre.
- Mixing of piece type and game stage explains about half (White) to two thirds (Black) of the differences between squares.
- f7 for White is a large outlier (+17.8 points). A likely reason is sacrifices that the engine marks as errors; this was not tested.
- No confidence intervals were computed for Q5, so differences of about 1 point should not be trusted.

## 8. Limitations

1. Only about 10% of games are analysed, and they differ from the rest in rating mix and time-forfeit rate.
2. Three days of one month. Results may not hold for other periods.
3. Mistake rates use balanced positions only, which raises the rate and can select players who played well.
4. Time left and move number are linked, which makes simple time comparisons misleading.
5. Observational data throughout. Gaps in Q3 are start-to-start (the data has no end time), and "non-tournament" only
   means "not a tournament".
6. Our mistake labels are stricter than Lichess's in some cases and do not match its `?` mark well.
7. Confidence intervals for Q3 do not account for each game appearing for both players.
8. Classical results are not conclusive anywhere.

## 9. Conclusion

In this sample, mistakes peak in the middle of the game, rise sharply when a player is short of time (by about 3 to 6 points
per 100 moves, more for strong bullet players), and are slightly more common in the game right after a loss even for the same
player. Opening effects on the lower-rated player's result are small and mostly reflect colour. Captures cluster in the centre,
while mistakes cluster on the edges, especially the king side. None of this proves a cause.
