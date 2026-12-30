# RMS Controller

One Streamlit workspace for the RMS / Moody's Intelligent Risk Platform jobs that were run from Excel macros and Python scripts.

| Group | Screen | What it does |
|---|---|---|
| Data | Geocoder | Address -> coordinates (or the reverse) with a precision-coloured map. |
|  | Hazards | **30 Location Intelligence layers** for the US, Canada and the Caribbean: hazards, risk scores and loss costs. Quick picks, any layer by name, and a request count before anything is sent. |
|  | Import | Drop the LOC + ACC CSVs; creates the EDM, imports, verifies counts, optional geocode / hazard, import report. |
|  | EDMs and analyses | Searchable lists, newest created first, downloads in your macro / script layouts. |
|  | Bulk delete | Analyses or EDMs by name and / or ID, with protection, typed confirmation and read-back. |
|  | SQL | Run a read-only query on a **SQL Server** database with Windows sign-in, save it for next time, and download the result (Excel, CSV). |
| Run | Running Analysis | **Start the perils for an EDM or portfolio in RMS**, with the EDM's treaties, and group them afterwards if you want. See below. |
| Losses | Losses | One choice of analyses, ten views. **AAL by location**: address, TIV and an AAL column per peril and perspective (join on Location ID or Location Number; optional map). **Hexagon map**: AAL, TIV and loss rate on Uber H3 hexagons, and accumulation within a radius. **AAL by policy / account**: policy number(s), blanket premium, TIV and AAL per account number. **PML by account**: what each account adds to the portfolio's loss at **any return period you type**. **TVaR by policy**: the same for the average loss beyond it, per policy. **Dynamic layer**: type any layer (`15m xs 10m`) and get one account's losses to it. **EP by state**, **Rate adequacy**, **Data quality** and **Change**: see below. |
|  | Results | EP curves, statistics, RDS events and top 10 locations by perspective. |
|  | Exposure report | One **analysis ID or EDM** in, a three-page report out: TIV, locations, accounts, premium, AAL, EP by peril, states, construction, occupancy, largest accounts and locations. HTML (print to PDF) and Excel. |
| Files | PLT, ELT, Remetica | The logic of `Get PLT.py`, plus the optional ELT, AAL and settings. |
|  | Saved files | Everything saved with "Save a copy on the server". |

