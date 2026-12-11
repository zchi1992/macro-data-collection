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

### Standard dataset admission

Endpoint verification and permission to cache a specific source are tracked above and in the
per-series tables. A contract mapping also requires an identified grain, unit, time basis and
representative response. The registry records each admitted contract ID and version in
`transform_json`. Fixture values exercise the transformation and do not grant redistribution rights.

| Topic and record family | One row and sample in `tests/fixtures/` | Cadence, volume and revisions | Standard dataset decision |
|---|---|---|---|
| FX reference rate, scalar | One EXR series key on one published date. `ecb_exr.csv` supplies key, frequency, currencies and reference-rate type independently of its value. | One observation per business day. Keep changed captures. | `series_observations/v1`. On July 1 the numerator is USD, denominator EUR, and value 1.1750. Reject a mismatched key, currency, frequency or unit. |
| Overnight funding, scalar | NY Fed SOFR effective date and percentRate. `ny_fed_rates.json` also contains EFFR, which belongs to another measure. | One value per business day plus occasional corrections. Keep revision indicator and first capture. | Reuse `series_observations/v1` with unit percent. |
| Credit, funding and oil spot, scalar | One FRED series ID and observation date per value. `fred_observations.json` exercises a missing measure and two ALFRED vintage dates. | Generally daily, including source-specific revisions. Limit lookback to configured windows. | Reuse `series_observations/v1` with registered units and provider-specific vintages. DEXUSEU is a New York noon buying rate. Its fallback mapping needs a separate methodology review before standard publication as EUR/USD. |
| Equity index level, scalar | The SP500 daily published close. `fred_index_close.json` is a synthetic example of the FRED close-only response shape. | At most one daily close, with provider history and licensing limits. | Reuse `series_observations/v1`; store index points and the published price-index basis. Adjusted value stays null. Review a source with additional price series before extending this mapping. |
| U.S. par yields, curve points | `treasury_yield_curve.xml` gives one dated value for BC_10YEAR. A registered tenor is a series within US_TREASURY_PAR. | Up to five registered points per business day. Historical tenors can be absent. Retain corrections. | Reuse `series_observations/v1` because each series maps to exactly one curve and tenor. Store both dimensions in the row. July 1 has 4.25 percent at 10Y and no 2Y fact. |
| Crypto spot, interval market data | `coinbase_candles.json` returns a bucket per product and venue with epoch start, low, high, open, close and base-asset volume. | At most one daily bucket per product in this mapping. Limited overlap captures rare changes. Empty buckets may be absent. | Separate `market_bars/v1`. BTC-USD and ETH-USD share interval, price and volume semantics. The first test bucket opens at 102, closes at 108 and trades 1234.5 base units. |
| Wind manual export, content-dependent | Synthetic EURUSD.FX example only. A real export needs its field definitions, pricing source, observation calendar, sample and data-use authorization. | Export-specific coverage and revisions. | Open for actual exports. The synthetic scalar mapping is manual-only; enable a private import only after checking the actual export and rights. |

### Candidates requiring evidence

| Family | Candidate grain and evidence needed |
|---|---|
| Master data and terms | One identified listing or contract over its effective interval. Obtain authoritative identity, effective dates, expiry and multiplier definitions. |
| Relationships and membership | One classification or index-to-member link over an effective period. Establish full-snapshot versus delta coverage and weighting rules before deriving exits. |
| Scalar observations | Sector index levels can share the scalar contract after confirming price versus total return, index identity, currency, calendar, units and revision basis. |
| Interval market data | Equity OHLC and each supplied adjusted series require samples, adjustment conventions, trading session boundaries and rights. |
| Curves and cross sections | Additional curve definitions require documented methodology, coordinate identity and missing-point conventions. |
| Disclosed facts | One entity, measure and reporting instant or period. Establish units, disclosure availability, restatement identity and authorization. |

Tick trades, quotes and state-change/event feeds remain on the roadmap. Their schemas and
partition policies await source samples.

Fields not repeated below inherit authentication, rate limit, cost, licence and revision behavior from the
provider profile. History is verified endpoint capability, not a promise that every observation exists.

### Equity indices

| canonical_id | Primary / symbol | Semantics | History / update | Status | Known limitations / backup |
|---|---|---|---|---|---|
| `EQ_US_SP500` | FRED `SP500` | Published S&P 500 daily close series | Provider-available history / daily | `verified` | Close-only, not OHLC; source notes and history restrictions apply. Licensed market vendor required for production OHLC. |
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
| `CREDIT_US_IG_OAS` | FRED `BAMLC0A0CM` | ICE BofA U.S. Corporate OAS, percent | Provider available / daily | `verified` | ICE copyright/source notes apply; do not interpret as bps in storage. |
| `CREDIT_US_HY_OAS` | FRED `BAMLH0A0HYM2` | ICE BofA U.S. High Yield OAS, percent | Provider available / daily | `verified` | Same. |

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
| `CMD_WTI` | FRED `DCOILWTICO` | EIA WTI Cushing spot, USD/barrel | Provider available / business day | `verified` | Spot only; never splice with front/continuous futures. |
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
- FRED API Key 已配置；FRED S&P 500、IG/HY OAS 和 WTI spot 已升级为 `verified`，可进入回填。
- Remaining Tier 1 instruments are registered but not silently collected until their semantics and internal
  caching/reading rights are verified.
