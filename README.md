# Index Swapper

A prototype that finds course index swaps for students, including swaps of three or more people.
It uses made-up students and timetables and is **not connected to STARS**.

## Run it

Needs Python 3.10 or newer.

```bash
pip install -r requirements.txt
cp .env.example .env
python -m app.seed
uvicorn app.main:app
```

Open http://localhost:8000. Run the tests with `python -m pytest`.

## Host it

[Deploy to Render](https://render.com/deploy?repo=https://github.com/christopherakahaw-dev/swap_swap/tree/claude/wizardly-knuth-enr62y)
reads `render.yaml`. The free plan sleeps when idle and restarts with fresh data.
Anyone with the address can use the demo accounts, including Admin, so never add real student data.

## Demo script

1. **Admin:** choose **Reset demo**.
2. **3-way swap:** Ali (10011 → 10012) and Ben (10012 → 10013) are already waiting. Sign in as **Cara**, click SW1001 on the timetable and pick 10011.
3. **Linked swap:** sign in as **Dana**, click SW1002 and pick 10022. It clashes with SW1003, so follow the link in the warning and pick 10032.
4. **Admin:** choose **Run matching**. All of them move at once.

## How matching works

A solver looks at every request at once (`app/matcher.py`). No index goes over capacity, no timetable
clashes, and linked requests both move or neither does. It breaks ties in this order:

1. Requests that have missed 3 rounds
2. Most requests filled
3. Longest wait
4. Better preference
5. Random draw, with its seed saved

All swaps in a round happen in one database transaction. If any check fails, nothing changes.

## Daily matching

`python -m app.rounds` runs one round. Schedule it (for example with cron) at the time in `MATCHING_TIME`.

## Microsoft sign-in

Register a web app in Microsoft Entra with the redirect address `<your site>/login/microsoft/callback`,
then fill in the `MS_` values in `.env`. The university's IT team may need to approve it.
Outside the demo, set `DEMO_LOGIN=0` and a `SESSION_SECRET`, and serve the site over HTTPS.
