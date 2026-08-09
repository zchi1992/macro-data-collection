# Tier 1 Source Matrix

核验日期：2026-07-30。`verified` 表示官方端点和响应 schema 已核验，不等于允许将数据公开
再分发；本平台的预期用途是内部缓存和跨内部项目只读。`credential_required` 表示技术路径已
核验但运行需要账户。`pending` 不会进入生产默认读取视图。

## Provider profiles

| Provider | Official documentation | Frequency / expected availability | Auth / rate limit | Cost | License / revisions |
|---|---|---|---|---|---|
| `us_treasury` | [Daily Interest Rate XML Feed](https://home.treasury.gov/treasury-daily-interest-rate-xml-feed) | Business-day curve; normally after Treasury publication | None; no formal quota published, requests are serialized | Free | U.S. government source; retain attribution and recheck reuse terms. Feed may revise prior values; platform snapshots changes. |
| `ny_fed` | [Markets Data APIs](https://markets.newyorkfed.org/static/docs/markets-api.html), [SOFR](https://www.newyorkfed.org/markets/reference-rates/sofr) | Business day, approximately 08:00 ET | None; serialized requests | Free | Reference-rate disclaimers and indemnification terms apply. API exposes revision indicator. |
| `fred` | [Series observations](https://fred.stlouisfed.org/docs/api/fred/series_observations.html) | Source dependent | API key; documented endpoint limits, one request at a time in V1 | Free | Underlying series-specific copyrights apply. ALFRED realtime periods/vintage dates preserve revisions. |
| `ecb` | [ECB SDMX API](https://data.ecb.europa.eu/help/api/overview) | Dataset dependent; daily EXR generally business day | None; serialized requests | Free | ECB attribution/reuse policy and dataset metadata apply. No false vintage claims when revision history is absent. |
| `coinbase` | [Exchange candles](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-candles) | 24/7; V1 closes UTC daily bars after 00:15 | Public endpoint; maximum 300 candles/request, serialized | Free | Venue-specific data, not a consolidated market. Historical candles may be incomplete where no ticks exist. |
| `coingecko` | [API](https://www.coingecko.com/en/api) | Plan dependent | Demo/API key and plan quotas | Free/paid tiers | Backup disabled until the selected plan explicitly permits intended caching and internal redistribution. |
| `yahoo_candidate` | No supported public market-data API contract identified | N/A | Unofficial access | N/A | Not approved for production. Never treated as an official index or exchange source. |
| `tushare_candidate` | [Tushare](https://tushare.pro/document/2) | Endpoint and points dependent | Token and point quota | Free/paid tiers | Disabled pending account, quota, semantics and redistribution review. |

## Per-series decisions

Fields not repeated below inherit authentication, rate limit, cost, licence and revision behavior from the
provider profile. History is verified endpoint capability, not a promise that every observation exists.

### Equity indices

| canonical_id | Primary / symbol | Semantics | History / update | Status | Known limitations / backup |
|---|---|---|---|---|---|
| `EQ_US_SP500` | FRED `SP500` | Published S&P 500 daily close series | Provider-available history / daily | `credential_required` | Close-only, not OHLC; source notes and history restrictions apply. Licensed market vendor required for production OHLC. |
| `EQ_US_NASDAQ100` | None | True index level required | N/A | `pending` | No approved free official API; ETF proxy prohibited. |
| `EQ_US_RUSSELL2000` | None | True index level required | N/A | `pending` | No approved free official API; ETF proxy prohibited. |
| `EQ_CN_CSI300` | Tushare candidate | True CSI 300 index | Pending | `pending` | Credential, points and redistribution review required. |
| `EQ_CN_SSE_COMP` | Tushare candidate | True SSE Composite index | Pending | `pending` | Credential, points and redistribution review required. |
| `EQ_HK_HSI` | None | True Hang Seng Index | N/A | `pending` | Index licensing review required. |
| `EQ_HK_HSTECH` | None | True Hang Seng TECH Index | N/A | `pending` | Index licensing review required. |
| `EQ_EU_STOXX600` | None | True STOXX Europe 600 | N/A | `pending` | STOXX data licensing required. |
| `EQ_GB_FTSE100` | None | True FTSE 100 | N/A | `pending` | FTSE Russell data licensing required. |
| `EQ_DE_DAX` | None | True DAX performance index | N/A | `pending` | Deutsche Börse licensing and exact performance/price index semantics required. |
| `EQ_FR_CAC40` | None | True CAC 40 | N/A | `pending` | Euronext licensing review required. |
| `EQ_JP_NIKKEI225` | None | True Nikkei 225 | N/A | `pending` | Nikkei licensing review required. |
| `EQ_KR_KOSPI` | None | True KOSPI | N/A | `pending` | KRX licensing review required. |
| `EQ_IN_NIFTY50` | None | True Nifty 50 | N/A | `pending` | NSE licensing review required. |
| `EQ_TW_TAIEX` | None | True TAIEX | N/A | `pending` | TWSE API and redistribution review required. |
| `EQ_SG_STI` | None | True Straits Times Index | N/A | `pending` | SGX/index-owner licensing review required. |
| `EQ_BR_BOVESPA` | None | True Bovespa | N/A | `pending` | B3 API and redistribution review required. |
| `EQ_AU_ASX200` | None | True S&P/ASX 200 | N/A | `pending` | S&P/ASX licensing review required. |

### Rates and credit

| canonical_id | Primary / symbol | Semantics | History / update | Status | Known limitations / backup |
|---|---|---|---|---|---|
| `RATE_US_TSY_3M` | Treasury `BC_3MONTH` | Daily par yield curve rate, percent | Full feed / business day | `verified` | Not a traded security price; FRED can cross-check. |
| `RATE_US_TSY_2Y` | Treasury `BC_2YEAR` | Daily par yield curve rate, percent | Full feed / business day | `verified` | Same. |
| `RATE_US_TSY_5Y` | Treasury `BC_5YEAR` | Daily par yield curve rate, percent | Full feed / business day | `verified` | Same. |
| `RATE_US_TSY_10Y` | Treasury `BC_10YEAR` | Daily par yield curve rate, percent | Full feed / business day | `verified` | Same. |
| `RATE_US_TSY_30Y` | Treasury `BC_30YEAR` | Daily par yield curve rate, percent | Full feed / business day | `verified` | Historical discontinuities in publication must remain missing. |
| `RATE_CN_GB_2Y` | None | On-the-run/official government yield required | N/A | `pending` | CCDC/ChinaBond or licensed vendor semantics and rights required; ETF/futures proxy prohibited. |
| `RATE_CN_GB_5Y` | None | Same | N/A | `pending` | Same. |
| `RATE_CN_GB_10Y` | None | Same | N/A | `pending` | Same. |
| `RATE_CN_GB_30Y` | None | Same | N/A | `pending` | Same. |
| `RATE_DE_GB_2Y` | ECB/national source candidate | German government benchmark yield | Pending series-key validation | `pending` | Exact maturity/benchmark construction must be verified. |
| `RATE_DE_GB_10Y` | ECB/national source candidate | German government benchmark yield | Pending series-key validation | `pending` | Exact benchmark construction must be verified. |
| `RATE_GB_GILT_10Y` | Bank of England candidate | U.K. nominal spot/benchmark yield | Pending | `pending` | Must choose and document spot curve versus benchmark close. |
| `RATE_JP_JGB_10Y` | MOF/BOJ candidate | Japan government benchmark yield | Pending | `pending` | Official endpoint and release semantics pending. |
| `RATE_AU_GB_10Y` | RBA candidate | Australia government benchmark yield | Pending | `pending` | RBA table series key pending. |
| `RATE_US_SOFR` | NY Fed event `525` | Official SOFR, percent | 2018 onward plus official history / 08:00 ET | `verified` | Revised flag retained; FRED `SOFR` backup. |
| `CREDIT_US_IG_OAS` | FRED `BAMLC0A0CM` | ICE BofA U.S. Corporate OAS, percent | Provider available / daily | `credential_required` | ICE copyright/source notes apply; do not interpret as bps in storage. |
| `CREDIT_US_HY_OAS` | FRED `BAMLH0A0HYM2` | ICE BofA U.S. High Yield OAS, percent | Provider available / daily | `credential_required` | Same. |

### FX

| canonical_id | Primary / symbol | Semantics | History / update | Status | Known limitations / backup |
|---|---|---|---|---|---|
| `FX_DXY` | None | Licensed ICE U.S. Dollar Index required | N/A | `pending` | A trade-weighted Fed index is not an equivalent substitute. |
| `FX_EURUSD` | ECB `EXR/D.USD.EUR.SP00.A` | USD per EUR reference rate | Provider available / business day | `verified` | ECB reference rate, not executable market close; FRED `DEXUSEU` backup. |
| `FX_USDJPY` | ECB candidate | JPY per USD | Pending transform verification | `pending` | Source orientation must be validated before mapping. |
| `FX_GBPUSD` | ECB candidate | USD per GBP | Pending transform verification | `pending` | Same. |
| `FX_USDCHF` | ECB candidate | CHF per USD | Pending transform verification | `pending` | Same. |
| `FX_USDCAD` | ECB candidate | CAD per USD | Pending transform verification | `pending` | Same. |
| `FX_AUDUSD` | ECB candidate | USD per AUD | Pending transform verification | `pending` | Same. |
| `FX_NZDUSD` | ECB candidate | USD per NZD | Pending transform verification | `pending` | Same. |
| `FX_USDCNY` | ECB/PBOC candidate | Onshore CNY per USD | Pending | `pending` | Must not mix fixing, reference rate and market close. |
| `FX_USDCNH` | Licensed market source required | Offshore CNH per USD | N/A | `pending` | CNY is not a substitute. |

### Commodities

| canonical_id | Primary / symbol | Semantics | History / update | Status | Known limitations / backup |
|---|---|---|---|---|---|
| `CMD_GOLD` | None | Spot or explicitly constructed continuous future | N/A | `pending` | Exact venue, currency, unit and roll method required. |
| `CMD_SILVER` | None | Same | N/A | `pending` | Same. |
| `CMD_COPPER` | None | Continuous future | N/A | `pending` | Exchange redistribution and roll method required. |
| `CMD_ALUMINUM` | None | LME spot/continuous contract | N/A | `pending` | LME licensing required. |
| `CMD_WTI` | FRED `DCOILWTICO` | EIA WTI Cushing spot, USD/barrel | Provider available / business day | `credential_required` | Spot only; never splice with front/continuous futures. |
| `CMD_BRENT` | None | Continuous future | N/A | `pending` | Spot and futures are not interchangeable. |
| `CMD_NATGAS` | None | Continuous future | N/A | `pending` | Contract and roll metadata required. |
| `CMD_CORN` | None | Continuous future | N/A | `pending` | CME redistribution and roll metadata required. |
| `CMD_WHEAT` | None | Continuous future | N/A | `pending` | Same. |
| `CMD_SOYBEAN` | None | Continuous future | N/A | `pending` | Same. |
| `CMD_IRON_ORE` | None | Explicit spot index or futures contract | N/A | `pending` | Benchmark and exchange licensing required. |

### Crypto

| canonical_id | Primary / symbol | Semantics | History / update | Status | Known limitations / backup |
|---|---|---|---|---|---|
| `CRYPTO_BTCUSD` | Coinbase `BTC-USD` | Coinbase Exchange UTC daily OHLCV | Up to provider retention, 300 candles/request / 24×7 | `verified` | Venue-specific; missing candles are not synthesized. CoinGecko disabled backup. |
| `CRYPTO_ETHUSD` | Coinbase `ETH-USD` | Coinbase Exchange UTC daily OHLCV | Same | `verified` | Same. |

## Gate summary

- `verified` without credentials: 9 mappings (five Treasury tenors, NY Fed SOFR, ECB EUR/USD,
  Coinbase BTC/USD and ETH/USD).
- `credential_required`: FRED S&P 500 close, IG/HY OAS and WTI spot; FRED SOFR/EURUSD are backups.
- Remaining Tier 1 instruments are registered but not silently collected until their semantics and internal
  caching/reading rights are verified.

