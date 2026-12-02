# PSX Guardian Pro

PSX (Pakistan Stock Exchange) ke liye analysis app: intraday aur weekly signals (track record ke saath), fair price, company news, dividend/bonus/right tracker, board meetings, sector heatmap, Shariah filter, compare, watchlist, personal portfolio aur optional Telegram alerts.

Data PSX ke official Data Portal (dps.psx.com.pk) se GitHub Actions ke zariye aata hai, aur app GitHub Pages par chalti hai. Dono free hain.

## Files

| File | Kaam |
|---|---|
| `index.html` | Poori app (jo aap phone par kholte hain) |
| `scripts/psx_fetch.py` | PSX portal se data uthata hai |
| `scripts/analysis.py` | Signals, fair value, dividends, score |
| `scripts/news.py` | Business Recorder, Profit, Mettis, ProPakistani, Dawn, Tribune ki RSS news, company tags, positive/negative |
| `scripts/notify.py` | Telegram alerts (optional) |
| `scripts/run.py` | Sab ko chalata hai, `data/` folder mein files banata hai |
| `.github/workflows/update.yml` | Har 30 min (market time) aur roz shaam ko khud chalta hai |
| `config/symbols.txt` | KSE-100 ke ilawa extra companies |
| `config/alerts.txt` | Telegram price alerts (e.g. `LUCK > 800`) |
| `.nojekyll` | GitHub Pages ke liye (khali file) |

## Setup (Android phone se)

1. **Repo banayein:** GitHub par `+` → New repository → naam `psx-guardian` → **Public** → "Add a README" tick → Create.
2. **index.html:** repo mein *Add file → Upload files* → `index.html` select → *Commit changes*.
3. **.nojekyll:** *Add file → Create new file* → naam `.nojekyll` → andar sirf `x` likh dein → Commit.
4. **config:** *Create new file* → naam `config/symbols.txt` → zip wali file ka text paste → Commit.
5. **scripts folder:** *Create new file* → naam `scripts/keep.txt` → andar `x` → Commit. Phir `scripts` folder kholein → *Add file → Upload files* → paanchon `.py` files (psx_fetch, analysis, news, notify, run) select → Commit. `config/alerts.txt` bhi step 4 ki tarah bana lein.
6. **Workflow:** *Create new file* → naam bilkul ye likhein: `.github/workflows/update.yml` → zip wali `update.yml` ka poora text paste → Commit.
7. **Permission:** Settings → Actions → General → neeche *Workflow permissions* → **Read and write permissions** → Save.
8. **Pages:** Settings → Pages → Source: *Deploy from a branch* → Branch: `main`, folder `/ (root)` → Save.
9. **Pehla data:** Actions tab → (agar poochay to "I understand… enable") → **Update PSX data** → *Run workflow* → mode `daily` → Run. 5–15 minute lagenge.
10. **App kholein:** `https://<aap-ka-username>.github.io/psx-guardian/`. Phone par Chrome menu → *Add to Home screen* se app ki tarah icon ban jata hai.

## Telegram alerts (optional, phone notification ke liye)

1. Telegram mein **@BotFather** → `/newbot` → naam dein → jo **token** mile copy karein.
2. Apne naye bot ko khol kar **Start** dabayein. Phir **@userinfobot** ko message karein, wo aap ka **chat id** (number) batayega.
3. GitHub repo → Settings → Secrets and variables → Actions → *New repository secret*:
   `TELEGRAM_BOT_TOKEN` = token, `TELEGRAM_CHAT_ID` = chat id.
4. Ab aap ko milega: roz shaam daily summary (weekly BUY setups, payouts, board meetings, company news, track record), aur market ke dauran naye strong intraday signals aur `config/alerts.txt` wale price alerts.

## Update kab hota hai

- **Intraday:** Mon–Fri, market time mein har ~30 minute. GitHub ka schedule kabhi kabhi 5–20 min late hota hai.
- **Daily (full analysis):** roz 4:40 PM PKT.
- **Khud se:** Actions → Update PSX data → Run workflow.

## Agar kuch kaam na kare

- Actions mein run **laal (fail)** ho: us run ko khol kar error ka screenshot Claude ko bhejein.
- App mein neeche "data warnings" likha ho: kuch companies ka data PSX se nahi aaya. Run khol kar log dekhein.
- PSX apni website badal de to koi parser toot sakta hai. Wo hissa khali dikhega lekin baqi app chalti rahegi.

## Signals kitne sahi hain?

Signals tab → **🎯 Record**:
- **Backtest:** wahi weekly qawaid pichle ~5 saal ki prices par chala kar win rate, average return aur profit factor.
- **Live record:** app jo signal deti hai wo roz record hota hai aur baad mein check hota hai ke target laga ya stop. Ye kuch hafton mein bharta hai.
- Har stock ke page par us stock ka apna backtest bhi hai.

## Zaroori baatein

- Signals aur fair value qawaid (rules) par mabni andaze hain, investment advice nahi. Har signal ke saath "kyun" likha hai, khud parkhein, aur stop-loss lazmi lagayein.
- PSX ka data sirf personal use ke liye hai. App ka link public na phailayein aur commercial istemal na karein.
- Portfolio aur watchlist sirf aap ke phone ke browser mein save hoti hain. Portfolio page se backup download karte rahein.
