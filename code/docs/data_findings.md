# Data findings (M0)

This document says what the real dataset contains, as measured by the read-only Inspection_Script. It was written from the ten files in `code/docs/inspection/`. Every number below comes from those files, from `dataset/output_json.md`, or from the spec files. Where a number was not measured, the text says so.

Where this document and `requirements.md` or `design.md` disagree, this document describes the data. The spec files were not edited. Section "Where the real data differs from the spec" lists each disagreement. Section "Anything that changes the plan" lists what to do about it.

## Summary

> **Summary for the impatient**
>
> 1. **Q8, is the as_of cutoff inclusive?** Yes. A report published on the as_of date counts. The gold reproduces 37 of 37 cases with `reported_on <= as_of` and 33 of 37 with `reported_on < as_of`.
> 2. **Q9, do sample and scored case IDs overlap?** No. The overlap is 0. Sample IDs run from `case_01` to `case_637`; scored IDs run from `case_36` to `case_643` with 108 unused numbers inside that range.
> 3. **Q10, does budget minus rollout decide test affordability?** Yes. In both gold cases that give test prices, `available_for_test_usd` is the request budget minus the rollout allocations.
> 4. **Caps:** each gold allocation is the smallest of three numbers: the scope cap minus what earlier ads in the same scope already took, the ad limit for that exact (scope, ad) pair, and the budget left. This reproduces all 59 gold allocations. The order of ads matters.
> 5. **Pooling:** simple pooling reproduces all 270 gold metric entries, but only with round-half-even rounding. Half-up rounding gets 29 of 37 cases right.
> 6. **Snapshots:** reports are versioned per (delivery, event) or per (delivery, metric), not per delivery. A pending report is a row whose count is NULL. The `settles_on` date is not a reliable promise.
> 7. **Language:** audience language exists (`case_scopes.language`). Copy language exists nowhere, so a fully deterministic language check is not possible.
> 8. **Peers:** a peer scope is a `case_scopes` row whose `case_id` is NULL (45 rows). Nothing in the data is marked archive.
> 9. **Tools:** Python 3.13.3, Node v22.14.0 and npm 10.9.2 are present. ffmpeg is missing, which matters for M5 (video frames).
> 10. **Spec vs data:** 34 differences are listed in "Where the real data differs from the spec", and 24 recommendations are in "Anything that changes the plan".

### Words used in this document

| Word | Plain meaning |
| --- | --- |
| Table, row, column | A sqlite file holds tables. A table is a grid. A row is one record. A column is one named field. |
| Primary key | A column (or set of columns) whose value is different in every row. It identifies a row. |
| Composite key | A primary key made of more than one column together. |
| NULL | "No value". It is not zero and not an empty string. |
| CHECK constraint | A rule written into the table. The database refuses rows that break it. |
| as_of (the cutoff) | The date in a request. Only evidence published on or before it may be used. |
| Snapshot | One dated version of a report. Later versions can replace earlier ones. |
| Pooling | Adding the counts of several records first, then dividing. It is not the average of the rates. |
| Pending | The result is still expected. The count is not known yet. |
| Scope | A market, audience and placement, identified by a `scope_id`. |
| Delivery | One record of an ad running in a scope on a date. |
| Gold_Set (the gold) | The 37 worked answers in `dataset/sample_output.csv`. |
| Cap | An upper limit on spend, in dollars. |

### How to reproduce

