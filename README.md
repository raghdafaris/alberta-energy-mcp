# Alberta Energy MCP Server

An [MCP](https://modelcontextprotocol.io) server that lets AI assistants such as Claude Desktop answer
questions about the **Alberta electricity market** from real public data: hourly settled pool prices
and Alberta Internal Load from AESO, kept in a local **DuckDB** file and refreshed daily by GitHub Actions.

> *"How did December's average pool price compare with November's?"*
> *"Which hours had the highest demand this year, and what was the price then?"*
> *"At what time of day is power most expensive in Alberta?"*

The assistant calls typed, read-only tools; every number in its answer comes from a SQL query over the data,
not from the model's memory.

![Claude Desktop answering with the alberta-energy tools](docs/claude_desktop.png)

## Results

**Validated twice.** The DuckDB data (25,727 hours, 1 Jan 2024 to 7 Dec 2026) was checked against two independent sources:

| Check | Other source | This server |
|---|---|---|
| 2024–2025 hours / average / median / peak load | [alberta-energy-lakehouse](https://github.com/raghdafaris/alberta-energy-lakehouse) on Databricks: 17,544 h · $53.24 · $26.74 · 12,785 MW | 17,544 h · **$53.24** · **$26.74** · **12,785 MW** |
| November 2025 average pool price | TC Energy monthly market update: $57.71/MWh | **$57.64/MWh** (7 cents apart, likely the daylight-saving changeover hour) |

**Example answer** (`compare_periods`, November 2025 vs November 2026):

| | Nov 2025 | Nov 2026 | Change |
|---|---|---|---|
| Average pool price | $57.64/MWh | $28.93/MWh | −49.8% |
| Median price | $30.92 | $19.48 | −37.0% |
| Spike hours (≥ $500) | 14 | 3 | −11 |
| Hours at $0 | 64 | 71 | +7 |
| Average demand | 10,695 MW | 10,984 MW | +2.7% |

Prices halved year over year while demand rose slightly.



## How it works

```mermaid
flowchart LR
    aeso["AESO public API<br/>pool price · internal load"] -->|daily GitHub Actions<br/>last 3 days, upsert| db[("DuckDB file<br/>hourly_market")]
    db -->|published as release asset<br/>data-latest| rel["GitHub Release"]
    rel -->|downloaded on start<br/>if older than 24 h| srv["aeso-mcp server<br/>(stdio, read-only)"]
    srv <-->|MCP tools| client["Claude Desktop<br/>or any MCP client"]
```

| Part | What | Where |
|---|---|---|
| Extract | AESO API client with retries/back-off, 31-day chunking for backfills | [`aeso_api.py`](src/aeso_mcp/aeso_api.py) |
| Store | DuckDB, one row per market hour; upsert where the latest value wins and a missing value never erases a stored one | [`store.py`](src/aeso_mcp/store.py) |
| Refresh | `aeso-refresh` CLI; daily workflow publishes the file as a release asset | [`refresh.py`](src/aeso_mcp/refresh.py), [`refresh-data.yml`](.github/workflows/refresh-data.yml) |
| Analytics | Parameterised SQL with input validation and result caps | [`queries.py`](src/aeso_mcp/queries.py) |
| MCP server | 8 read-only tools, server instructions, auto-download of the latest data | [`server.py`](src/aeso_mcp/server.py) |
| Tests | Known-answer tests for every query, upsert behaviour, tool registration and end-to-end tool calls | [`tests/`](tests/) |

## Tools

| Tool | Answers |
|---|---|
| `data_status` | What dates are available, latest settled hour, last refresh |
| `price_summary` | Average, median, min, max and load-weighted price; spike hours; $0 hours; average/peak load |
| `period_summary` | The same per day, week or month |
| `top_hours` | Highest or lowest hours by price or by load |
| `price_spikes` | How many hours at or above a price threshold, and which days had the most |
| `compare_periods` | Two date ranges side by side, with differences and % change |
| `hourly_profile` | Average price and load by hour of day |
| `price_vs_load` | Correlation of price with demand, and price by load band |

All tools are marked read-only. The database is opened read-only, dates are validated, ranges are capped at
about three years and result sizes are limited, so the model can explore freely without being able to change
or exhaust anything. Bad input returns a clear error the model can correct.

## Use it with Claude Desktop

```powershell
git clone https://github.com/raghdafaris/alberta-energy-mcp
cd alberta-energy-mcp
python -m venv .venv
.venv\Scripts\pip install -e .
```

Add the server to Claude Desktop's config (**Settings → Developer → Edit Config**), using the full path to
`aeso-mcp` inside the virtual environment:

```json
{
  "mcpServers": {
    "alberta-energy": {
      "command": "C:\\path\\to\\alberta-energy-mcp\\.venv\\Scripts\\aeso-mcp.exe"
    }
  }
}
```

On macOS/Linux the command is `/path/to/alberta-energy-mcp/.venv/bin/aeso-mcp`. Restart Claude Desktop. On first
start the server downloads the latest data file to `~/.aeso-mcp/aeso.duckdb`; no API key is needed to use it.

## Build the data yourself

```powershell
$env:AESO_API_KEY = "<your AESO API key>"   # free from AESO's API portal
aeso-refresh --start 2024-01-01             # backfill
aeso-refresh                                # later: last 3 days through today
```

Settings (environment variables): `AESO_DB_PATH` (local file), `AESO_DB_URL` (where to download from; empty to
disable), `AESO_DB_MAX_AGE_HOURS` (default 24).

## Data notes

- **Market time.** Dates are Alberta market-time days (America/Edmonton), as AESO publishes them; rows are keyed on
  the UTC hour, so daylight-saving changes don't create duplicates.
- **Settlement.** An hour's pool price is provisional until it settles, so the refresh re-reads the last 3 days and
  unsettled hours are excluded from price statistics (reported as `hours_in_range` vs `settled_hours`).
- **Spikes.** The default spike threshold is $500/MWh (Alberta's price cap is $999.99); every tool lets you change it.
- **Scope.** Pool price and internal load only. Generation by fuel type isn't included: AESO's API exposes only a
  current snapshot of it, not history (the companion lakehouse project collects those snapshots hourly).

## Development

```powershell
pip install -e ".[dev]"
ruff check .
pytest -q
```

## Credits

- Data: [AESO](https://www.aeso.ca) public API.
- The AESO client is adapted from my [alberta-energy-lakehouse](https://github.com/raghdafaris/alberta-energy-lakehouse) extractor.
- Built with the official [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk).

## License

MIT
