# Trading King Scanner

Live NSE sector-heatmap scanner (Relative Strength/Weakness method).
Shows Market Bias, top sectors, candidate stocks, Entry / SL / T1 / T2 / T3, quantity and Moneycontrol news sentiment.

> Educational tool only. Not SEBI-registered investment advice. NSE endpoints are unofficial and may change or block requests.

## Run locally
```bash
git clone <your-repo-url>
cd <repo>
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py
```
Open http://localhost:5000

## Notes
- Best run on your own PC/home internet. Cloud servers (Render, Railway, etc.) often get blocked by NSE.
- Cloud start command: `gunicorn app:app` (Procfile included).

## Deploy on Vercel
Push to GitHub -> vercel.com -> Add New Project -> import repo -> Deploy.

## Credits
Entry timer, exit planner, risk gate and scanner rules adapted from github.com/Jakeschincariol/day-trader-skill (MIT License, (c) 2026 Jake Schincariol).