Run these from the `code\` folder in PowerShell. Each command is read-only on `dataset\`. Each writes one file under `docs\inspection\`.

| Command (after `.\.venv\Scripts\python.exe -m adpilot.inspection`) | File it writes |
| --- | --- |
| `--check-tools` | `tool_versions.txt` |
| `--structure` | `structure.txt` |
| `--ids-and-dates` | `ids_and_dates.txt` |
| `--media` | `media.txt` |
| `--profile-requests` | `request_profile.txt` |
| `--gold-pooling` (throwaway analysis; M2 builds the real one) | `gold_pooling.txt` |
| `--q9` | `q9.txt` and `q8_q9_answers.txt` |
| `--q10` | the Q10 section of `q10_caps.txt` |
| `--caps` | the CAPS section of `q10_caps.txt` |
| `--misc-facts` | `misc_facts.txt` |

To check this document: `.\.venv\Scripts\python.exe -m pytest tests/unit/test_data_findings_sections.py -q`.

The inspection files do not dump the brief texts. The brief layout in this document comes from reading one brief (`github.md`) directly, and from the brief lines quoted in `q10_caps.txt`.

## Tools and environment

Source: `tool_versions.txt`.

| Tool | Result |
| --- | --- |
| Python | 3.13.3, from the project `.venv` |
| Node | v22.14.0 (a long-term-support release) |
| npm | 10.9.2 |
| ffmpeg | **Missing.** Not on PATH, and the pip package `imageio-ffmpeg` is not installed either |

Requirement 1.1 says "Python 3.11 or newer". The installed Python is 3.13.3. `pyproject.toml` says `requires-python = ">=3.11"`, and ruff and mypy are set to 3.11. The design sketch uses `class SqliteRepo[T: BaseModel]`. That syntax only exists from Python 3.12. See differences row 29.

**What a missing ffmpeg means for M5.**

- Images need no ffmpeg. The dataset has 60 `.jpg` files.
- Videos do. The dataset has 28 `.mp4` files. Cutting a frame out of a video (Requirement 13.8) needs ffmpeg or `imageio-ffmpeg`.
- The design already has a fallback: if neither tool exists, the creative tool answers "frame unavailable" and the Evidence_Pack records that no frame was inspected.
- The core pipeline must still run with only Python installed, so ffmpeg has to stay optional. Section "Anything that changes the plan" item 18 gives the options.

## Structure per table

Source: `structure.txt` (opened read-only). There are 8 sqlite files, each with one table. No `CREATE TABLE` contains a `FOREIGN KEY` clause. The links between tables (for example `delivery_report.scope_id` to `case_scopes.scope_id`) are only a naming convention. No table declares them.

Dates are stored as TEXT in the form `YYYY-MM-DD`. Money is stored as REAL (a float), for example `spend_usd = 72.0`. "NN" below means NOT NULL.

### ab_tests.sqlite, table `ab_tests` (210 rows)

| Column | Type | Null? | Notes |
| --- | --- | --- | --- |
| comparison_id | TEXT | NN | First part of the primary key. Example `ab-test_01`. |
| arm_id | TEXT | NN | Second part of the key. Example `arm_01`. |
| delivery_id | TEXT | NN | Third part of the key. Example `delivery_01`. |
| assignment_method | TEXT | NN | Free text, for example how the control group was drawn. |
| changed_element | TEXT | NN | Free text describing what differs in this arm. |
| held_fixed | TEXT | NN | Free text describing what both arms share. |
| reported_on | TEXT | NN | Publication date. |

Declared primary key: the composite `(comparison_id, arm_id, delivery_id)`. No CHECK constraints.

### ad_limits.sqlite, table `ad_limits` (792 rows)

| Column | Type | Null? | Notes |
| --- | --- | --- | --- |
| limit_id | TEXT | NN | Primary key. Example `ad-limit_01`. |
| scope_id | TEXT | NN | |
| ad_id | TEXT | NN | |
| max_spend_usd | REAL | nullable | CHECK `>= 0`. |
| remaining_capacity | INTEGER | nullable | CHECK `>= 0`. |
| effective_on | TEXT | NN | Date the limit takes effect. |
| reported_on | TEXT | NN | Date the limit was published. |
| reason | TEXT | NN | Free text. Example: "Boston operations cleared up to $55 of additional spend for this placement and variant." |

Table CHECK: `max_spend_usd IS NOT NULL OR remaining_capacity IS NOT NULL`. At least one of the two is filled.

### ads.sqlite, table `ads` (221 rows)

| Column | Type | Null? | Notes |
| --- | --- | --- | --- |
| ad_id | TEXT | NN | Primary key. Example `ad_28`. |
| campaign_id | TEXT | NN | Example `campaign_06`. |
| ad_copy | TEXT | nullable | 3 of 221 ads have NULL or empty copy. |
| cta | TEXT | nullable | The call-to-action label, for example `Shop Now`. |
| media_path | TEXT | NN, default `''` | An empty string, not NULL, when there is no media. May hold several lines. |
| ad_source | TEXT | NN | CHECK in (`campaign`, `peer`). |
| brand | TEXT | NN | Example `AT&T`. |

Also `UNIQUE (campaign_id, ad_id)`.

### case_scopes.sqlite, table `case_scopes` (1239 rows)

| Column | Type | Null? | Notes |
| --- | --- | --- | --- |
| scope_id | TEXT | NN | Primary key. Example `scope_01`. |
| case_id | TEXT | nullable | NULL for 45 rows. These are the peer scopes. |
| country | TEXT | NN | Example `KR`. |
| region | TEXT | nullable | Example `Seoul`. |
| audience | TEXT | NN | Free text. |
| platform | TEXT | NN | `Facebook` or `Instagram` in the sample rows. |
| channel | TEXT | NN | Example `facebook_feed`. |
| device | TEXT | nullable | |
| os | TEXT | nullable | |
| language | TEXT | nullable | Audience language, for example `ko-KR`. 2 rows are NULL. |
| age_band | TEXT | nullable | |
| eligible | INTEGER | nullable | CHECK in (0, 1). NULL for peer scopes. |
| max_spend_usd | REAL | nullable | The scope cap. CHECK `>= 0`. NULL when `eligible` is 0 or NULL. |

Table CHECK: either `case_id` and `eligible` are both filled, or `case_id`, `eligible` and `max_spend_usd` are all NULL. This rule is how peer scopes are marked (see "Peer and archive marking").

### delivery_report.sqlite, table `delivery_report` (2155 rows)

| Column | Type | Null? | Notes |
| --- | --- | --- | --- |
| delivery_id | TEXT | NN | Primary key. Example `delivery_01`. |
| scope_id | TEXT | NN | |
| delivery_date | TEXT | NN | |
| impressions | INTEGER | NN | CHECK `>= 0`. |
| clicks | INTEGER | NN | CHECK `>= 0`. |
| interactions | INTEGER | nullable | CHECK `>= 0`. |
| video_starts | INTEGER | nullable | CHECK `>= 0`. NULL for non-video ads in the sample rows. |
| spend_usd | REAL | NN | CHECK `>= 0`. |
| ad_id | TEXT | NN | |

### outcome_reports.sqlite, table `outcome_reports` (4571 rows)

| Column | Type | Null? | Notes |
| --- | --- | --- | --- |
| report_id | TEXT | NN | Primary key. Example `outcome-report_01`. |
| delivery_id | TEXT | NN | |
| event | TEXT | NN | Example `first_fulfilled_attributed_app_order`. |
| stage | TEXT | NN | CHECK in (`funnel`, `outcome`). |
| count | INTEGER | nullable | CHECK `>= 0`. NULL means pending. |
| reported_on | TEXT | NN | |
| settles_on | TEXT | nullable | Only on pending rows. |
| measurement_definition | TEXT | nullable | Free text. |

Table CHECKs: `settles_on IS NULL OR (count IS NULL AND settles_on >= reported_on)`. Also `UNIQUE (delivery_id, event, reported_on)`.

### secondary_reports.sqlite, table `secondary_reports` (2193 rows)

| Column | Type | Null? | Notes |
| --- | --- | --- | --- |
| report_id | TEXT | NN | Primary key. Example `secondary-report_01`. |
| delivery_id | TEXT | NN | |
| metric | TEXT | NN | Example `seven_day_uninstall_rate`. |
| numerator | INTEGER | nullable | CHECK between 0 and `denominator`. NULL means pending. |
| denominator | INTEGER | nullable | CHECK `>= 0`. |
| window_days | INTEGER | NN | CHECK `>= 0`. Length of the measurement window in days. |
| reported_on | TEXT | NN | |
| settles_on | TEXT | nullable | Only on pending rows. |

Table CHECKs: `numerator IS NULL OR denominator IS NOT NULL`, and `settles_on IS NULL OR (numerator IS NULL AND settles_on >= reported_on)`. Also `UNIQUE (delivery_id, metric, reported_on)`.

### video_segment_metrics.sqlite, table `video_segment_metrics` (594 rows)

| Column | Type | Null? | Notes |
| --- | --- | --- | --- |
| segment_report_id | TEXT | NN | Primary key. Example `video-segment_01`. |
| delivery_id | TEXT | NN | The only link to anything else. |
| segment_start_ms | INTEGER | NN | CHECK `>= 0`. |
| segment_end_ms | INTEGER | NN | CHECK `> segment_start_ms`. |
| playbacks_at_start | INTEGER | NN | CHECK `>= 0`. |
| playbacks_at_end | INTEGER | NN | CHECK between 0 and `playbacks_at_start`. |
| cta_clicks | INTEGER | nullable | CHECK `>= 0`. |
| reported_on | TEXT | NN | |

### Campaign briefs (markdown)

There are 30 brief files in `dataset/campaign_briefs/`. The file names are brand names (for example `github.md`, `red-bull.md`), not campaign IDs. Each file names one campaign ID inside the text. All 30 briefs name a campaign ID, and all 30 are used by both the scored and the sample requests.

Layout of the brief that was read (`github.md`): a title line, then `- **Campaign ID** campaign_30`, then the sections "What the campaign is about", "Success criteria" (lines **Primary metric** and **Qualifying outcome**) and "Budget" (lines **Total budget**, **Testing allowance**, **Decision deadline**). Example: Total budget USD 530, Testing allowance up to USD 260. The deadline line is words, for example "Within three days of the reporting cutoff and after workflow verification closes". The budget lines are text, not numbers. The brief's total budget (530) is not the request budget (150 for `case_636`).

### The two request CSV files (13 columns each)

Files: `marketing_requests.csv` (500 rows, scored) and `sample_marketing_requests.csv` (37 rows). Both have the same 13 columns in the same order: `case_id`, `campaign_id`, `question`, `as_of`, `decision_deadline`, `budget_usd`, `objective`, `success_event`, `outcome_value_usd`, `incentive_cost_usd`, `secondary_metric`, `secondary_operator`, `secondary_limit_pct`.

Empty cells: only three columns ever have blanks.

| Column | Scored (500 rows) | Sample (37 rows) |
| --- | --- | --- |
| outcome_value_usd | 464 empty | 35 empty |
| incentive_cost_usd | 490 empty | 37 empty |
| every other column | 0 empty | 0 empty |

## ID formats and primary keys

Source: `ids_and_dates.txt`. "Real primary key" means the column is unique and filled in every row, or it is a single-column declared key.

| ID format | Where it lives | Real primary key? | Distinct IDs | Number range |
| --- | --- | --- | --- | --- |
| `case_N` | `case_scopes.case_id`, both request CSVs | Yes in each CSV. **Not a key in any sqlite table.** In `case_scopes` it is nullable and repeats. | 537 (500 scored + 37 sample) | 1..643 |
| `scope_N` | `case_scopes.scope_id` | Yes (declared) | 1239 | 1..1465 |
| `delivery_N` | `delivery_report.delivery_id` | Yes (declared) | 2155 | 1..2487 |
| `outcome-report_N` | `outcome_reports.report_id` | Yes (declared) | 4571 | 1..5277 |
| `secondary-report_N` | `secondary_reports.report_id` | Yes (declared) | 2193 | 1..2525 |
| `ad-limit_N` | `ad_limits.limit_id` | Yes (declared) | 792 | 1..946 |
| `ab-test_N` | `ab_tests.comparison_id` | **No.** 98 distinct values in 210 rows. | 98 | 1..643 |
| `arm_N` | `ab_tests.arm_id` | No. Only 2 distinct values. | 2 | 1..2 |
| `video-segment_N` | `video_segment_metrics.segment_report_id` | Yes (declared) | 594 | 1..626 |
| `ad_N` | `ads.ad_id` | Yes (declared) | 221 | 1..221 |
| `campaign_N` | `ads.campaign_id`, both request CSVs | No | 30 | 1..30 |

Facts that matter:

- Requirement 1.9 lists nine formats. Two more exist: `arm_N` and `campaign_N`. Every ID in every ID column has the shape `<prefix>_N`; none breaks the pattern.
- The number part is not zero-padded to a fixed width. Widths run from 2 to 4 digits (`delivery_01` and `delivery_2487`). Sorting IDs as text gives a different order from sorting them by number.
- `ab_tests` has no single-column ID. Its declared key is the composite `(comparison_id, arm_id, delivery_id)`, with 210 distinct tuples in 210 rows. `ab_tests.delivery_id` alone is also unique in all 210 rows, but the table does not declare it.
- Several rows of `outcome_reports` and `secondary_reports` can share one `delivery_id`. These are the versions of one report (see "Snapshot versioning").
- The gold file cites 752 source IDs (751 distinct). Each cited ID was looked up among the real key values of its table, and every one was found: 10 `ad-limit_N`, 14 distinct `ad_N`, 78 `delivery_N`, 269 `outcome-report_N`, 67 `scope_N`, 270 `secondary-report_N`, 4 `video-segment_N`, 2 `ab-test_N`. So source IDs in the output must be the table key values exactly as stored.
- The 37 cited `case_N` values are found in the sample CSV, not in any sqlite table. The request itself is a source, and its ID comes from the CSV.
- The scored `case_id` numbers are not contiguous (see "Answer to Q9").

## Date ranges

Source: `ids_and_dates.txt`. Every date cell in every table has the shape `YYYY-MM-DD`.

| Column | Rows | NULL | Earliest | Latest |
| --- | --- | --- | --- | --- |
| ab_tests.reported_on | 210 | 0 | 2025-07-28 | 2026-12-17 |
| ad_limits.effective_on | 792 | 0 | 2026-01-08 | 2026-12-21 |
| ad_limits.reported_on | 792 | 0 | 2026-01-08 | 2026-12-17 |
| delivery_report.delivery_date | 2155 | 0 | 2025-02-18 | 2026-12-09 |
| outcome_reports.reported_on | 4571 | 0 | 2025-02-19 | 2026-12-22 |
| outcome_reports.settles_on | 4571 | 4509 | 2026-01-12 | 2026-12-20 |
| secondary_reports.reported_on | 2193 | 0 | 2025-02-21 | 2026-12-25 |
| secondary_reports.settles_on | 2193 | 2116 | 2026-01-18 | 2026-12-23 |
| video_segment_metrics.reported_on | 594 | 0 | 2026-02-05 | 2026-12-12 |
| marketing_requests.as_of | 500 | 0 | 2026-01-13 | 2026-12-20 |
| marketing_requests.decision_deadline | 500 | 0 | 2026-01-17 | 2026-12-23 |
| sample_marketing_requests.as_of | 37 | 0 | 2026-01-17 | 2026-12-17 |
| sample_marketing_requests.decision_deadline | 37 | 0 | 2026-01-20 | 2026-12-19 |

Gap between `decision_deadline` and `as_of`:

- Scored: 2 days (98 requests), 3 days (290), 4 days (112). No deadline is before its as_of.
- Sample: 1 day (3), 2 days (14), 3 days (16), 4 days (4).

What this means: reports exist up to 2026-12-25, later than the latest as_of (2026-12-20). So later versions of a report can exist after a request's cutoff, and the cutoff really matters. `ad_limits.effective_on` can be later than `ad_limits.reported_on` (latest 2026-12-21 against 2026-12-17), so a limit can be published before it takes effect.

## Media

Source: `media.txt`. Nothing was decoded. Only file names, sizes and MP4 headers were read.

| Item | Result |
| --- | --- |
| Files under `dataset/media/` | 88, total 22.33 MiB |
| `.jpg` (images) | 60 files, 2.03 MiB |
| `.mp4` (videos) | 28 files, 20.30 MiB |
| Brand folders | 39 |
| Ads with a media path | 213 of 221 |
| Ads with an empty media path | 8 (all `ad_source = campaign`) |
| Paths that exist, relative to `dataset/` | 240 of 240 individual paths (0 missing) |
| Path style | all start with `media/`, all lower case, forward slashes, no spaces, ASCII only |
| Media files used by at least one ad | 88 of 88 |

**A media path can hold several lines.** 6 ads have several paths in one cell, one path per line (a carousel). The most in one ad is 8. Split on line breaks to get the individual paths: 148 are `.jpg` and 92 are `.mp4`.

**Files are shared.** 191 ads share at least one file with another ad. 25 video files are used by more than one ad.

**What `video_segment_metrics` rows reference.** The table has no file column and no ad column. Its only link is `delivery_id`. The chain is: `video_segment_metrics.delivery_id` to `delivery_report.ad_id` to `ads.media_path` to a file under `dataset/`. All 594 rows end at an existing video file.

| Video fact | Result |
| --- | --- |
| Segment rows | 594, covering 270 deliveries, 75 ads, 28 video files |
| Segment times | milliseconds; earliest start 0 ms, latest end 35800 ms |
| Segment length (min / median / max) | 550 ms / 2067 ms / 6867 ms |
| Deliveries whose segments start at 0 and tile with no gaps or overlaps | 246 |
| Deliveries whose first segment starts after 0 ms | 24 (first starts such as 400, 1700, 7800, 31700 ms), all campaign ads |
| Ads with segment rows on more than one delivery | 75; for 3 of them (`ad_13`, `ad_21`, `ad_23`) the deliveries have different segment boundaries |
| Videos with a segment ending after the video ends | 0 (durations read from the MP4 `mvhd` header) |

Example of a non-zero start: `ad_196` and `ad_197` both use `media/att/bring-your-phone-video-1001434886017838.mp4` (12005 ms long). The segments of `ad_196` run from 1700 ms to 5400 ms. The segments of `ad_197` run from 7200 ms to 11600 ms. Because every segment fits inside the original file's length, the times are consistent with being measured on the original video. The inspection only read headers, so it cannot prove this.

## Request profile

Source: `request_profile.txt`. The question-text patterns are survey counts made with simple search patterns. They are not rule logic.

| Fact | Scored (500) | Sample (37) |
| --- | --- | --- |
| Objective `cost_per_outcome` | 418 | 34 |
| Objective `net_value` | 52 | 2 |
| Objective `max_confirmed_outcomes` | 30 | 1 |
| Secondary operator `<=` | 490 | 33 |
| Secondary operator `>=` | 10 | 4 |
| `secondary_limit_pct` (min / median / max) | 2 / 10 / 95 | 4 / 10 / 94 |
| Distinct `secondary_metric` values | 33 | 30 |
| Distinct `success_event` values | 30 | 30 |
| Distinct campaigns | 30 (16 to 20 requests each) | 30 (1 to 3 each) |
| `budget_usd` (min / median / max) | 120 / 140 / 215 | 0 / 171 / 200 |
| Null or empty budgets | 0 | 0 |
| Zero budgets | 0 | 1 (`case_34`) |
| Budgets written with a decimal point (`180.0`) | 0 of 500 | 31 of 37 |
| `secondary_limit_pct` written with a decimal point | 0 of 500 | 1 of 37 |

Operator by limit size: `<=` limits run from 2 to 20 in the scored file, and `>=` limits run from 75 to 95. The 10 scored `>=` rows probably belong to the five metrics named "..._share_of_..." (2 requests each, for example `approved_poster_share_of_qr_entries`). That pairing was not checked.

Blank value columns by objective (scored file):

| Objective | Rows | `outcome_value_usd` set | `incentive_cost_usd` set |
| --- | --- | --- | --- |
| cost_per_outcome | 418 | 0 | 0 |
| max_confirmed_outcomes | 30 | 0 | 0 |
| net_value | 52 | 36 (values 26 to 42), 16 empty | 10 |

The 10 rows with `incentive_cost_usd` set all have an empty `outcome_value_usd`. The costs run from 0.55 to 3.00 (for example `case_59`: 0.55, `case_346`: 3.00). In the sample file, 0 rows have `incentive_cost_usd` set.

Question text patterns (scored file, 500 requests):

| Pattern | Requests | Share |
| --- | --- | --- |
| Test, A/B, experiment or arm wording | 183 | 36.6% |
| A dollar amount | 146 | 29.2% |
| Deadline or days wording | 64 | 12.8% |
| Per-arm or per-block wording (with or without a price) | 24 | 4.8% |
| A date written `YYYY-MM-DD` | 24 | 4.8% |
| One-time, setup or fee wording | 7 | 1.4% |
| A month name with a day number | 6 | 1.2% |
| "one more", "one additional" or "one extra" | 6 | 1.2% |
| "stress", per-$100 or percentage-point wording | 0 | 0.0% |

In the sample file the same survey finds "stress" (1 of 37), per-$100 (1 of 37) and percentage-point wording (2 of 37). The scored file shows none of the three.

Examples: `case_121` says "A useful comparison requires at least $27 of media per arm plus a one-time $6 setup fee." `case_36` says "The signed contribution terms published and effective on 2026-12-15 are $22 per qualifying unit for ad_09 and $25 for ad_11." `case_82` mentions a shared cap for two ads that "was $133" on one date and "is $110" on a later date. So some prices, caps and dates live in the question text, not in a table.

Result deadlines inside the question text: 4 scored requests name a month and day. They fall 0 to 2 days after the request's `decision_deadline` (`case_433` falls on it).

## Answer to Q8

**Question:** is the as_of cutoff inclusive of a report published on the as_of date?

**Answer: Yes.** A report with `reported_on = as_of` counts. The rule is `reported_on <= as_of`.

Evidence (`gold_pooling.txt`, `q8_q9_answers.txt`): the gold is compared with simple pooling under two cutoffs.

| Cutoff rule | Gold cases reproduced |
| --- | --- |
| `reported_on <= as_of` (inclusive) | 37 of 37 |
| `reported_on < as_of` (exclusive) | 33 of 37 |

The four cases that only the inclusive rule reproduces are `case_32`, `case_33`, `case_34` and `case_35`. In each, a secondary report was published exactly on the request's as_of date (`case_32` as_of 2026-07-12; `case_33` 2026-11-18; `case_34` 2026-06-15; `case_35` 2026-04-15). The exclusive rule drops that report, so the secondary value becomes null and the status pending. The gold says confirmed. That affects 6 gold entries.

## Answer to Q9

**Question:** do the sample `case_id` values overlap the 500 scored `case_id` values?

**Answer: No.** The overlap is 0 (`q9.txt`).

| Check | Result |
| --- | --- |
| Scored file | 500 rows, 500 distinct IDs, numbers 36 to 643, 108 unused numbers inside that range (not contiguous) |
| Sample file | 37 rows, 37 distinct IDs, numbers 1 to 637 |
| IDs in both files | 0 |
| Sample IDs inside the scored number range | 2 (`case_636`, `case_637`); neither is scored; both sit in gaps of the scored range |
| Sample IDs below the scored range | 35 |
| Sample questions identical to a scored question | 0 of 37 |
| Sample rows identical to a scored row except for `case_id` | 0 of 37 |
| `case_scopes` | 537 distinct case IDs: 500 scored, 37 sample, 0 in both, 0 in neither |
| Campaigns | 30 in each file, the same 30; all 30 have a brief |
| Gold file | 37 case IDs, all in the sample set, none in the scored set |

The sample and scored sets use the same 30 campaigns, the same briefs and the same scope table. They never share a case.

## Answer to Q10

**Question:** does "request budget minus rollout" decide whether a test is affordable?

**Answer: Yes.** Source: the Q10 section of `q10_caps.txt`.

Two sample requests give test prices: `case_636` and `case_637`. Both have a request budget of 150 and a price of 25 per arm, with no fee and 2 arms.

| | `case_636` | `case_637` |
| --- | --- | --- |
| Rollout allocation | 90 | 120 |
| Gold `unallocated_budget_usd` | 60 | 30 |
| Budget minus rollout | 60 | 30 |
| Gold `available_for_test_usd` | 60 | 30 |
| Test cost (2 x 25 + 0) | 50 | 50 |
| Gold `estimated_cost_usd` | 50 | 50 |
| Gold `fits_budget` | true (room 10) | false (shortfall 20) |

All four checks hold in both cases: `available_for_test_usd` equals budget minus rollout; it equals `unallocated_budget_usd`; `estimated_cost_usd` equals arms times the per-arm price plus the fee; and `fits_budget` equals "cost is at most available". In all 37 gold rows, `unallocated_budget_usd` equals budget minus the sum of the allocations. The unallocated amount ignores the test cost.

Other facts from the same analysis:

- The gold has 7 proposed comparisons. Only 2 carry cost fields (`case_636`, `case_637`). The other 5 carry none, and none of those 5 has a price in its question.
- No gold comparison has a `fits_deadline` field.
- The brief's "Testing allowance" is 260 for that campaign. Both gold available amounts (60 and 30) are below it, so the gold cannot tell "budget minus rollout" apart from "the smaller of the allowance and budget minus rollout". No gold test number equals the allowance.
- Prices are not always in the question. Among scored requests with test wording (183), 14 give a per-arm price in the text and 6 of those also give a one-time fee. 5 name a signed quote, note or inventory without giving the price in the text. 4 `ad_limits.reason` rows contain a per-arm media floor, and 2 distinct wordings cover them. Example wording: "The agreed media floor is N for each arm and the experiment readout setup is N once." The inspection counter for "one-time setup" in `ad_limits.reason` reported 0, but this wording does mention a once-only setup, so that counter understates it.
- Delivery time and reporting time are not columns anywhere. The nearest data: `ab_tests.reported_on` minus the arm's `delivery_date` is 8 to 242 days (median 12); `secondary_reports.window_days` is 2 to 8; `settles_on` minus `reported_on` is 2 to 8 days for outcomes and 1 to 8 for secondary reports; 6 `ad_limits.reason` rows mention delivery or review days.

## How caps combine

**Answer:** scope cap is a per-scope total. Ad limit applies to each (scope, ad) pair. Ads are filled in order, and the budget left is a third limit. Source: the CAPS section of `q10_caps.txt`.

The rule that reproduces all 59 gold allocations in 37 cases:

> allocation = the smallest of (a) the scope cap minus what earlier ads in the same scope already took, (b) the `ad_limits.max_spend_usd` of that (scope, ad) pair, and (c) the budget left.

Where the gold allocations land:

| Allocation equals | Count |
| --- | --- |
| The scope cap | 44 |
| The scope cap left after earlier ads | 1 |
| The ad limit | 6 |
| The budget remainder | 10 |
| Below every cap | 0 |

Two allocations sit at both the scope cap and the budget remainder, so the four labels add to 61, not 59.

Worked examples from the gold:

- `case_01`, budget 180. Ad `ad_12` in `scope_110`: scope cap 70, ad limit 55, so it gets 55. Then `ad_13` in `scope_29`: scope cap 110, budget left 125, so it gets 110. 15 stays unallocated.
- `case_16`, `scope_93`, scope cap 75. `ad_69` has an ad limit of 30 and gets 30. Then `ad_70` gets 45, which is 75 minus the 30 already taken. This is the "scope cap left after earlier ads" case.
- `case_26`, `scope_70`, scope cap 105. `ad_120` has an ad limit of 25 and gets 25. Then `ad_117` gets 50, limited by the budget left, not by the scope (80 left).

Why "per scope total" and not "per ad":

- Gold totals above the scope cap: 0 of 57 (case, scope) pairs. 45 sit exactly at the cap.
- 2 scopes were funded with two or more ads. In both, the sum of ads stays within the scope cap.
- 7 ads were funded in two or more scopes of one case. For all 7, the ad's total is more than the largest of its scope caps. So there is no per-ad cap across scopes.
- Gold allocations above an applicable ad limit: 0. In the one gold case where the limited ad is also funded in another scope, the ad's total exceeds the limit. So an ad limit applies to its own (scope, ad) pair only.

Zero and missing caps:

- Scopes owned by the 37 gold cases: 128 (68 with `eligible = 1`, 60 with `eligible = 0`). The gold funded 0 of the `eligible = 0` scopes.
- 9 scopes with `eligible = 1` have a scope cap of 0. The gold funded none of them.
- No `eligible = 1` scope has a NULL cap. No `eligible = 0` scope has a cap value.
- 4 (scope, ad) pairs of gold cases have an ad limit of 0. The gold funded none of them.
- Two gold cases have no allocation: `case_13` (budget 200, eligible scopes with caps 69 and 85; the inspection did not analyse why nothing was funded) and `case_34` (budget 0, one eligible scope with cap 0).

**`remaining_capacity`.** 774 of 792 `ad_limits` rows have only `max_spend_usd`. 18 have both. None has only `remaining_capacity`. In 17 of the 18, both are 0. In the 1 other row (`ad-limit_01`: `remaining_capacity` 12, `max_spend_usd` 55) the gold allocated 55. Reading 12 as dollars would contradict the gold. So `remaining_capacity` is a count of units, not dollars, and the dollar cap is `max_spend_usd`. Multiplying 12 by the gold cost per outcome (9) gives 108, which would not bind either. The unit is inferred from this one row, not proven.

**Which `ad_limits` row applies.** The gold cannot decide, because for all 10 limit rows of the gold's cases, `effective_on`, `reported_on` and `as_of` are the same date. Every candidate date rule reproduces 59 of 59. For the other cases (no gold, so design input only), 782 rows have a known as_of: 68 have `reported_on <= as_of < effective_on` (published but not yet in force), and 116 have `reported_on > as_of` (not yet published). In 68 (scope, ad) groups, "latest reported only" and "latest effective only" pick different rows. Requiring both dates on or before as_of, then taking the latest effective row, always leaves a visible row, and matches the "both, latest reported" choice in every group.

## Language fields

Source: `misc_facts.txt`, section 1.

| Question | Answer |
| --- | --- |
| Is there a field for the language of the ad copy? | **No.** `ads` has `ad_id, campaign_id, ad_copy, cta, media_path, ad_source, brand`. No table has a language, locale or translation column for copy. |
| Is there a field for the audience language? | **Yes.** `case_scopes.language`. 2 of 1239 scopes have NULL (both `eligible = 1`). |
| Can a check on both be fully deterministic? | **No.** The audience side is a field. The copy side has to be derived from the text. |

`case_scopes.language` values: 25 distinct (counting NULL). 22 of the 24 non-null values are tags like `en-US` (language-REGION). 2 are bare codes (`en`, `vi`). None is a language name.

| Value | Scopes |
| --- | --- |
| en-US | 909 |
| en-IN | 128 |
| en-GB | 114 |
| en | 33 |
| en-CA | 17 |
| es-US | 4 |
| all other values (19, including NULL) | 34 in total |

27 scopes have a non-English audience language, for example `ja-JP` (3 scopes), `mr-IN` (3), `es-US` (4), `te-IN` (2). The audience language can differ from the country: 42 of 1237 scopes have a language region that differs from the country (for example 8 scopes with country CA and language `en-US`). So the language setting is its own fact, separate from the market.

Ad copy survey (rough profiling by script ranges and stop words, **not exact and not rule logic**): 218 of 221 ads have copy. The guessed language is English for 204, unknown for 8, Telugu script for 3, and one each for Vietnamese, Spanish and Devanagari script. Of the ads with copy, 46 have English copy but are delivered to at least one non-English audience, and 1 has non-English copy with a differing audience.

Where the data talks about language in words:

- `ab_tests.changed_element`: 18 of 210 rows contain a language word (for example "Primary ad copy language from English to Marathi").
- `ad_limits.reason`: 12 of 792 rows (for example one requiring "the offer explanation in Telugu body copy").
- Questions: 6 of 500 scored requests and 1 of 37 sample requests contain a language word. `case_640` asks "whether the Telugu version earned better first-order results".

## Snapshot versioning

Source: `misc_facts.txt` section 2 and `gold_pooling.txt` sections 6a to 6c.

**What the spec says:** a Snapshot is "one dated version of a report for a delivery", and a later one replaces an earlier one. **What the data shows:** versions are extra rows with a later `reported_on`, grouped by (delivery, event) in `outcome_reports` and by (delivery, metric) in `secondary_reports`. One delivery can have several different reports, each with its own versions.

| Table | Group key | Groups | Rows | Versions per group |
| --- | --- | --- | --- | --- |
| outcome_reports | delivery_id, event | 4402 | 4571 | 1 version: 4235; 2: 165; 3: 2 |
| secondary_reports | delivery_id, metric | 2116 | 2193 | 1: 2040; 2: 75; 3: 1 |
| ad_limits | scope_id, ad_id | 424 | 792 | 1: 230; 2: 20; 3: 174 |
| ab_tests | comparison_id, arm_id, delivery_id | 210 | 210 | always 1 |
| video_segment_metrics | delivery_id, segment | 594 | 594 | always 1 |

No two versions of a group share a `reported_on` date (0 ties). No report is dated before its delivery date.

**Version patterns** (S = settled with a value, P = pending with a NULL count, in `reported_on` order):

| Table | Pattern: groups |
| --- | --- |
| outcome_reports | S: 4235; SS: 103; PS: 62; SSS: 2 |
| secondary_reports | S: 2035; PS: 69; SS: 5; P: 5; PP: 1; SPS: 1 |

- **Restated counts.** A settled value can change in a later version. For outcomes, 105 groups change (largest change 170). For secondary reports, 5 groups change (largest change 13). Adding all settled snapshots instead of taking the latest over-counts outcomes by 12815 (1,373,149 against 1,360,334) and secondary numerators by 427 (60,670 against 60,243).
- **Pending.** A pending version has a NULL count (or NULL numerator) and a `settles_on` date. All 62 pending outcome rows and all 77 rows with `settles_on` in the secondary table are pending rows; no pending row lacks `settles_on`. `settles_on` is 2 to 8 days after `reported_on` for outcomes (median 4) and 1 to 8 days for secondary reports (median 1).
- **`settles_on` is not a reliable promise.** For the 62 pending outcome rows that later settle, the settled version came out after `settles_on` in 40 and exactly on it in 22. For the 70 pending secondary rows that later settle, 9 came after and 61 came exactly on it.
- **Selection rule used by the gold.** For a given as_of, take for each (delivery, event or metric) the version with the latest `reported_on <= as_of`. A NULL count means pending. The gold's 270 entries are reproduced this way.

Effect of the cutoff on the real requests (`misc_facts.txt`):

| | Scored (500) | Sample (37) |
| --- | --- | --- |
| Deliveries of the request's case with delivery date after as_of | 0 | 0 |
| Deliveries with no outcome report published by as_of | 0 | 0 |
| Outcome groups: settled / pending | 3228 / 32 (31 requests) | 1052 / 0 |
| Outcome groups settled now but restated later | 22 | 0 |
| Secondary groups: settled / pending | 1550 / 12 (12 requests) | 462 / 64 (31 requests) |
| Secondary groups pending now but a later version exists | 10 | 60 |
| Secondary groups settled now but restated later | 1 | 0 |

Under the inclusive cutoff, no delivery in the scored or sample requests is "not yet reported" for outcomes. So the status `unavailable` for a missing report never comes from a missing report in these requests.

Statuses seen in the gold secondary metrics (inclusive cutoff): `confirmed` 206 entries and `pending` 64 entries. No entry is `partial_window`, `unavailable` or `projected`.

## Peer and archive marking

Source: `misc_facts.txt` section 3 and `structure.txt`.

**Peers are marked by NULL, not by a label.** There is no `kind` column in `case_scopes`. A peer scope is a row where `case_id`, `eligible` and `max_spend_usd` are all NULL. A CHECK constraint enforces this combination.

| Fact | Result |
| --- | --- |
| `case_scopes` rows with NULL `case_id` (peer scopes) | 45 |
| Peer scopes with `eligible` not NULL, or `max_spend_usd` not NULL | 0 |
| Case scopes with NULL `eligible` | not allowed by the CHECK |
| Peer ads (`ads.ad_source = 'peer'`) | 14 of 221 (207 are `campaign`) |
| Deliveries of peer ads in NULL-case scopes | 45 |
| Deliveries of peer ads in case scopes | 0 |
| Deliveries of client ads in NULL-case scopes | 0 |
| Deliveries per peer scope | exactly 1 (45 scopes) |
| Peer ads whose brand differs from the campaign's own ads | 14 of 14 |
| Client ads delivered in scopes of more than one case | 138 of 207 |

Peer scopes by platform: Facebook 30, Instagram 15. By country: US 28, GB 9, IN 6, VN 2. A peer ad carries a `campaign_id` like any other ad, which links it to a campaign.

**There is no archive marker.** No column, CHECK value or `ad_source` value in `structure.txt` says "archive". `ads.ad_source` only allows `campaign` and `peer`. What the spec calls "closed" or "ineligible" is a client scope with `eligible = 0`, or a scope or ad whose cap is 0 (see "How caps combine").

**Peer comparability is only partly checkable.** The spec wants goal, audience and measurement window to match. What the data offers:

| Needed | Field | What was measured |
| --- | --- | --- |
| Goal | No goal column. The request's `success_event` names the goal. Peer outcome rows carry `outcome_reports.event` and `stage`. | 8 of 45 peer deliveries have an outcome event equal to a request success event of the same campaign |
| Audience | `case_scopes.audience` (free text), plus country, region, platform | 27 of 45 peer scopes have an audience text equal to a case audience of the same campaign |
| Window | `secondary_reports.window_days` only. Outcome windows appear only inside the free text `measurement_definition`, or not at all. | 28 of 45 peer deliveries have any secondary report; 2 have one on a request's secondary metric. Peer `window_days`: 3 days in 20 rows, 7 days in 8 rows. |

`measurement_definition` is filled for all 90 peer outcome rows, against 432 of 4481 rows for client ads. The text is the best place to find a peer's outcome window.

## Does the Gold_Set pooling reproduce

Source: `gold_pooling.txt`. This was a throwaway analysis. M2 builds the real one.

**Answer: Yes, with the right rounding.** Simple pooling reproduces every `decision_metrics_json` number of the gold: 37 of 37 cases and 270 of 270 entries. A case counts as matching only when every entry matches: `spend_usd`, `qualifying_outcomes` (when the gold has them), the primary value and status, the secondary value, status and `meets_limit`, and the operator, limit and metric names.

The formulas, with the inclusive cutoff, "latest version" rule and round-half-even:

| Objective | Formula | Gold entries reproduced |
| --- | --- | --- |
| cost_per_outcome | pooled spend / pooled outcome count, rounded to 2 decimals | 244 of 244 |
| max_confirmed_outcomes | pooled outcome count | 10 of 10 |
| net_value | pooled outcomes x (outcome_value_usd - incentive_cost_usd) - pooled spend | 16 of 16 |

Rounding matters. 11 gold entries have an exact value that sits exactly halfway between two cents (for example 5.125 for `case_02`, `ad_02` in `scope_40`). The gold writes 5.12, so it rounds half to even (the even neighbour). Results by rounding mode:

| Rounding mode | Gold cases reproduced | Halfway entries reproduced (of 11) |
| --- | --- | --- |
| half-even (ties go to the even digit) | 37 of 37 | 11 |
| Python's own `round` | 37 of 37 | 11 |
| half-down | 36 of 37 | 10 |
| half-up (ties go up) | 29 of 37 | 1 |

Limit checks: 3 entries have a pooled secondary exactly equal to its limit (`case_15`: 5 with `<=` 5; `case_21`: 10 with `<=` 10; `case_25`: 94 with `>=` 94). In all 3 the gold says `meets_limit = true`. In 0 entries do the rounded value and the exact fraction disagree about the limit.

**What the gold cannot prove.**

- Every gold entry rests on exactly 1 delivery (270 entries, 270 deliveries). So pooling across several deliveries is not exercised by the gold. In the whole dataset, 2135 (scope, ad) pairs have 1 delivery and 10 pairs have 2.
- No gold delivery has more than one version of its outcome report. 61 gold deliveries have more than one version of the secondary report. Because "latest version", "latest settled version" and "sum of every settled version" all give 37 of 37, the gold cannot tell the snapshot rules apart. The over-counting trap is real in the dataset (see "Snapshot versioning") but invisible in the gold.
- The `net_value` entries in the gold (16) come from sample rows with `outcome_value_usd` filled and no incentive cost, so blank `outcome_value_usd` rows and `incentive_cost_usd` are not tested by the gold.

**Which pairs the gold lists.** The gold lists every ad-and-scope pair of the case that sits in a scope with `eligible = 1` and a client ad of the same campaign, with a first delivery on or before as_of: 270 pairs. The 256 pairs in `eligible = 0` scopes are all absent. No gold pair lies in a scope outside the case, or in a scope with `eligible` other than 1. The gold lists these pairs whether or not it funds them (59 allocations).

**Other facts from the same analysis.** The gold cites 10 `ad-limit_N` IDs, and 10 `ad_limits` rows exist for the gold's own (scope, ad) pairs. 4 of the 37 gold cases (`case_32` to `case_35`) are the ones where the inclusive cutoff matters. The task text for this document says 4 of 270 gold entries lack `spend_usd` and `qualifying_outcomes` (all in one case); the inspection files do not record that count, so treat it as unconfirmed here. The inspection only notes that these two fields are checked "when the gold has them".

## Where the real data differs from the spec

This table compares `requirements.md` (cited as Req) and `design.md` (cited as Design) with the data. Items that the spec already covers correctly were dropped; they are listed after the table.

| # | Spec/design says (cite requirement or design section) | Real data shows | Impact |
| --- | --- | --- | --- |
| 1 | Req 3.5, Req 5.6 and Design "Decimal everywhere, rounding at the edge" say round to 2 decimals but name no rounding mode. | The gold needs round-half-even. 11 gold values are exact halves. Half-even reproduces all 11, half-up only 1. Half-up reproduces 29 of 37 cases. | M1 CSV writer and M2 Calculator must name the mode. Python's default `Decimal.quantize` mode is half-even, but it must be set on purpose. |
| 2 | Req 6.1, Req 6.3 and Design Property 9 decide `pending` by the review window end date against as_of. | `pending` means the latest version visible at as_of has a NULL count. In the gold, all 64 pending secondary entries are NULL-count rows with `settles_on` after as_of. For 63 of the 64 pending deliveries the window had already ended (delivery date plus `window_days`). Under Req 6.3 those would be `confirmed`. | M2 windows rule must change. Req 6 and Property 9 need rewording. |
| 3 | Glossary "Snapshot" and Req 4.2 speak of versions "for a delivery". | Versions are grouped per (delivery, event) for outcomes and per (delivery, metric) for secondary reports. `ad_limits` versions are grouped per (scope, ad). | M2 as_of rule picks the latest version per group, not per delivery. |
| 4 | Design `SecondaryReport` has `window_start`, `window_end`, `expected`, and `published` that can be null. | Real columns: `numerator` and `denominator` (both nullable), `window_days` (an integer, not null), `reported_on` (not null), `settles_on` (nullable). No window start or end date exists. | M1 model fields. The window end must be derived (delivery date plus `window_days`) if it is needed at all. |
| 5 | Req 6.5 says a pending report with an expected date has it included in the Evidence_Pack. | `settles_on` is only a hint. The settled version came after `settles_on` for 40 of 62 pending outcome rows and 9 of 70 pending secondary rows. | M2: label `settles_on` as "expected" and never use it to treat a pending value as settled. |
| 6 | Req 4.2, Req 4.3 and Design Property 5: take the latest version, never add versions. | Correct, and it matters: adding versions over-counts outcomes by 12815 and secondary numerators by 427. But the gold gives no test for it, because all 270 gold entries use 1 delivery and the three rules tie at 37 of 37. | M2 needs synthetic tests for restated values. The gold number check will not catch a wrong snapshot rule. |
| 7 | Req 4.4 marks a delivery `unavailable` when no version satisfies the cutoff. | In the 500 scored and 37 sample requests, no delivery lacks an outcome report at as_of, and none was delivered after as_of. | The `unavailable` path cannot be tested on real data. Use synthetic fixtures. |
| 8 | Design `AdLimit` has `scope_id: str or None` and `cap_usd`. | Real columns: `scope_id` (not null), `ad_id` (not null), `max_spend_usd` (nullable), `remaining_capacity` (nullable integer), `effective_on`, `reported_on`, `reason` (text, not null). | M1 model. Names and null rules differ. |
| 9 | Req 4 and Req 7.4 only know "publication date". | `ad_limits` has two dates. 174 of 424 (scope, ad) groups have 3 versions. For other cases, 68 rows are published but not yet in force and 116 are not yet published at as_of. The gold cannot choose a rule. | M3 needs a date rule. Recommended: both `effective_on` and `reported_on` on or before as_of, latest effective wins. |
| 10 | Req 7.5 and Design Candidate (`ad_cap_left`) read as a dollar cap per ad. | `remaining_capacity` is a unit count, not dollars. No row has only `remaining_capacity`. 17 of the 18 rows that have both have both equal to 0. | M3 ignores `remaining_capacity` for dollar caps. Keep it as a displayed fact. |
| 11 | Req 7.3 says a scope cap of 0 means closed. Design `limits` rule module covers caps only. | An ad limit of 0 also closes that (scope, ad) pair (4 such pairs in gold cases, none funded). `ad_limits.reason` also records closed routes (10 rows). | M3 treats `max_spend_usd = 0` as closed. |
| 12 | Design says limits are numbers. Req 7.4 says apply them "in the way recorded in Data_Findings". | `ad_limits.reason` holds rules in words. Judged by wording: spend cap 276 rows, future window 146, superseded or provisional 100, creative rule 94, stock or fulfilment capacity 74, indivisible block booking or finance terms 50, other 34, closed route 10, test price or timing rule 8. | M3 and M4 must read the reason text. The categories are a wording judgment, not a column. |
| 13 | Req 8.1 and Design Property 12 fill ads up to the smallest of scope cap left, ad cap left and `max_usd`. Req 7.5 and 7.6 give "remaining caps" per Candidate. | The scope cap is a per-scope running total, the ad limit is per (scope, ad), and the budget left is a third limit. 10 gold allocations are limited by the budget remainder. Allocation depends on order (case_16, `scope_93`: 30 then 45). A static "remaining cap" per Candidate is wrong for the second ad in a scope. | M3 Allocator tracks running totals. Req 8.1 needs "budget left" added. |
| 14 | Req 8.1 to 8.3 allow any whole-dollar amount up to the limits, and weights split money. | 50 `ad_limits` rows describe signed indivisible blocks ("This is the full block price"). Scored questions say "Book at most one complete block at its signed amount. No partial blocks." (24 scored requests have per-arm or per-block wording). The gold has no block example. | M3 Allocator needs an all-or-nothing option. The rule cannot be checked against the gold. |
| 15 | Design `Scope` has `kind` (client, peer or archive) and `eligible: bool`. Req 7.2 lists peer, archive, closed and ineligible scopes. | No `kind` column. `eligible` is a nullable integer (0, 1, NULL). Peers have `case_id`, `eligible` and `max_spend_usd` all NULL. `eligible = 0` scopes have a NULL cap. | M1 model: nullable `eligible`; derive `kind` from NULL `case_id`. |
| 16 | Req 7.2, Design Glossary and `eligibility` module list "peer, archive, closed or ineligible" scopes. | No archive marker exists anywhere. Peers are marked only by NULL `case_id` (45 scopes) and `ads.ad_source = 'peer'` (14 ads). | M3: drop "archive" as a separate case, or keep it as a never-seen branch. |
| 17 | Req 10.1 needs goal, audience and window to match, and Design Property 14 treats all three as fields. | No goal column. Audience is free text. Window exists only as `secondary_reports.window_days` and as text in `measurement_definition`. 8 of 45 peer deliveries share a success event with the campaign, 27 of 45 share an audience text. | M4 can check part of it. The mismatch list needs a value for "cannot tell". |
| 18 | Req 11.1 and Design Property 15 check copy language and audience language, both as fields. Req 11.3 marks the comparison `unavailable` if a field is missing. | Audience language exists (`case_scopes.language`, 2 NULL). Copy language exists nowhere. Read as written, Req 11.3 would mark every language comparison `unavailable` even though the audience field exists. | M4 splits the check: audience by field, copy by derived text. |
| 19 | Design `ABTest` has `varied: list[str]` and `held_fixed: list[str]`, and Req 9.1 counts how many factors vary. | `changed_element` and `held_fixed` are free-text paragraphs. No column lists factors. | M4 cannot count varied factors from a field. A text reading step is needed. |
| 20 | Design `SqliteRepo.get(record_id)` assumes one ID per table. Req 2.1 and Req 9 refer to a comparison ID. | `ab_tests` has a composite key (comparison_id, arm_id, delivery_id) and no single-column ID. `comparison_id` repeats (98 values in 210 rows). | M1 `ABTestRepo` needs `for_comparison`, not a plain `get`. |
| 21 | Req 12.1 says "when a Request gives test prices". Design `test_cost_and_timing` takes `deliver_days` and `report_days` as inputs. | Prices sit in the question text (14 scored requests give a per-arm price, 6 also a fee), or in `ad_limits.reason` text (5 scored requests name a signed quote; 4 reason rows hold a per-arm floor). No column gives delivery or reporting days. The gold has no `fits_deadline`. | M4 needs an extraction step for prices and timing. |
| 22 | Req 12.2 uses budget minus rollout. Design `Brief` keeps `budget: str`. | Q10 confirms budget minus rollout. The brief also has a "Testing allowance" (260 in the brief read) and a "Total budget" (530) that differ from the request budget (150). The gold ignores the allowance (its numbers are all below it). | M4: do not use the allowance unless the user decides so. |
| 23 | Design `Request` has `outcome_value_usd: Decimal or None` and `incentive_cost_usd: Decimal or None`. Design Property 4 preserves null budgets. | 16 of 52 scored `net_value` rows have an empty `outcome_value_usd` (their value is in the question text, for example "$22 per qualifying unit for ad_09 and $25 for ad_11", with a date). 10 scored rows have `incentive_cost_usd` set (0.55 to 3.00), all with an empty `outcome_value_usd`. The gold formula is outcomes x (value - incentive) - spend, and the gold has neither case. | M2 and M6 need the per-ad value from the text. The incentive term is untested by the gold. |
| 24 | Req 2.7 and Req 8.8 plan for null or zero budgets. | No null budget exists in either file. The only zero budget is in the sample (`case_34`). Sample budgets are often written like `180.0` (31 of 37); scored budgets are integers from 120 to 215. | M1 must parse `180.0` and `180` the same way. The null path has no real example. |
| 25 | Req 1.9 lists nine ID formats. Design uses `case_NN` as a joinable key. | Two more formats exist (`arm_N`, `campaign_N`). Digit widths vary (2 to 4). `case_N` is not a key in any sqlite table: it comes from the request CSV, and `case_scopes.case_id` is nullable. Scored IDs run 36..643 with 108 unused numbers, so they are not contiguous, and sample IDs never overlap them. | M1 and M10: sort IDs by number, and never assume a range. |
| 26 | Design `Ad.media_path: str or None` and `CreativeFact.media_ref` hold one path. Design `Ad.campaign_id: str or None`. | `media_path` is NOT NULL with default `''` (8 ads are empty). A cell can hold several lines (6 ads, up to 8 paths). `campaign_id` is NOT NULL. 191 ads share files with another ad. | M1 splits on lines and treats `''` as no media. M5 does not assume one ad per file. |
| 27 | Req 13.1 and Design Property 17 add a segment offset to a relative time. Design `VideoSegment` has `start_s`, `end_s`, `playbacks`. | Segments are in milliseconds (`segment_start_ms`, `segment_end_ms`). 24 deliveries start after 0 ms. Every segment fits inside the original video, which suggests the times are already on the original timeline. 3 ads have different segment boundaries across deliveries. 25 videos are shared by several ads. `playbacks_at_start` and `playbacks_at_end` are counts. | M5: confirm the timeline before adding offsets. Do not pool segments of deliveries with different boundaries. |
| 28 | Req 1.5 and Req 13.8 assume ffmpeg or `imageio-ffmpeg` is available. | Both are missing (Python 3.13.3 environment). | M5 needs an install decision. |
| 29 | Req 1.1 says Python 3.11 or newer. Design shows `class SqliteRepo[T: BaseModel]`. | The installed Python is 3.13.3. That class syntax only works on 3.12 or newer, but `pyproject.toml` allows 3.11 (and ruff and mypy target 3.11). | M1: raise the minimum to 3.12, or write the generics with `TypeVar`. |
| 30 | Design `BriefReader.for_campaign(campaign_id)` suggests finding a brief by campaign ID. Req 2.1 adds "a brief reader for the markdown files". | There are 30 brief files named by brand (`github.md`), not by campaign ID. Each file names its campaign ID inside the text. | M1 `BriefReader` must open files and read the ID line. |
| 31 | Design Calculator and Req 5.3 provide `per_100_spend`, `pp_gap` and `rate_if_one_more_failure`. | The sample file shows per-$100 wording (1 of 37), percentage-point wording (2 of 37) and a stress test with one more failure (1 of 37). The scored file shows none of these three patterns (0 of 500). | M2 keeps the functions, but the Planner must not expect them in scored requests. |
| 32 | Req 3.8 and Design `DecisionMetric` allow `spend_usd` and `qualifying_outcomes` as extra fields. Req 6 lists five statuses. | The gold secondary statuses are only `confirmed` (206) and `pending` (64). The other three statuses have no example in the gold. | M2 and M10: test `partial_window`, `unavailable` and `projected` with synthetic data only. |
| 33 | Design Candidate model says "one Candidate per ad and scope" and Design `PlanIntent.metrics_for` lets the Planner choose which Candidates get decision metrics. | The gold lists metrics for every ad-and-scope pair in the case's `eligible = 1` scopes (270 pairs for 37 cases, client ads only), and funds only 59 of them. | M6 and M8: default `metrics_for` to all eligible pairs. |
| 34 | Req 14.4 and Design `valid_source_ids`: each metric names its source IDs. | Gold source IDs equal table key values exactly, for example `scope_110`, `ad-limit_01`. For `ab-test_N` the cited value is a `comparison_id`, which is one part of a composite key. `case_N` citations come from the request CSV. | M6: build source IDs from key values as stored. |

**Checked and already covered by the spec (dropped from the table):**

- The cutoff is inclusive (Glossary: "published on or before"); Q8 confirms it.
- Q10 formula (Req 12.2): confirmed by the gold.
- Optional `spend_usd` and `qualifying_outcomes` on decision metrics (Req 3.8, Design `DecisionMetric`): present on most gold entries. The task text for this document says 4 of 270 lack them in one case; the inspection files do not confirm that count.
- Money and rates as Decimal (Req 2.6): the database stores REAL floats, which is a conversion note for M1 and not a spec conflict. Use `Decimal(str(value))`.
- A secondary value exactly at the limit passes under `<=` and `>=` (Req 5.5): confirmed in 3 gold entries.
- Peer allocation must not depend on peers (Req 10.4): 0 gold pairs lie in a scope that is not a scope of the case, so the gold funds no peer scope.

## Anything that changes the plan

Each item says what is affected and what is recommended. "Decision: yes" means the user has to decide before work depends on it. These are recommendations only. `requirements.md`, `design.md` and `tasks.md` were not edited.

1. **M1 and M2, rounding.** Recommend one shared rounding helper that uses round-half-even, called by the Calculator and the CSV writer, with unit tests (5.125 becomes 5.12, 9.875 becomes 9.88). Decision: no (the gold decides). Add the mode to Req 3.5 and Req 5.6 at the next spec update.
2. **M2, cutoff rule.** Recommend `reported_on <= as_of` for every report table (outcome, secondary, ab_tests, video, ad_limits). Add a test where a report is published exactly on the as_of date. Decision: no.
3. **M2, snapshot selection.** Recommend grouping versions by (delivery, event) for outcomes, (delivery, metric) for secondary reports, and (scope, ad) for ad limits, then taking the latest `reported_on <= as_of`. Never sum versions. Add synthetic fixtures with restated values, since the gold cannot detect a wrong rule. Decision: no.
4. **M2, pending detection.** Recommend this rule: the status is `pending` when the latest visible version has a NULL count or numerator. Use `settles_on` only as the expected date. Replace the window-end test in Req 6.1 and Req 6.3. Decision: yes, because Req 6 and Property 9 need rewording.
5. **M2, net_value inputs.** Recommend the Request reader keep blank `outcome_value_usd` as null (Req 2.7) and the Evidence_Builder read per-ad contribution values from the question text (16 scored `net_value` rows are affected, plus 10 rows with an incentive cost). Only count terms published on or before as_of. The formula is outcomes x (value - incentive) - spend. Decision: yes (regex, language model, or both for the text reading).
6. **M2, gold number check.** Recommend the check runs on the 37 samples with the rules in items 1 to 4. State in its docstring that the gold has 1 delivery per entry, so pooling across deliveries needs its own tests. Decision: no.
7. **M3, choosing `ad_limits` rows.** Recommend: for each (scope, ad), keep rows whose `effective_on` and `reported_on` are both on or before as_of, then take the latest effective row (ties: latest reported). Rows with a later date are future windows. Decision: yes (confirm, because the gold cannot choose between date rules).
8. **M3, how caps combine.** Recommend the Allocator keeps a running total per scope. Each allocation is the smallest of: scope cap minus what earlier ads in the scope took, the ad limit of that (scope, ad) pair, the budget left, and `max_usd`. The result depends on order, so the Planner's order must be kept. Req 8.1 and Req 7.5 and 7.6 should say so. Decision: yes (spec wording).
9. **M3, eligibility and closed routes.** Recommend a Candidate is fundable only if its scope has `case_id` filled, `eligible = 1` and a scope cap above 0, and its (scope, ad) limit is not 0. Keep the reason text. Ignore `remaining_capacity` for dollar caps and show it as a fact only. Decision: no.
10. **M3, block bookings.** Recommend adding an all-or-nothing option to the Allocator (a candidate that can only take a fixed amount). 50 `ad_limits` rows and some scored questions describe indivisible blocks, and the gold has no example to test against. Decision: yes (how to represent and read the block price).
11. **M3 and M4, the `reason` text.** Recommend giving the Planner the reason text of each applicable `ad_limits` row (size-controlled). It carries creative rules, stock limits, future windows, superseded quotes and test prices. Decision: no.
12. **M3 and M6, candidate list.** Recommend building a Candidate for every ad-and-scope pair in the case's `eligible = 1` scopes (client ads only, with a first delivery on or before as_of) and defaulting `metrics_for` to all of them, as the gold does. Trim the `eligible = 0` pairs to a reason line. Decision: no.
13. **M4, language check.** Recommend splitting it: audience language from `case_scopes.language` (2 scopes have NULL, so report `unavailable` for them), and copy language derived from the text (the A/B `changed_element` text names language changes in 18 rows; otherwise use a script or stop-word check or a language model). Label copy language as derived. Decision: yes (Req 11.1 and 11.3 need rewording).
14. **M4, peers.** Recommend marking a peer by NULL `case_id` (with `ads.ad_source = 'peer'` as a cross-check) and dropping "archive" as a separate marker. For comparability, check what exists (event against `success_event`, audience text, `secondary_reports.window_days`, `measurement_definition` text) and report "cannot tell" for the rest. Decision: yes (Req 10.2 needs a third value for "cannot tell").
15. **M4, A/B isolation.** Recommend reading `changed_element` and `held_fixed` with a text step, since no field lists the factors. Group arms by (comparison_id, arm_id) and pool their deliveries. Keep only rows with `reported_on <= as_of`. Decision: yes (who reads the text, and how code verifies the count of varied factors).
16. **M4, test feasibility.** Recommend `available_for_test_usd = budget - sum(rollout allocations)` (Q10 is yes), `estimated_cost_usd` = arms x per-arm price + fees, and `fits_deadline` only when the request gives a result deadline. Prices and timing come from the question text or from `ad_limits.reason`. The brief's testing allowance stays unused, as in the gold. Decision: yes (confirm that the allowance is ignored; choose the extraction method).
17. **M4, dated terms in question text.** Recommend treating prices, shared caps and contribution values written in questions (for example "published and effective on 2026-12-15") as facts to extract and date-check against as_of. 24 scored requests contain an ISO date. The gold has no example. Decision: yes.
18. **M5, ffmpeg.** Recommend choosing one of: install ffmpeg on the machine; add `imageio-ffmpeg` as an optional extra (a third extra, beyond `dev` and `api`); or accept "frame unavailable" for videos. Images (60 files) work without any of these. Decision: yes.
19. **M5, video times.** Recommend using `segment_start_ms` and `segment_end_ms` as the original-video timeline (all fit inside the original file), formatting as `mm:ss`, and verifying the choice on one sample video before coding offsets. Do not pool segments across deliveries whose boundaries differ (`ad_13`, `ad_21`, `ad_23`). Creative lookups must not assume one ad per file. Decision: no.
20. **M6, evidence selection.** Recommend selecting evidence through case, then scopes (`case_scopes.case_id`), then deliveries (`delivery_report.scope_id`), then ads. 138 of 207 client ads appear in the scopes of more than one case, so never select deliveries by ad alone. Peers come in through NULL-case scopes and the ad's `campaign_id`. Decision: no.
21. **M1, models and repositories.** Recommend: nullable fields for `ad_copy`, `cta`, `case_id`, `region`, `device`, `os`, `language`, `age_band`, `eligible`, `max_spend_usd` on scopes, `interactions`, `video_starts`, `count`, `numerator`, `denominator`, `settles_on`, `measurement_definition`, `cta_clicks`, and `max_spend_usd` and `remaining_capacity` on ad limits; `media_path` as a list built from lines, with `''` meaning none; a composite key and `for_comparison` for `ab_tests`; `Decimal(str(value))` for REAL money; dates as `date`; a brief reader that scans files for the campaign ID. Decision: no.
22. **M1, Python version.** Recommend raising `requires-python` to 3.12 (and ruff and mypy targets), or writing generics with `TypeVar`. Decision: yes.
23. **M1, request reader.** Recommend parsing `180.0` and `180` as the same Decimal, keeping blanks as null, and sorting case IDs by their number. Decision: no.
24. **M7 and the spec.** Provider, models, prices and the Cost_Cap are still undecided (see the Open Items in `requirements.md`). M7 cannot start until the user decides. Recommend a spec update pass that applies the differences table before M2. Decision: yes.

## Open questions for the user

These are things only the user can decide. None is answered by the data.

1. **Provider, models, prices and cost cap.** The provider name, Cheap_Model, Strong_Model, Judge model, vision model, price table values and Cost_Cap per run are all undecided. See the Open Items 1 to 7 in `requirements.md`. No value has been invented here. M7 waits on this.
2. **ffmpeg.** Install it, add `imageio-ffmpeg` as a new optional extra, or accept "frame unavailable" for the 28 videos (plan item 18).
3. **Python floor.** Keep 3.11 and avoid the 3.12-only syntax, or move to 3.12 (plan item 22).
4. **Copy language.** Accept a derived copy language (script check, A/B text, or a language model), labelled as derived, or report copy language as `unavailable` (plan item 13).
5. **Testing allowance.** Confirm the brief's "Testing allowance" is ignored, as in the gold, and that `available_for_test_usd` is budget minus rollout (plan item 16).
6. **`ad_limits` date rule.** Confirm "both dates on or before as_of, latest effective wins" (plan item 7). The gold cannot decide it.
7. **Block bookings.** Decide how an all-or-nothing booking is represented and where its price is read from (plan item 10). The gold has no example.
8. **Text reading.** Decide how prices, dates, shared caps and contribution values in question text are extracted: patterns in code, a language model step, or both (plan items 5, 16 and 17).
9. **Spec edits.** Decide whether the spec files should be updated now, with the changes in the "Where the real data differs from the spec" table, or only when each milestone starts (plan item 24).
10. **Gold entries without spend.** The task text for this document says 4 of 270 gold entries lack `spend_usd` and `qualifying_outcomes`. The inspection files do not record that count. Decide whether an exact count is needed before M1 (the output models already treat both fields as optional).
