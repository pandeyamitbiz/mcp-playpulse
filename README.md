# Play Pulse

Play Pulse is an [MCP](https://modelcontextprotocol.io) server that brings your Google Play Console data into Claude: reviews, store listings, release tracks, Android vitals (crash and ANR rates), installs and earnings. Ask things like:

- "Which of my apps are over Play's crash threshold right now?"
- "Did version 42 of com.example.app crash more than 41? Show me the top crash and its stack trace."
- "Summarise this week's 1 and 2 star reviews for my apps."
- "How many installs did I get last month, by country? What did I earn in November?"

It is read-only. It never commits edits, replies to reviews or changes anything in Play Console.

This first version covers Play Console and runs locally over stdio. AdMob earnings, Firebase / GA4 analytics and ASO are planned next.

## Tools

| Tool | Source | What it returns |
| --- | --- | --- |
| `list_apps` | Reporting API | Every app the account can see (package name, title) |
| `get_vitals_overview` | Reporting API | 28-day user-perceived crash and ANR rate for every app, last 7 days daily, and status against Play's thresholds (1.09% crash, 0.47% ANR) |
| `get_vitals_by_version` | Reporting API | Crash and ANR rate per version code, newest first. `testers_only` for testing tracks |
| `get_vitals_by_device` | Reporting API | Crash or ANR rate per device model and Android API level, worst first |
| `get_top_crashes` | Reporting API | Biggest crash / ANR clusters by affected users, optionally for one version: exception, method, versions, Play Console link |
| `get_crash_report` | Reporting API | Sample stack traces for one cluster |
| `get_reviews` | Android Publisher API | Reviews from the last 7 days with a summary; filter by stars or unanswered |
| `get_store_listing` | Android Publisher API | Title, short and full description per language |
| `get_releases` | Android Publisher API | Tracks, releases, version codes, rollout %, release notes |
| `get_installs` | Cloud Storage reports | Daily installs / uninstalls / upgrades / active installs by month, overall or by country, version, device and more |
| `get_earnings` | Cloud Storage reports | A month's earnings by app, transaction type, country and product |
| `list_report_files` | Cloud Storage reports | What report files exist in your bucket |

### Data freshness and limits

- **Vitals** are usually 1 to 2 days behind. Daily data uses the America/Los_Angeles day, as in Play Console.
- **Reviews**: Google's API only returns reviews created or edited in the last 7 days.
- **Installs** files are monthly, with daily rows, and land in the bucket a few days late.
- **Earnings** for a month appear early in the following month (usually by the 5th).
- **Pre-launch reports** (the automated tests Play runs on uploads before review) are not available through any API, so a build Play rejected before it reached users will not show up in vitals. Vitals from your testing tracks do show with `get_vitals_by_version(testers_only=True)`.

## Setup

You need a Google Cloud project, a service account in it, and that service account invited to your Play Console account. It takes about 15 minutes.

### 1. Turn on the APIs

In the [Google Cloud console](https://console.cloud.google.com/), pick or create a project, then open **APIs & Services > Library** and enable:

- **Google Play Android Developer API** (reviews, listings, tracks)
- **Google Play Developer Reporting API** (vitals)
- **Cloud Storage JSON API** (report files; usually on already)

### 2. Create a service account and key

1. **IAM & Admin > Service Accounts > Create service account**. Any name, for example `play-pulse`. It needs no Cloud roles.
2. Open it, go to **Keys > Add key > Create new key > JSON**, and save the file somewhere private, for example `C:\Users\you\.playpulse\service-account.json`. Never commit it.

### 3. Invite the service account in Play Console

1. In [Play Console](https://play.google.com/console), open **Users and permissions > Invite new users**.
2. Paste the service account email (`play-pulse@your-project.iam.gserviceaccount.com`).
3. Under **Account permissions**, tick at least:
   - **View app information and download bulk reports (read-only)**: listings, tracks, vitals, installs reports
   - **View financial data, orders, and cancellation survey responses**: earnings reports
   - **Reply to reviews**: needed to read reviews through the API
4. Click **Invite user**. New permissions can take up to a day to start working, so 403 errors right after setup often clear on their own.

### 4. Find your reports bucket

In Play Console, go to **Download reports > Statistics** (or **Financial**) and click **Copy Cloud Storage URI**. It looks like `gs://pubsite_prod_rev_01234567890987654321/stats/installs/`. You only need the bucket part: `pubsite_prod_rev_01234567890987654321`.

### 5. Install

Requires Python 3.10+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/pandeyamitbiz/mcp-playpulse.git
cd mcp-playpulse
uv sync
```

### 6. Connect it to Claude

Play Pulse reads two environment variables:

| Variable | Value |
| --- | --- |
| `PLAYPULSE_CREDENTIALS` | Path to the service account JSON key. If unset, `GOOGLE_APPLICATION_CREDENTIALS` or Application Default Credentials are used. |
| `PLAYPULSE_REPORTS_BUCKET` | Your `pubsite_prod_rev_...` bucket (a `gs://` prefix is fine). Only needed for installs and earnings. |

**Claude Code**

```bash
claude mcp add playpulse \
  -e PLAYPULSE_CREDENTIALS=/path/to/service-account.json \
  -e PLAYPULSE_REPORTS_BUCKET=pubsite_prod_rev_01234567890987654321 \
  -- uv --directory /path/to/mcp-playpulse run playpulse
```

**Claude Desktop**: edit `claude_desktop_config.json` (Settings > Developer > Edit Config) and restart Claude:

```json
{
  "mcpServers": {
    "playpulse": {
      "command": "uv",
      "args": ["--directory", "C:\\Users\\you\\mcp-playpulse", "run", "playpulse"],
      "env": {
        "PLAYPULSE_CREDENTIALS": "C:\\Users\\you\\.playpulse\\service-account.json",
        "PLAYPULSE_REPORTS_BUCKET": "pubsite_prod_rev_01234567890987654321"
      }
    }
  }
}
```

Then ask Claude "List my Play apps" to check it works. If something is misconfigured, the tool error says what to fix (missing key, API not enabled, permission not granted, bucket not set).

## Development

```bash
uv sync --extra dev
uv run pytest
```

Tests mock every Google API call, so they need no credentials or network.

Code layout (`src/playpulse/`):

- `server.py`: the MCP tools
- `publisher.py`: Android Publisher API (reviews, listings, tracks)
- `reporting.py`: Play Developer Reporting API (vitals, error clusters)
- `reports.py`: Cloud Storage report files (installs, earnings CSVs)
- `google_http.py`: authorized HTTP client with readable errors
- `auth.py`: pluggable credentials. A hosted version can swap the service account for per-user OAuth by adding a `CredentialsProvider`.
