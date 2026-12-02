# Narrativ educational dataset

Data on Indian listed companies (NSE and BSE main board), collected from the exchanges' public pages and the companies'
own filings, for **education and personal, non-commercial study only**. Not for commercial use. Not investment advice.

## What's here

| Path | What | Source |
|---|---|---|
| `data/financials/` | Quarterly results per company (revenue, costs, profit, balance sheet), one file per stock | Company XBRL filings on NSE |
| `data/shareholding.json` | Shareholding pattern (promoter, institutions, public) | NSE |
| `data/classification.json` | Industry classification (macro sector, sector, industry, basic industry) | BSE |
| `data/bse_codes.json`, `data/bse_results.json` | BSE scrip codes and BSE results filings | BSE |
| `data/universe_exchange.json` | Listed stocks with ISIN and BSE code | NSE and BSE |
| `data/index_membership.json` | First date each stock was seen in its current index | NSE |
| `docs/data/holidays.json` | NSE trading holidays (equity segment) | NSE |

The files are refreshed by the jobs in this repo's Actions. Figures are copied as filed, with no warranty: check the
original filing before relying on any number.

## Terms of use

The data belongs to the exchanges and to the companies that filed it. This repo grants no licence to it. Using it here
does not change the terms of its sources, which you must follow:

- **NSE** ([Copyright](https://www.nseindia.com/static/nse-copyright),
  [Terms of Use](https://www.nseindia.com/static/nse-terms-of-use),
  [Website Policies](https://www.nseindia.com/static/website-policies)): NSE claims copyright in the content of its
  website and allows viewing, printing and downloading for "personal, non-commercial or educational purpose", unaltered
  and credited to the source.
- **BSE** ([Website policy](https://beta.bseindia.com/static/about/website_policy.html)): the site may be used "for
  lawful and permitted purposes by the Users for non-commercial purposes only".
- **Company filings:** the companies hold the rights in their own documents.

So:

- Use this data only for learning, teaching and personal study.
- Do not sell it, build a paid product on it, or redistribute it commercially. For commercial use, license the data
  from NSE, BSE or an authorised data vendor.
- Credit NSE, BSE and the companies when you quote it.
- The linked pages prevail over this summary.

## Not investment advice

Nothing here is a recommendation to buy, sell or hold any security.
