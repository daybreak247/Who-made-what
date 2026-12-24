# Who Made What, live version

A phone-friendly web app that shows which company insiders are buying and selling, how big each trade was next to what they owned, and what their companies announced.

`update.py` reads new SEC filings and headlines and writes them to a small data file. GitHub runs it about once an hour on weekdays and publishes the app.

It passes its tests with sample filings, but it has not yet run against the live SEC site. Check the first few results against the official filings.

## Turn it on

1. Create a **public** GitHub repository and put these files in it. The main branch must be called `main`.
2. Go to Settings > Secrets and variables > Actions > New repository secret. Name it `SEC_CONTACT` and enter your name and email, like `Jane Doe jane@example.com`. The SEC asks automated tools to identify themselves, and only the SEC and the headline service receive it.
3. Go to Settings > Pages and set Source to **GitHub Actions**.
4. Go to Actions > Update the app > Run workflow. The first run can take 30 minutes or more because it loads about a week of filings.
5. Open the web address shown in the finished run. On a phone, use the browser's "Add to Home screen".

## What it uses

- Form 4: trades by directors, executives and owners of 10% or more
- Form 8-K: company announcements, shown in plain words
- Schedules 13D and 13G: owners above 5%
- TradingView: free price charts (1 day to 3 years). Keep their name and link on the charts
- GDELT: headline links for the 15 busiest stocks

It leaves out politicians, whose reports have limits on commercial use.

## Good to know

- It only shows companies worth about $100 million or more. Change `MIN_CAP` in `update.py` to adjust that. Size is estimated from share counts and prices in filings, and companies of unknown size are left out.
- It keeps 30 days of trades, 14 days of announcements and 7 days of headlines. It starts with about a week and fills up over time.
- If the SEC can't be reached, the app keeps the last good data.
- GitHub pauses scheduled runs in a public repository after 60 days with no activity. Turn them back on under Actions.
- GitHub Pages is fine for testing, but its rules don't allow running a commercial service on it. Move to paid hosting before charging.
- There are no phone alerts, logins or payments yet.

## Test it

`python tests/test_update.py`
