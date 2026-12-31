# cumplo-investor

## Overview
FastAPI service on Cloud Run (Santiago) that applies each person's rules and limits to the available opportunities and
requests the orders. It has no access to accounts and can't send an order: accountant checks everything again and does.

## Build & Run
- Install deps: `poetry install`
- Auto-fix lint + format: `make format`. Verify (CI gate): `make lint`
- Run tests: `poetry run pytest`, or `make integration` with the Firestore emulator

Python 3.13, Poetry 2.4.x.

## Architecture
- `business/evaluation.py`: the decision, as pure functions. `business/service.py`: applies it to everybody.
- `ports.py`: what the business logic needs. `integrations/firestore`: where it's kept, in the `investing` database.
- `routers/private.py` receives `funding_request.available` from spotter and `portfolio.updated` and `investment.settled` from accountant.
  Spotter asks `/opportunities/held` to not alert about what is ordered automatically.

## Rules that must not be broken
- **Whenever something is missing, old or doesn't add up, the answer is no.**
- **Orders are created inside a transaction that also changes the person's document**, so that two workers never use the
  same budget. Never create one in another way.
- There's one order per person, run and opportunity. A run starts each time it's turned on, and ignores the earlier ones.
- `plan_orders` is the only way to decide about several opportunities: the best net return uses the money first.
- Nothing here may contact Cumplo or hold a password, and only `integrations/pubsub.py` may publish. A test checks it.
- Real orders are in their own collection, one for each opportunity. They're saved before they're requested, and
  requested again on each reading until there's an answer. **An `unknown` one stops all the others.**
- Payments, amounts and limits are whole Chilean pesos. Days, weeks and months follow Chile's time.
- Without payers, the borrower counts as the payer for `per_payer`.

## Git Workflow
- Branch prefixes: `feat/`, `fix/`, `chore/`, `ci/`. Conventional-commit subjects, with an uppercase first letter.
- `master` is protected: every change requires a PR.
- The repo is public: no real companies, people or amounts in the tests.

## Build and deploy
`cloudbuild.yaml` builds and deploys. There's no trigger yet, so it's run by hand.
