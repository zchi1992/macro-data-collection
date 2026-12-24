# Data Sources, Dataset Classification and Contract Mapping

Use [coverage](#data-coverage-and-availability) to find an instrument and its source.
Check [provider access and usage restrictions](#data-providers) before collecting or sharing data.
The [contract mappings](#dataset-to-contract-mapping) explain how the platform represents each record.

## Data Providers

The five API sources with verified instruments are U.S. Treasury, NY Fed, FRED, ECB and Coinbase.
Wind supports manual file imports only. The last three entries describe disabled sources.

### Access Requirements and Usage Restrictions

| Provider | Documentation or input | Availability and revisions | Access and limits | Cost | Usage restrictions |
|---|---|---|---|---|---|
| `us_treasury` | [Daily Interest Rate XML Feed](https://home.treasury.gov/treasury-daily-interest-rate-xml-feed) | Business days after publication. The platform keeps snapshots of revised values. | No credentials. Requests run serially. No published quota. | Free | Retain attribution and check U.S. Treasury reuse terms. |
| `ny_fed` | [Markets Data APIs](https://markets.newyorkfed.org/static/docs/markets-api.html), [SOFR](https://www.newyorkfed.org/markets/reference-rates/sofr) | Business days around 08:00 ET. The API flags revisions. | No credentials. Requests run serially. | Free | Reference-rate disclaimers and indemnification terms apply. |
| `fred` | [Series observations](https://fred.stlouisfed.org/docs/api/fred/series_observations.html) | Varies by series. ALFRED real-time periods and vintage dates identify revisions. | API key required even for verified series. V1 sends one request at a time within endpoint limits. | Free | Check the underlying publisher's copyright and usage terms for each series. |
| `ecb` | [ECB SDMX API](https://data.ecb.europa.eu/help/api/overview) | EXR usually updates on business days. Use first capture when revision history is unavailable. | No credentials. Requests run serially. | Free | Check ECB attribution and reuse rules and the dataset metadata. |
| `coinbase` | [Exchange candles](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-candles) | Trades 24/7. V1 closes UTC daily bars after 00:15. Intervals without trades may be missing. | Public endpoint. Up to 300 candles per request, sent serially. | Free | Check Coinbase terms for the intended use. Prices reflect this venue only. |
| `wind` | [Manual export mapping](../config/import_mappings/wind.yaml) | Depends on the export and its observation calendar. | Review the file's fields, price source and calendar against the mapping. | See agreement | Use only authorized exports. The synthetic example grants no storage or sharing rights. |
| `coingecko` | [API](https://www.coingecko.com/en/api) | Plan dependent | Demo/API key and plan quotas | Free/paid tiers | Backup disabled until the selected plan explicitly permits intended caching and internal redistribution. |
| `yahoo_candidate` | No supported public market-data API contract identified | N/A | Unofficial access | N/A | Unofficial source. Production use is disabled. |
| `tushare_candidate` | [Tushare](https://tushare.pro/document/2) | Endpoint and points dependent | Token and point quota | Free/paid tiers | Disabled pending account, quota, semantics and redistribution review. |

The platform uses data for internal caching and read-only access across internal projects.
Check the applicable provider and dataset terms before storing data in R2 or sharing it with
another project. Retain required attribution and source notices. Review public display and
redistribution rights separately. Free access, successful API calls and test fixtures do not
grant permission to redistribute data.

## Dataset Classification and Contract Mapping

### Classification Criteria

Start by describing what one row represents (its **grain**) and which fields identify that fact
(its **business key**). Identify the measures, units and dimensions, then check when the fact
applies, when it became available and how the source reports corrections.

| Record family | What one record describes | Example |
|---|---|---|
| Master data and terms | Attributes of an entity or instrument, with effective dates where needed | A company's legal identity or a bond's issue date and coupon terms |
| Relationships and membership | A link between two entities over an effective period | An index constituent and its weight |
| Scalar observations | One measure for a series and observation period | The ECB reference rate for USD per EUR |
| Interval market data | Activity for one instrument on one venue during a trading interval | A Coinbase daily candle |
| Curves and cross sections | One coordinate in a dated set of comparable values | The 10-year point on the U.S. Treasury par yield curve |
| Disclosed facts | A measure reported by an entity for a specified period or instant | Revenue for a reporting quarter |

These families classify records. The [coverage tables](#data-coverage-and-availability) group
instruments by business topic. For example, bond terms describe an instrument even if its
attributes rarely change, while a daily yield describes a measurement. The collection schedule
alone cannot distinguish them.

### Contract Selection Criteria

Compare a representative source response with the contract's data model, including its business
key, fields, types and nullability. Check quotation direction, units, calendars, adjustment basis,
availability timestamps, missing values and revision rules against the source definitions.

| Finding | Decision |
|---|---|
| A new instrument fits the model and follows the same rules | Register the instrument and reuse the contract. |
| Another provider reports the same measure on a compatible basis | Map the provider symbol to the existing instrument and record the contract ID and version. |
| A source corrects a value without changing its definition | Keep the contract version and append a data revision. An identical repeat preserves the first known availability. |
| A source adds an optional field | Test old files and readers before accepting a compatible extension. |
| The grain, key, unit or time meaning differs | Review whether a different mapping, contract version or separate dataset is required. |
| The sample or definitions cannot establish compatibility | Keep permitted raw evidence and block standard publication until the mapping is reviewed. |

See the [architecture guide](architecture.md#source-backed-dataset-admission) for the review
process and the [schema guide](database_schema.md#versioned-file-contracts) for business keys
and time conventions.

### Dataset-to-Contract Mapping

The [instrument registry](../config/instruments.yaml) identifies the provider's dataset and symbol.
For mapped records, `transform_json.contract_id` and `transform_json.contract_version` select
the internal contract. The two contracts in use are
[`series_observations/v1`](../config/contracts/series_observations/v1.yaml) and
[`market_bars/v1`](../config/contracts/market_bars/v1.yaml).

| Provider and source data | Record family | Target contract | Mapping rationale and sample |
|---|---|---|---|
| ECB EXR | Scalar observations | `series_observations/v1` | One business-day reference rate per currency pair. Check the [EXR key](../tests/fixtures/ecb_exr.csv), frequency and USD-per-EUR direction independently of the value. Keep corrections. |
| NY Fed SOFR | Scalar observations | `series_observations/v1` | One rate in percent per effective business date. Select SOFR from the [reference rates](../tests/fixtures/ny_fed_rates.json), exclude EFFR and retain the revision flag and first capture. |
| FRED SOFR, credit spreads and WTI spot | Scalar observations | `series_observations/v1` | One value per series and observation date in its registered unit. Preserve [missing values and ALFRED vintage dates](../tests/fixtures/fred_observations.json) and use each feed's configured lookback. |
| FRED S&P 500 | Scalar observations | `series_observations/v1` | The [synthetic close-only sample](../tests/fixtures/fred_index_close.json) supplies one daily price-index level in points. Leave adjusted values null. |
| U.S. Treasury par yields | Curves and cross sections | `series_observations/v1` | Each registered series identifies one curve and tenor. Keep both dimensions and corrections. The [yield curve](../tests/fixtures/treasury_yield_curve.xml) can supply up to five registered points per business day. Omit missing tenors. |
| Coinbase Exchange candles | Interval market data | `market_bars/v1` | One closed UTC daily interval per product and venue. [Candles](../tests/fixtures/coinbase_candles.json) contain open, high, low, close and volume in base units. Preserve gaps and check recent intervals for revisions. |

The [Wind import example](../config/import_mappings/wind.yaml) maps synthetic `EURUSD.FX` rows
to `series_observations/v1` for manual tests only. The supplied mapping has both authorization
and admission disabled. See [contract tests](../tests/unit/test_dataset_contracts.py) for checks
on source dimensions, missing values and corrections.

## Data Coverage and Availability

As of 2026-07-30, 13 of the 58 registered instruments had verified primary sources and 45
were pending. Nine of the 13 use public endpoints without credentials. The other four use FRED
and require an API key.

### Verification Status

Status refers to each instrument's primary source. Historical coverage describes what the
provider offers. Individual observations may be missing. A dash indicates that the provider,
symbol, coverage or schedule has yet to be confirmed.

| Status | Meaning |
|---|---|
| `verified` | The official endpoint and response structure have been checked. Credentials may still be required. |
| `credential_required` | The access method has been checked and requires an account or credential to run. |
| `pending` | Source identity, meaning, access or rights remain unresolved. The instrument stays outside default production reads. |

Check the source's verification status, the [contract mapping](#dataset-to-contract-mapping)
and the [permitted use](#data-providers) separately. Registration alone does not enable collection.

### Equity Indices

Each entry requires the actual index level. An ETF tracking the index cannot supply that level.

| Instrument ID | Description | Provider | Provider symbol | Historical coverage | Update frequency | Status | Limitations and alternatives |
|---|---|---|---|---|---|---|---|
| `EQ_US_SP500` | Published S&P 500 daily close series | FRED | `SP500` | Provider retention | Daily | `verified` | Close only. Source notes and history limits apply. Production OHLC requires a licensed vendor. |
| `EQ_US_NASDAQ100` | Nasdaq-100 index level | — | — | — | — | `pending` | No approved free official API. |
| `EQ_US_RUSSELL2000` | Russell 2000 index level | — | — | — | — | `pending` | No approved free official API. |
| `EQ_CN_CSI300` | CSI 300 index | Tushare candidate | — | — | — | `pending` | Credential, points and redistribution review required. |
| `EQ_CN_SSE_COMP` | SSE Composite index | Tushare candidate | — | — | — | `pending` | Credential, points and redistribution review required. |
| `EQ_HK_HSI` | Hang Seng Index | — | — | — | — | `pending` | Index licensing review required. |
| `EQ_HK_HSTECH` | Hang Seng TECH Index | — | — | — | — | `pending` | Index licensing review required. |
| `EQ_EU_STOXX600` | STOXX Europe 600 | — | — | — | — | `pending` | STOXX data licensing required. |
| `EQ_GB_FTSE100` | FTSE 100 | — | — | — | — | `pending` | FTSE Russell data licensing required. |
| `EQ_DE_DAX` | DAX performance index | — | — | — | — | `pending` | Deutsche Börse licensing and exact performance/price index semantics required. |
| `EQ_FR_CAC40` | CAC 40 | — | — | — | — | `pending` | Euronext licensing review required. |
| `EQ_JP_NIKKEI225` | Nikkei 225 | — | — | — | — | `pending` | Nikkei licensing review required. |
| `EQ_KR_KOSPI` | KOSPI | — | — | — | — | `pending` | KRX licensing review required. |
| `EQ_IN_NIFTY50` | Nifty 50 | — | — | — | — | `pending` | NSE licensing review required. |
| `EQ_TW_TAIEX` | TAIEX | — | — | — | — | `pending` | TWSE API and redistribution review required. |
| `EQ_SG_STI` | Straits Times Index | — | — | — | — | `pending` | SGX/index-owner licensing review required. |
| `EQ_BR_BOVESPA` | Bovespa | — | — | — | — | `pending` | B3 API and redistribution review required. |
| `EQ_AU_ASX200` | S&P/ASX 200 | — | — | — | — | `pending` | S&P/ASX licensing review required. |

### Rates and Credit

| Instrument ID | Description | Provider | Provider symbol | Historical coverage | Update frequency | Status | Limitations and alternatives |
|---|---|---|---|---|---|---|---|
| `RATE_US_TSY_3M` | 3M par yield, percent | U.S. Treasury | `BC_3MONTH` | Full feed | Business days | `verified` | A par curve point differs from a security price. FRED can provide a cross-check. |
| `RATE_US_TSY_2Y` | 2Y par yield, percent | U.S. Treasury | `BC_2YEAR` | Full feed | Business days | `verified` | A par curve point differs from a security price. FRED can provide a cross-check. |
| `RATE_US_TSY_5Y` | 5Y par yield, percent | U.S. Treasury | `BC_5YEAR` | Full feed | Business days | `verified` | A par curve point differs from a security price. FRED can provide a cross-check. |
| `RATE_US_TSY_10Y` | 10Y par yield, percent | U.S. Treasury | `BC_10YEAR` | Full feed | Business days | `verified` | A par curve point differs from a security price. FRED can provide a cross-check. |
| `RATE_US_TSY_30Y` | 30Y par yield, percent | U.S. Treasury | `BC_30YEAR` | Full feed | Business days | `verified` | Historical discontinuities in publication must remain missing. |
| `RATE_CN_GB_2Y` | 2Y on-the-run or official government yield | — | — | — | — | `pending` | CCDC/ChinaBond or licensed vendor semantics and rights required. ETF/futures proxy prohibited. |
| `RATE_CN_GB_5Y` | 5Y on-the-run or official government yield | — | — | — | — | `pending` | CCDC/ChinaBond or licensed vendor semantics and rights required. ETF/futures proxy prohibited. |
| `RATE_CN_GB_10Y` | 10Y on-the-run or official government yield | — | — | — | — | `pending` | CCDC/ChinaBond or licensed vendor semantics and rights required. ETF/futures proxy prohibited. |
| `RATE_CN_GB_30Y` | 30Y on-the-run or official government yield | — | — | — | — | `pending` | CCDC/ChinaBond or licensed vendor semantics and rights required. ETF/futures proxy prohibited. |
| `RATE_DE_GB_2Y` | German government benchmark yield | ECB/national source candidate | — | — | — | `pending` | Pending series-key validation. Exact maturity/benchmark construction must be verified. |
| `RATE_DE_GB_10Y` | German government benchmark yield | ECB/national source candidate | — | — | — | `pending` | Pending series-key validation. Exact benchmark construction must be verified. |
| `RATE_GB_GILT_10Y` | U.K. nominal spot/benchmark yield | Bank of England candidate | — | — | — | `pending` | Must choose and document spot curve versus benchmark close. |
| `RATE_JP_JGB_10Y` | Japan government benchmark yield | MOF/BOJ candidate | — | — | — | `pending` | Official endpoint and release semantics pending. |
| `RATE_AU_GB_10Y` | Australia government benchmark yield | RBA candidate | — | — | — | `pending` | RBA table series key pending. |
| `RATE_US_SOFR` | Official SOFR, percent | NY Fed | Event `525` | 2018 onward plus official history | Business days, ~08:00 ET | `verified` | Revised flag retained. FRED `SOFR` backup. |
| `CREDIT_US_IG_OAS` | ICE BofA U.S. Corporate OAS, percent | FRED | `BAMLC0A0CM` | Provider retention | Daily | `verified` | ICE copyright/source notes apply. Store in percent. |
| `CREDIT_US_HY_OAS` | ICE BofA U.S. High Yield OAS, percent | FRED | `BAMLH0A0HYM2` | Provider retention | Daily | `verified` | ICE copyright/source notes apply. Store in percent. |

### FX

| Instrument ID | Description | Provider | Provider symbol | Historical coverage | Update frequency | Status | Limitations and alternatives |
|---|---|---|---|---|---|---|---|
| `FX_DXY` | Licensed ICE U.S. Dollar Index | — | — | — | — | `pending` | A trade-weighted Fed index measures a different basket. |
| `FX_EURUSD` | ECB reference rate, USD per EUR. No executable close. | ECB | `EXR/D.USD.EUR.SP00.A` | Provider retention | Business days | `verified` | FRED `DEXUSEU` is a New York noon buying rate and lacks an approved contract mapping for this use. Review the methodology before substitution. |
| `FX_USDJPY` | JPY per USD | ECB candidate | — | — | — | `pending` | Verify the transformation and quotation direction. |
| `FX_GBPUSD` | USD per GBP | ECB candidate | — | — | — | `pending` | Verify the transformation and quotation direction. |
| `FX_USDCHF` | CHF per USD | ECB candidate | — | — | — | `pending` | Verify the transformation and quotation direction. |
| `FX_USDCAD` | CAD per USD | ECB candidate | — | — | — | `pending` | Verify the transformation and quotation direction. |
| `FX_AUDUSD` | USD per AUD | ECB candidate | — | — | — | `pending` | Verify the transformation and quotation direction. |
| `FX_NZDUSD` | USD per NZD | ECB candidate | — | — | — | `pending` | Verify the transformation and quotation direction. |
| `FX_USDCNY` | Onshore CNY per USD | ECB/PBOC candidate | — | — | — | `pending` | Must not mix fixing, reference rate and market close. |
| `FX_USDCNH` | Offshore CNH per USD | — | — | — | — | `pending` | A licensed offshore market source is required. Keep onshore CNY separate. |

### Commodities

| Instrument ID | Description | Provider | Provider symbol | Historical coverage | Update frequency | Status | Limitations and alternatives |
|---|---|---|---|---|---|---|---|
| `CMD_GOLD` | Gold, spot or explicitly constructed continuous future | — | — | — | — | `pending` | Exact venue, currency, unit and roll method required. |
| `CMD_SILVER` | Silver, spot or explicitly constructed continuous future | — | — | — | — | `pending` | Exact venue, currency, unit and roll method required. |
| `CMD_COPPER` | Copper, continuous future | — | — | — | — | `pending` | Exchange redistribution and roll method required. |
| `CMD_ALUMINUM` | Aluminum, LME spot/continuous contract | — | — | — | — | `pending` | LME licensing required. |
| `CMD_WTI` | EIA WTI Cushing spot, USD/barrel | FRED | `DCOILWTICO` | Provider retention | Business days | `verified` | Spot only. Never splice with front/continuous futures. |
| `CMD_BRENT` | Brent, continuous future | — | — | — | — | `pending` | Keep spot and futures separate. |
| `CMD_NATGAS` | Natural gas, continuous future | — | — | — | — | `pending` | Contract and roll metadata required. |
| `CMD_CORN` | Corn, continuous future | — | — | — | — | `pending` | CME redistribution and roll metadata required. |
| `CMD_WHEAT` | Wheat, continuous future | — | — | — | — | `pending` | CME redistribution and roll metadata required. |
| `CMD_SOYBEAN` | Soybean, continuous future | — | — | — | — | `pending` | CME redistribution and roll metadata required. |
| `CMD_IRON_ORE` | Iron ore, explicit spot index or futures contract | — | — | — | — | `pending` | Benchmark and exchange licensing required. |

### Crypto

| Instrument ID | Description | Provider | Provider symbol | Historical coverage | Update frequency | Status | Limitations and alternatives |
|---|---|---|---|---|---|---|---|
| `CRYPTO_BTCUSD` | Coinbase Exchange UTC daily OHLCV | Coinbase | `BTC-USD` | Provider retention | Daily (24/7) | `verified` | Venue-specific. Preserve missing candles. CoinGecko backup disabled. |
| `CRYPTO_ETHUSD` | Coinbase Exchange UTC daily OHLCV | Coinbase | `ETH-USD` | Provider retention | Daily (24/7) | `verified` | Venue-specific. Preserve missing candles. CoinGecko backup disabled. |
