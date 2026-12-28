<div align="center">
  <img src="https://github.com/cnsfeir/cumplo-investor/assets/58790635/dc169e7b-2293-49ca-89f1-4cb038b0cd37" width="464"/>
</div>

<br>
<p align="center">
    <em>
      Decides which opportunities are worth investing in, <br> following the rules and limits of each person
    </em>
</p>
<br>

## What it does

It applies each person's rules and limits to the opportunities that Cumplo publishes, and records what it would invest
in. **It can't invest**: nothing in this service contacts Cumplo.

- A rule has a filter, an amount and the hours when it applies. Without a filter it's refused.
- There are nine limits. A missing one blocks everything.
- If the portfolio is unknown, older than two hours or doesn't match Cumplo's totals, nothing is chosen.

| Route | Purpose |
|---|---|
| `GET /investing` | Mode, rules, limits and what is missing |
| `PUT /investing/rules` | Replaces every rule |
| `PUT /investing/limits` | Replaces every limit |
| `POST /investing/start` | Starts recording what it would do |
| `POST /investing/pause` | Stops everything |
| `GET /investing/orders` | What it would have proposed |
| `GET /investing/decisions` | Why each opportunity was chosen or not |

## Development

`make lint`, `make format`, `poetry run pytest`, and `make integration` for the tests against the Firestore emulator.
