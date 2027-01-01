# Data Sources, Dataset Classification and Contract Mapping

Use [coverage](#data-coverage-and-availability) to find an instrument and its source.
The [provider table](#data-providers) lists access requirements, costs and links to provider terms.
The [dataset mappings](#dataset-mapping) explain how the platform represents each record.

## Data Providers

The five API sources with verified instruments are U.S. Treasury, NY Fed, FRED, ECB and Coinbase.
Wind file parsing is exercised only with synthetic samples. The last three entries describe disabled sources.

### Access Requirements and Provider Terms

| Provider | Documentation or input | Availability and revisions | Access and limits | Cost | Provider terms |
|---|---|---|---|---|---|
| `us_treasury` | [Daily Interest Rate XML Feed](https://home.treasury.gov/treasury-daily-interest-rate-xml-feed) | Business days after publication. The platform keeps snapshots of revised values. | No credentials. Requests run serially. No published quota. | Free | [Site policies and notices](https://home.treasury.gov/subfooter/site-policies-and-notices) |
| `ny_fed` | [Markets Data APIs](https://markets.newyorkfed.org/static/docs/markets-api.html), [SOFR](https://www.newyorkfed.org/markets/reference-rates/sofr) | Business days around 08:00 ET. The API flags revisions. | No credentials. Requests run serially. | Free | [Terms of use](https://www.newyorkfed.org/privacy/termsofuse) |
| `fred` | [Series observations](https://fred.stlouisfed.org/docs/api/fred/series_observations.html) | Varies by series. ALFRED real-time periods and vintage dates identify revisions. | API key required even for verified series. V1 sends one request at a time within endpoint limits. | Free | [API terms](https://fred.stlouisfed.org/docs/api/terms_of_use.html) |
| `ecb` | [ECB SDMX API](https://data.ecb.europa.eu/help/api/overview) | EXR usually updates on business days. Use first capture when revision history is unavailable. | No credentials. Requests run serially. | Free | [Legal notice](https://www.ecb.europa.eu/services/disclaimer/html/index.en.html) |
| `coinbase` | [Exchange candles](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-candles) | Trading runs 24/7. Prices reflect Coinbase trades only. V1 closes UTC daily bars after 00:15. Intervals without trades may be missing. | Public endpoint. Up to 300 candles per request, sent serially. | Free | [Market data terms](https://www.coinbase.com/legal/market-data-terms) |
| `wind` | [Manual export mapping](../config/import_mappings/wind.yaml) | Depends on the export and its observation calendar. | Review the file's fields, price source and calendar against the mapping. | See agreement | Wind subscription agreement |
| `coingecko` | [API](https://www.coingecko.com/en/api) | Plan dependent | Demo/API key and plan quotas | Free/paid tiers | [API terms](https://www.coingecko.com/en/api_terms) |
| `yahoo_candidate` | No supported public market-data API contract identified | N/A | Unofficial access | N/A | [Terms of service](https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html) |
| `tushare_candidate` | [Tushare](https://tushare.pro/document/2) | Endpoint and points dependent | Token and point quota | Free/paid tiers | [User agreement](https://tushare.pro/document/1?doc_id=409) |

## Dataset Classification and Contract Mapping

### Classification Criteria

Identify the **business key**, measures, units and dimensions. Check when the fact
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
| A new instrument fits the model and follows the same rules | Add the corresponding domain reference data and reuse the contract. |
| Another provider reports the same measure on a compatible basis | Map the provider code to the existing instrument under the same dataset ID. |
| A source corrects a value without changing its definition | Append a data revision under the same schema. An identical repeat preserves the first known availability. |
| A source adds an optional field | Keep it in the raw archive. Publishing the field changes the schema hash and requires migration. |
| The business key, unit or time meaning differs | Review whether a different mapping, schema migration or separate dataset is required. |
| The sample or definitions cannot establish compatibility | Keep permitted raw evidence and block standard publication until the mapping is reviewed. |

See the [architecture invariants](architecture.md#architecture-invariants) for dataset
boundaries and the [schema guide](database_schema.md#versioned-file-contracts) for business keys
and time conventions.

### Dataset mapping

The [rates mappings](../config/mappings/rates.yaml) group feeds by dataset ID
and select their resources and priorities. `series` maps provider codes to
identifiers and `table` maps Treasury columns to tenors. The processor reads
`fields` and converts `units` into the measure's declared unit. See the
[dataset dictionary](datasets/index.md) for the resulting field origins.
The legacy PostgreSQL inventory does not grant publication access.

| Provider | Dataset | Mapping and sample |
|---|---|---|
| US Treasury | [Treasury par yield curve](../config/datasets/rates.yaml) | Read 3M, 2Y, 5Y, 10Y and 30Y from the [daily curve](../tests/fixtures/treasury_full_curve.xml). Keep percent units and omit missing points. |
| NY Fed | [Overnight funding rates](../config/datasets/rates.yaml) | Select `type=SOFR` from the [reference rates](../tests/fixtures/ny_fed_rates.json) by effective date. Retain the revision indicator. |
| FRED | [Overnight funding rates](../config/datasets/rates.yaml) | Use SOFR as a backup. Preserve [gaps and ALFRED vintage dates](../tests/fixtures/fred_observations.json). |

The New York Fed [OpenAPI specification](https://markets.newyorkfed.org/static/docs/markets-api.yml)
groups these endpoints under **Reference Rates**. The R2 collector uses the local
ID `reference_rates` for [all rates](https://markets.newyorkfed.org/api/rates/all/search.json?startDate=2025-06-02&endDate=2025-06-02&type=rate).
It sends `startDate`, `endDate` and `type=rate`, archives the complete response,
then selects rows with `type=SOFR` from `refRates`. The mapping retains `525`
for legacy source identity. The current request omits `eventCodes`.
The separate [SOFR endpoint](https://markets.newyorkfed.org/api/rates/secured/sofr/search.json?startDate=2025-06-02&endDate=2025-06-02&type=rate)
uses `sofr` as the path parameter `ratetype`.

For comparison, the corresponding FRED constant maturity codes are `DGS3MO`,
`DGS2`, `DGS5`, `DGS10` and `DGS30`. These feeds are outside the active schedule.
The [Wind example](../config/import_mappings/wind.yaml) is a disabled synthetic
mapping used to test file parsing. No Wind feed is admitted.

## Data Coverage and Availability

As of 2026-07-30, 13 of the 58 instruments in the legacy PostgreSQL inventory had verified primary sources and 45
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

Listing a source here does not enable collection. The [dataset mappings](#dataset-mapping)
and [provider terms](#data-providers) are listed separately from verification status.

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