## Running Analysis
Choose an EDM, choose the whole EDM or some portfolios, press **Work out the plan**, check the table of ticks, then **Run**.
* **Perils are ticked for you** from the EDM's policies (what each policy covers). If the policies say nothing, the perils of earlier analyses in that EDM are used. Unreadable policy values are shown, never ignored.
* **What runs:** terrorism, wildfire, winterstorm, hurricane (wind + surge), flood and tornado / severe convective storm on the main portfolios; **earthquake as fire-following only (EQFF) on the `_FF` portfolios**; **storm surge only (SS) on the `_SS` portfolios** - exactly as your AnalysisSettings.xlsx shows.
* **Settings** come from that workbook: model profile per run, output profile 1044, USD (scheme RMS, as-of 2024-04-03, vintage RL24), event rate scheme 0 on the DLM runs. They are in one small table you can change. The four global analysis settings are RMS's documented defaults (they are not in the workbook) and go with the DLM runs only.
* **Treaties:** every valid treaty in the EDM is applied to every analysis (tick box, on by default).
* **Group (option, off by default):** when the analyses are done they are grouped into an All Perils analysis, per layer (a layer's `_FF` and `_SS` portfolios join its group) or per portfolio. Named `<EDM>: PORTFOLIO: <layer>`, like your existing groups.
* **Safe by design:** nothing is sent until you tick the confirmation. A run is saved after every step, so you can close the page and reopen it under "Earlier runs". An analysis RMS accepted is never started a second time, and a refused one can be retried on its own. Analyses that already exist are left unticked.
* The analyses it starts are found again by the job id RMS stamps on them, and their IDs are listed ready to paste into Losses, Results, or PLT, ELT, Remetica.
* Optional Vars: `GROUPING_API_KEY` and `GROUPING_RESOURCE_GROUP_ID` (otherwise the Risk Data key is offered to the Grouping API).

## Location Intelligence layers (Hazards)
Tick layers in the table, or use **Quick pick** (all risk scores, all loss costs, one peril, all Canada, ...). Every layer is one call, `POST /li/<layer>/<version>`.
* **Layers**: earthquake, windstorm / hurricane, severe convective storm, winterstorm and wildfire (US risk score + loss cost each), the US wildfire supplemental hazard, flood (depth, FEMA zone, flood score), building attributes (ESDB), CRESTA, the Canada set (MMI, wildfire hazard, and earthquake / convective storm / winterstorm risk score + loss cost), and the Caribbean earthquake and windstorm risk score + loss cost.
* **Any other layer**: type its code (for example `us_ws_loss_cost/25.0`) under "Another layer". The type (hazard / risk score / loss cost) is read from the name.
* **Every field RMS returns is kept** as a column called `<layer>.<field>`, with the warnings in `<layer>_warnings` and a `<layer>_status` column. A row a layer does not cover (a Canadian layer for a Texas address) is marked SKIPPED and never sent.
* **Try the first N rows** before running a whole list; the request count shows duplicates and skipped rows removed.
* Risk score and loss cost layers use construction, occupancy, year built, stories and the building / contents / BI values if you map those columns (otherwise RMS applies its defaults).

## Look and speed
* **Menu:** one row in four groups, Data, Run, Losses and Files. The groups are `MENU` in `rmsc/ui/style.py`; a new screen is one line there.
* **Results:** one line of notes at most above a table. The rest, the match to RMS and the log are on its **Checks** tab. Real problems still show as a warning.
* **Look:** one stylesheet, `rmsc/ui/style.py`: colours and shapes at the top, movement at the bottom. Movement is off for anyone whose computer asks for reduced motion.
* **Several analyses are read at the same time** (three at once), and share what they read: an EDM's accounts, policies and locations are read once per press of a button. Connections stay open between clicks; API keys go with each request, never with the connection.
* **Excel files** of big tables are written about nine times faster. A character Excel cannot hold (one in an address, say) no longer stops a download.

## SQL
Type or paste a query, **Run query**, and download the result. **Test connection** says which server, database and account answered.
* **Sign-in:** Windows sign-in, no password. On Posit Connect it is the service account IT gives the content; on a Windows computer it is your own login.
* **It only reads:** one `SELECT` (or `WITH ... SELECT`) at a time. Anything that changes data is refused before it is sent, and every run ends with a rollback. Give the account read rights only: that is the real protection. Everyone who can open the app can query with it.
* **Once, on Posit Connect:** the content must be set up for Kerberos (its name in small letters with hyphens only), and its service account needs read access to the database.
* **Vars tab:** `SQL_SERVER` (the full name, with the domain) and `SQL_DATABASE`; optional `SQL_DRIVER` (normally `SQLServer`, Posit's own, or the newest Microsoft driver on Windows). Without them the last connection that worked is used.
* **Saved queries** are kept in the app's save folder for everyone who uses the app, not in this repository.
* **Limits:** 100,000 rows and 5 minutes unless changed (at most 1,000,000 rows and 30 minutes). A result that was cut short says so.

## Dynamic layer (Losses)
Read one account's **ground-up losses event by event** once, then type the **limit, attachment and line size** (100% unless you change it). The app applies them itself, so a change needs no new RMS run.
* **Amounts are typed:** `10M`, `250K`, `1.5bn` or `10,000,000`. The box then shows the full number. A small number without a letter (`15`) is asked about, not guessed at.
* **Optional:** an annual limit, the premium, and more layers to compare, one per line: `15m xs 10m`, `25m primary`, `7.5m po 15m xs 10m`, plus any of `40%` (your line), `ded 2.5m` (per event, whole account), `agg 15m` (most it pays in a year) and `prem 400k` (for your line). A number without a unit means millions. The table repeats each layer as it was understood.
* **What you get:** average loss, loss ratio or rate on line, how often the layer is hit and used up, **EP curves** (the account before and after terms, and the loss to your line), the split by peril, and the events that cost most.
* **DLM** uses each event's whole loss distribution, not just its mean, because an event that averages 9m still reaches a 10m excess some of the time. **HD** uses the simulated losses as they are.
* **Fire following and storm surge** are added to their earthquake or windstorm event by event before the layer. Other perils are layered on their own, then put together as **All perils**: average losses add up, and the EP curve is that of independent perils. There is no total when one peril was picked twice.
* **Deductibles and sublimits, per peril and per event:** a **site deductible** (% of each site's TIV), a **minimum** (or a flat deductible when there is no %), and a **sublimit** for all sites or only chosen states. Order: site deductible, minimum, sublimit, layer. The average loss without them is on the Losses tab.
* **Exact or estimate:** a % per site needs each event's loss by site. If RMS saved event losses **by location** the result is exact. If not, each event is placed on one cluster of nearby sites and shared out by their average losses, and the screen says it is an **estimate**. In tests it was mostly within 15% of the exact answer, but up to 30% too low when one building takes most of the damage. Flat deductibles, whole-peril sublimits and one-site accounts are always exact.
* **Not included** (one line on the screen, in full on the Checks tab and in the Excel file): terms you did not type, yearly sublimits, maximum deductibles, waiting periods, flood-zone or county sublimits, reinsurance, perils you did not pick, expenses and non-cat losses.
* **Needs** an analysis run with an output profile that saves event losses by policy or account (as for PML by account). The event losses are checked against RMS's own location AAL for the account.

## AAL by location: the join (Losses)
* **Location ID** (default): RMS's own ID.
* **Location Number**: the number from your location file. Use it when the analyses were run on a copy of the EDM (so the Location IDs differ), or to line up analyses from different EDMs in one table. A Location Number is only unique inside one account, so a number used more than once is never guessed at: those rows are kept apart and counted in the log.

## AAL by policy / account (Losses)
The location AAL added up by account, with the account number, policy number(s) and blanket premium (`blanketPremium`, your BLANPREAMT) read from the EDM.
* **Premium over perils:** RMS holds one policy record per peril. The premium is added up if it is split by peril and counted once if the full amount is repeated on each. "Automatic" compares the amounts and says which it used. Layers of one peril are always added.
* **Left blank, never guessed:** when the policy list cannot be read in full, or an account's policies are in several currencies.
* **Several policy numbers on one account** are listed on its one row: location AAL cannot be split between policies. The Policies sheet has every record with its own premium.
* **Same account number under several RMS Account IDs** (FF / SS portfolios, a copied EDM): one row, unless two of them have a loss in the same column.
* **Portfolio name and ID** are optional columns (tick box, off by default); they do not change the rows.
* **What can I get by policy?** checks whether the picked analyses hold statistics, PML curves and event losses by policy, account or location (this depends on the output profile they were run with), and says what could be built: standalone PML, TVaR, contribution to the 250.
* Policies come from the standard `/policies` list; HD step policies are a separate RMS list and are not read.

## PML by account (Losses)
Finds the events or simulated years that make up the portfolio's 1-in-250 (or any return period from 2 to 10,000 years), then each account's loss in exactly those. The shares add up to the portfolio's figure; standalone PMLs do not.
* **Needs event losses by account or policy**, which only exist if the analysis's output profile saved them. If not, the screen says so.
* **Contribution to 1-in-250** uses a band around it (the 200 to 333 year losses for 250), because one event alone would be a lottery. **Contribution to TVaR** uses everything beyond it.
* **HD** uses the PLT (OEP or AEP). **DLM** uses the ELT with secondary uncertainty (OEP only); each event's tail loss is shared by mean loss, which is an approximation.
* **Checked** against RMS's own EP curve, with a warning beyond 2% (5% when the return period lies between two points of that curve). The part of the 1-in-250 the accounts read do not explain is shown.
* GU and GR only, one peril at a time.

## TVaR by policy (Losses)
One row per policy record: its **contribution to the portfolio's TVaR** (these add up), its **own TVaR** (standalone; these do not), the diversification between the two, AAL, premium and limit. Built and checked like PML by account.
* Where RMS holds event losses only by account, the account has one row with its policy numbers. A loss is never split by premium or limit.
* The premium is the policy record's own. If the full premium is repeated on every peril, the "% of premium" is too low for each peril.

## EP by state, rate adequacy, data quality, change (Losses)
* **EP by state** reads RMS's "portfolio by state" curves (Risk Modeler exposure type 7962). They exist only if the output profile includes the **Admin1** output level for EP. AAL and TIV by state come from the locations and are always shown. State PMLs do not add up.
* **Rate adequacy**: technical premium = AAL x (1 + volatility load) / (1 - expenses - other losses - margin). The loads on the screen are examples; set your own. It warns when the accounts have policies for a peril that was not picked.
* **Data quality**: the share of the AAL on a coarse geocode (postcode or worse) or unknown construction, occupancy, year built or stories, and the locations to fix first.
* **Change**: AAL before, lost accounts, new accounts, exposure (TIV), risk and rate, AAL after. The steps add up. It warns when the model version, model profile or currency differs between the two sides.

## Exposure report
* Covers one portfolio. An EDM can hold the same accounts again in `_FF` / `_SS` portfolios, so the whole EDM is not added up. If RMS does not list a portfolio's accounts, the ones with a loss are used and the Notes say so.
* From an analysis ID it adds the newest analysis of each other peril on the same portfolio (tick box). AAL is added over perils; PMLs are not.
* **95% range** (HD): the noise from a limited number of simulated years. It does not cover errors in the data or the model.

## Hexagon map and accumulation (Losses)
Taken from the EDW exposure dashboard in rms-cleansing: the same H3 sizes and the same circle rule, so hexagon ids can be joined between the two. Needs the `h3` package (in requirements.txt). Shows the locations that have an AAL row in the picked analyses.

## API keys
Order used for each key: environment variable (Posit Connect Vars tab: `LI_API_KEY`, `RISKDATA_API_KEY`) -> your saved key -> a box to type it in. **Save these keys on this server** remembers them for you; **Forget this key** removes them. Saved keys are encrypted (Fernet), one file per Posit Connect user; set `RC_KEYS_SECRET` for stronger protection. Keys are never written to logs, exports or saved results.

## Speed
Big lists are read as parallel pages; the analyses list is held between visits and "Check for new" reads only what is newer; an EDM's locations are kept for 10 minutes (per key); tables send at most 5,000 rows to the browser.

## Deploy (Posit Connect, Python 3.11.9)
1. **Deploy the folder that contains `manifest.json` and `requirements.txt` directly** - they must be at the top level of what you upload or push. Run `python tools/check_deploy.py` there first.
2. Vars tab: `LI_API_KEY`, `RISKDATA_API_KEY` (or save them in the app); for the SQL screen `SQL_SERVER`, `SQL_DATABASE`; optional `RC_KEYS_SECRET`, `RMS_HOST`, `RMS_RESOURCE_GROUP_ID`, `RC_SAVE_DIR`, `RC_VERIFY_SSL`.
3. If you change a file, run `python tools/make_manifest.py`.

## Status of testing
Tests run against a **fake RMS** (`tests/`) on pandas 2 and pandas 3: they show the code behaves as designed for the response shapes it expects, not that the live service behaves that way. The layer request shapes follow the RMS developer documentation; the field names in loss cost responses come from RMS at run time. The Running Analysis requests follow the Risk Modeler "Analyze portfolio" and Platform "Create grouping job" documentation; the settings were checked row by row against AnalysisSettings.xlsx (`tests/test_run.py`). Starting an analysis in RMS has not been run against your tenant.

## Development
```
pip install -r requirements.txt pytest
python -m pytest tests -q
python tools/py311_check.py     # catches Python 3.12-only f-string syntax that fails on 3.11
```
