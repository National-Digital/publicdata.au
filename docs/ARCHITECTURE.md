# Architecture

The site takes a dataset a government already publishes under an open licence and serves it as
dated, versioned, schema-carrying files that never send traffic back to the source.

## The shape

```
register/**/<slug>.yaml source, fetch strategy, cadence, licence + evidence, attribution,
                       column allow-list, geometry, partition key, update class, period, status
pipeline/publicdata/
  fetch.py             adapters: file (a fixed URL, licence checked against the evidence page's
                       words), kiwis (Water Data Online series as one CSV), aihw (an AIHW data
                       page's newest listed file), zenodo (a concept record's newest version),
                       ckan-stack (many workbooks across packages as one table), ckan-resource (a file, zipped or not), socrata, opendatasoft,
                       arcgis-hub, arcgis-feature (a layer read in pages into one GeoJSON,
                       because the publisher offers no file) and ala (the Atlas of Living
                       Australia's search API: one query over named government providers,
                       sliced by load time and place because the API pages 100 rows to a
                       depth of 5,000)
  register_draft.py    a first register entry from a CKAN dataset URL, for review
  store.py             raw/<slug>/<YYYY-MM-DD>/<sha256>.<ext> + manifest, append-only
  updates.py           rolling sources and feeds: each fetch's change log by key, when a fetch
                       becomes a snapshot, and a feed's history of every row state
  periods.py           period labels (year, quarter, month, undated), the revision window and
                       the part size the grain is held to
  parts.py             a period table's parts, each written once it is finished
  normalise.py         CSV/XLSX/GeoJSON -> tabular model + Table Schema, allow-listed columns;
                       a point geometry becomes two fields, a zip yields its named member
  serialise/           pure functions: json, ndjson, csv, csv.gz, parquet, sqlite, duckdb, xlsx,
                       geojson, gpkg, geo.parquet, pmtiles, schema.sql, csvw, and arrow for
                       versions without the caps stamp; formats_for gives a version's set,
                       datapackage, dcat, llms.txt
  gate.py              fail-closed checks over dist/
  site.py              dataset pages, request pages, agency pages, from the same model
  figures.py           build-time figures: rows per year and rows per map cell, counted in
                       each version's data.parquet and drawn as inline SVG; a part year is
                       left out and named, a state with no located data is drawn hatched;
                       a register entry's chart block keeps the chart to the rows it names
                       and sets its colour and its measure
  topics.py            the topics a register entry files under; the home page's way in and a
                       page per topic listing what is served and what is coming
  brand.py             the mark, favicons, app icons, web app manifest, 1200x630 social cards
  hubs.py              copies each newest version to Hugging Face, Zenodo and Kaggle
  cost.py              each register entry's projected R2 growth and D1 rows written a year,
                       and the pull request check that holds a changed entry over budget
  cadence.py           the register's cadence text as versions a year, for the cost check
                       and the hubs
  __main__.py          register validate | draft | labels, fetch, build, gate, and the rest
```

## Rules that decide the code

1. The published site never fetches upstream. Every file in `dist/` is built from stored
   snapshots.
2. Nothing is derived. The build re-keys, re-types and joins on a declared key only, where a
   point's location against a named version of an ABS boundary layer counts as a declared key
   (the place spine). Joined columns are marked as joined in the schema. The build publishes no
   rates, rankings, thresholds, estimates or imputations, and never moves a publisher's
   coordinates. A database's views are the publisher's own scripts, kept in the register.
3. Suppression survives: a source cell such as "<5" becomes a null with a typed `suppressed`
   flag, never 0, 5 or a blank. An entry whose `markers` say what each of the publisher's tokens
   means also keeps the token of every cell it empties, in a `markers` column.
4. Ingest is an allow-list; unknown upstream columns are reported and held.
5. Licence is data. Every register entry carries a licence id, an evidence URL from the
   publisher's own statement, an attribution string and the date a person reviewed it
   (`licence.reviewed`). Every fetch reads the licence again and records where and when in the
   version's manifest, and the gate refuses a dataset whose licence is not open or has changed
   since review. A grant that is not Creative Commons is admitted only through
   `register/licences/`, which quotes the publisher on reproduction, adaptation, commercial use
   and attribution. Old versions stay up under the licence they were published under.
6. Versions are dated by source change and keep their content; unchanged hash, no version. A
   release makes a version of every changed fetch. A rolling source or a feed keeps every fetch
   that changed it, with a change log, and only some fetches become snapshots, the dated versions;
   the rest are served at `latest/` until the next one (see Update classes). The
   [Archive](#archive) section says how long they are kept and what may change.
7. Serialisers are pure functions of the model. Two builds of one snapshot are byte-identical,
   and CI proves it.
8. Every payload carries provenance: publisher, licence, attribution, source URL, fetch time and
   source hash.
9. Requesters are organisations, never people.
10. Every page and catalogue record says the publisher has not endorsed the site.
11. Every page meets WCAG 2.2 AAA, with dense data regions (tables, dataset listings, the
    explorer) held to AA for target size and type floor; `docs/ACCESSIBILITY.md` states the
    target, the checks and the exceptions. CI runs axe's AAA rules in both colour schemes and
    the house checks at three widths over the fixture build (`scripts/a11y.mjs`), and the
    gate holds every abbreviation in the site's prose to the glossary on the about page. A map is a PNG file under `maps/` in an `img` whose alt is worked
    out from the cells, with a vector SVG over it; no SVG embeds a raster, and every figure's
    label is derived from what it draws.
12. The site is held to Lighthouse targets on six kinds of page, mobile and desktop:
    performance 90 or more on the median of three runs, and accessibility, best practices, SEO
    and agentic browsing at 100, audit by audit (`scripts/lighthouse.mjs`). The pinned Lighthouse
    runs on demand against production or a preview (`lighthouse.yml`). A preview is served
    noindex, so the crawlability audit is held on production only, where `/d/qld-road-crash-locations/explore/` is exempt from it because it is noindex
    by design. A weekly PageSpeed Insights run holds production to the same targets with the
    Lighthouse Google ships, and opens an issue labelled `psi` when a page falls short on two runs
    in a row (`psi.yml`). Its API key is the secret `PSI_API_KEY` in the `psi` environment. A run
    the API refuses fails without opening an issue.

The decision records say why: [ADR 0003](adr/0003-nothing-derived.md) for rules 1 to 3 and 8 to 10,
[ADR 0001](adr/0001-licence-is-data.md) for rule 5, [ADR 0002](adr/0002-versions-are-kept.md) and
[ADR 0004](adr/0004-update-classes.md) for rule 6, [ADR 0013](adr/0013-deterministic-builds.md) for
rule 7 and [ADR 0019](adr/0019-accessibility-aaa.md) for rules 11 and 12.

## Licence gate

[ADR 0001](adr/0001-licence-is-data.md) records why.

| As found | Decision |
|---|---|
| CC BY 4.0, CC BY 3.0 AU, CC BY 2.5 AU, CC0 | publish, attribution in the publisher's own words |
| CC BY-SA | publish, outputs carry SA |
| an open licence with a condition of use (the Open G-NAF EULA: CC BY 4.0 plus a restriction on compiling addresses for mail) | publish, with the condition stated on the dataset page, the version pages and in every provenance header (`licence.condition`); the gate refuses a page that leaves it out; never copied to the hubs, since no hub can state it (`register.LICENCE_CONDITIONS`) |
| "Licence specified by agency" | hold as `assessing` until a human records evidence |
| not specified, blank | hold as `assessing` pending written confirmation |
| any ND, NC-ND, restricted | never; listed as blocked with the reason |

## URL contract

[ADR 0015](adr/0015-contract-only-grows.md) records why.

```
/catalog.json                        DCAT-AP JSON-LD over every live dataset
/requests.json                       every register entry with status and blocked reason
/d/<slug>/                           dataset page
/d/<slug>/datapackage.json           Frictionless envelope pointing at latest
/d/<slug>/schema.json                Table Schema
/d/<slug>/schema.xlsx                the same field list as an Excel data dictionary
/d/<slug>/in/<value>/                one page per value of place_field: its rows counted,
                                     drawn and linked; a WebPage about the dataset
/d/<slug>/versions.json              every version: date, as-at, rows, fields, hash
/d/<slug>/changes.json               consecutive diffs: row deltas and schema diffs
/d/<slug>/diff/<a>..<b>.json         diff between two consecutive versions
/d/<slug>/history.tar.zst            every version's parquet + manifest
/d/<slug>/latest/  -> /d/<slug>/v/<YYYY-MM-DD>/      302, max-age 300; a rolling source's or
                                     a feed's files are its newest fetch, served in place,
                                     max-age 300 (latest/ itself still redirects)
/d/<slug>/fetch/<fetch-date>/        that newest fetch's own folder, which latest/ reads
/d/<slug>/changes/index.json         a rolling source's or a feed's every fetch: date, counts,
                                     whether it became a snapshot and why
/d/<slug>/changes/<fetch-date>.json  one fetch against the fetch before it, by key
/d/<slug>/v/<date>/                  version page: kept and cited, noindex, not in the sitemap
/d/<slug>/v/<date>/data.{ndjson,csv,csv.gz,parquet,duckdb}     on every table version
/d/<slug>/v/<date>/data.{json,sqlite,xlsx}                       within their size limits
/d/<slug>/v/<date>/data.{gpkg,geo.parquet,geojson,pmtiles}        with coordinates or shapes
/d/<slug>/v/<date>/data.arrow        versions without the caps stamp only
/d/<slug>/v/<date>/by/<field>/<value>.json           where partition_by is declared
/d/<slug>/v/<date>/parts/<period>.{parquet,csv.gz}   where period is declared; a finished
                                     part may live under an earlier date, as the manifest says
/d/<slug>/v/<date>/history/<period>.{parquet,csv.gz} a feed's row states with first_seen and
                                     last_seen
/d/<slug>/v/<date>/manifest.json     source URL, fetched-at, SHA-256 of source bytes
/d/<slug>/v/<date>/source.<ext>      the bytes as fetched, served from publicdata-raw
/d/<slug>/v/<date>/SHA256SUMS        SHA-256 of every file, under its download name
/d/<slug>/openapi.json               OpenAPI for this dataset's query paths
/d/<slug>/explore/                   the explorer; ?view=<id> opens a saved dashboard
/d/<slug>/embed/                     the same dashboard in a frame, with the attribution
/api/v1/views, /api/v1/views/<id>    save and read explorer dashboards
/government/                         what a public servant needs before using the site
/llms.txt
/health.json
/current.json                        rolling sources and feeds: the fetch each latest/ holds and
                                     the name of its publisher's file
```

Dated versions are cached for a year. Every dataset page carries schema.org Dataset
JSON-LD.

## What every dataset gets

[ADR 0007](adr/0007-formats-each-version-carries.md) records why.

A register entry that passes `register validate` and has a stored version gets all of this from
the build, with nothing written by hand:

- the dataset page, its Markdown twin, schema.org Dataset JSON-LD and a catalogue record;
- one dated version per source change, which keeps its content, each with its files, its
  manifest, the publisher's own file and a diff against the version before. Every table version
  has Parquet, CSV, CSV (gzip), NDJSON and DuckDB. A table with coordinates adds GeoParquet as
  `data.geo.parquet` and a GeoPackage, and a polygon or line layer keeps its shapes in
  `data.parquet`, which is GeoParquet, with a GeoPackage and PMTiles vector tiles. The DuckDB
  file attaches read-only over HTTPS (the R2 function answers range requests), so a query runs
  against a version without a download;
- the formats that grow with the table, each written only while the version is within its
  limit. SQLite is written up to 500 MB of CSV, Excel up to 50 MB of CSV and 1,048,575 rows,
  JSON up to 50 MB of NDJSON, and GeoJSON up to a 100 MB file. The NDJSON and CSV are written
  first and their byte counts decide SQLite, Excel and JSON. GeoJSON is written and measured on
  its own bytes, because a layer's shapes are in no other text file, and dropped when it is
  over. Every writer is deterministic, so two builds of one snapshot make the same choice. The
  manifest records the byte counts as `measured_bytes` and each format left out with its reason
  as `formats_left_out`, the version and dataset pages say why the file is not there, and the
  gate refuses a version that publishes a left-out file or whose `measured_bytes` disagree with
  the files beside it. The set is fixed when a version is first built: a later build of a
  published version takes `formats_left_out` from its published manifest, so a changed cap or
  writer never adds or drops a format on a dated version. The caps apply to versions whose store
  manifest carries `"caps": 1`, which the fetch stamps on every manifest it writes. A version
  without the stamp keeps the set it was built with under the old row limits, Arrow included;
  Arrow is not written for any stamped version;
- partition files for each `partition_by` field;
- the query API over D1 for the newest versions, with OpenAPI at `/d/<slug>/openapi.json` and
  the query console on the dataset page, whose field values and first query come from the
  version's data.parquet;
- the explorer at `/d/<slug>/explore/` and its frame at `/d/<slug>/embed/`, whose first
  dashboard comes from the same field hints as the console;
- a figure band on the dataset page and each version page: rows per year, split by the same
  field the explorer colours by, and a map of the rows when they have coordinates. Each is a
  count of the rows in that version, worked out in the build from data.parquet. A year that
  ends after the version's as-at date (or its fetched date) is not drawn and the caption says
  so, so a chart never falls away at a part year. The explorer shows the same figures, dimmed,
  while it loads. The home page overlays the maps of the located crash datasets named in
  `HERO_MAP` and hatches each state none of them covers, so a state with no published data
  never reads as a state with no crashes.

### Databases

A register entry with `kind: database` is a publisher's release of several related tables, such
as G-NAF: an archive of delimited files, which `database.member_match` groups into tables by a
named pattern, each table with its own field allow-list, key and `references` (table.field), and
the publisher's views as SQL. A table's `until` ends it: versions from that date are built and
described without it, and earlier versions keep it. The build reads the archive a table at a
time through DuckDB, so a release of gigabytes builds within a few gigabytes of memory, and writes
one `data.duckdb` with every table, view, key and reference (and `publicdata`, `fields`, `tables`
and `relations` tables), one Parquet file per table under `tables/`, `schema.json` with every
table's Table Schema and keys, and `schema.sql` with the CREATE TABLE statements, references and views. A
database has no JSON, CSV, Excel or SQLite files, no partitions, no query API and no explorer; its
page lists the tables and shows how to attach the file from R, Python and DuckDB, and two versions
are compared table by table by row count. The DuckDB file's bytes are not reproducible, since its
storage lays out and packs its blocks differently on each write, and its length can differ too. CI
compares DuckDB files by content (`python -m publicdata.dbcheck`) and everything else byte for
byte, and no page or catalogue states a DuckDB file's size.

## Parquet profile

Parquet files follow one profile (`serialise/profile.py`,
[ADR 0008](adr/0008-parquet-is-the-base-format.md)), and say so in their footer: the key
`publicdata.profile` holds the profile version, now `1`, beside the `publicdata` provenance key. A
reader checks that key before it relies on the order, the sizes or the page index.

A published file keeps its bytes unless a correction rebuilds it
([ADR 0002](adr/0002-versions-are-kept.md)), so the profile reaches a version in one of two ways.

- A version's own files keep the layout its fetch recorded. `fetch` writes the register entry's
  layout (`profile.layout`: the profile version, `sort`, `key`, `lookup` and `int32`) into the
  manifest as `parquet`, and the version's data.parquet, data.duckdb, a layer's GeoParquet and a
  database's tables follow that record for good. A later edit to the entry, or a later profile,
  never changes them, so a profile writer is kept for every version that records it. A version
  whose manifest has no `parquet`, fetched before the profile, keeps the writer it was published
  with: 65,536-row groups, 64-bit integers, the publisher's order and no profile key. Its rebuilt
  data.parquet is byte for byte the file in R2.
- Every table version has a query copy under the current profile and register entry
  (`profile.query_key`, `_q/<slug>/<version>.parquet`), which the query engine reads. For a version
  whose layout is the current one the copy is its data.parquet, the same bytes; otherwise it is
  written again. See Hosting.

The profile itself:

- Order. Without `sort:` the rows keep the publisher's order. With it, the rows are sorted by the
  `sort:` fields, then the `key`, then each row's position in the source, so the order is
  complete and two builds agree byte for byte. Nulls sort last. DuckDB works out the order once
  per version, since it spills to disk, and every writer that sorts takes it. A sorted file
  records `sorting_columns` (the sort fields, then the key) in every row group.
- Scope. The sort applies to data.parquet and to what is made from it: data.duckdb, the history
  archive and a layer's GeoParquet. JSON, NDJSON, CSV, Excel, SQLite, Arrow, the partition files
  and the publisher's file keep the source order. The figures, the query console and the D1 load
  read data.parquet, so they see its order.
- Lookups. Each `lookup:` field gets a bloom filter in every row group, sized from its distinct
  values with a 1% false-positive rate, so an equality lookup can skip row groups when the sort
  serves another filter.
- Types. Each `int32:` field is written as INT32 in every version, whatever its values, so a field
  has one type across versions and parts. The fetch holds a new version whose values do not fit,
  with an error naming the field, and `register validate` checks a newly declared field against
  the stored versions whose source or built Parquet is at hand. A version that still does not fit
  stops the build. No other column is narrowed. The build reads INT32 back as 64 bits (`profile.widen`), so
  a diff or a format written from the Parquet sees the types normalise made.
- Encoding. Every column uses zstd, dictionary encoding and statistics. The page index (column
  and offset indexes) is written on sorted files only, since on an unsorted file it saves no work
  and multiplies the reads.
- Sizes. A row group holds 500,000 rows. A page ends at 10,000 rows or 8 MiB, whichever comes
  first, so long text and geometry stay in bounded pages.
  The tables of a `kind: database` release follow the profile without a sort.

`rows_sha256` hashes each row and sorts the hashes, so a new `sort:` never cuts a new version.
data.geo.parquet, the GIS download for a table with coordinates, is written by DuckDB's spatial
extension and is outside the profile.

## Update classes

[ADR 0004](adr/0004-update-classes.md) records why.

A register entry's `update` says how its source changes. Each class keeps rule 6, and every
snapshot is immutable for good.

- `release` (the default) is a dated edition: each changed fetch is a version, dated by the
  publisher's change. Every entry in the register today is a release. It is checked weekly.
- `rolling` is a table the publisher sends whole each time. It is read weekly. Each read is
  compared with the newest fetch by `key`, and a read that changed nothing outside the entry's
  `volatile` columns (an `updated_at` the publisher restamps, say) is no fetch at all. A changed
  read is stored as a fetch, dated by the day it was read, with its change log beside its
  manifest (`store/<slug>/<date>/changes.json`): rows added, removed and changed by key, the keys
  of each (up to 10,000 of each kind), the periods it touched and the finished ones among them,
  which are its revisions. It refreshes `latest/`. It becomes a snapshot, the dated version the
  site publishes, when it is the first fetch, when it revises a finished period, when more than
  5% of the previous fetch's rows changed, when a period has closed since the last snapshot, or
  when it is the first change of a month. A read in a later month or period that finds the table
  as a fetch that is no snapshot left it makes that fetch a snapshot where it stands, judged by
  the fetch's own date: it was the last change of its month (`month-end`) or before its period
  closed (`period-end`). Its manifest gains `"snapshot": true` and the reason under its own date,
  and its change log, already published, is left as it was. `updates.cut` and `updates.closing`
  hold the rules. Each fetch records the class in its manifest (`update`), and a version flags
  revisions by the class it was fetched under, so changing an entry's class leaves its versions
  as they are.
- `feed` is current state only, read daily. It follows the rolling rules and keeps one more
  table: every state a key has held, with the first and last fetch that held it (`first_seen`,
  `last_seen`), without the volatile columns. The fetch keeps it beside the source as
  `history.parquet`, and each snapshot and `latest/` publish it split by period, with
  `history/schema.json` marking `first_seen` and `last_seen` as computed by this site
  (`publicdata:derived`, as a joined column is): they are the dates the site first and last read
  the row in that state, and the dataset page says so. A state the
  feed no longer holds keeps the date of the last fetch that held it, and one that comes back
  starts a new row. States are compared on the columns both sides hold, so a column that stops
  being volatile joins the history with nulls for the rows before. An empty read is a state
  too: it is a fetch, its change log removes every row and its history closes them. Every read
  writes `read.json`, the day it read and the fetch it found, which `store push` puts in
  publicdata-raw at `<slug>/read.json` beside the feed's folders. It never goes into git, so a
  quiet day opens no pull request. The build pulls it as it pulls `history.parquet`, and
  `latest/`'s history carries the rows the newest fetch held to that read; latest's cache key
  takes the read. A record that is missing, or that names a fetch the checkout does not hold yet,
  is not taken, and `last_seen` stops at the newest fetch. A quiet read reaches `latest/` at the
  next deploy. A feed always has a period.

The manifest of a fetch that is no snapshot says `"snapshot": false`, and a snapshot's says
why it was cut (`cut`). Both kinds stay in the raw store. `latest/` of a rolling source or a
feed is its newest fetch built whole, every format and its parts, under `d/<slug>/fetch/<date>/`
named for that fetch. `current.json` names the fetch and the publisher's file of each such
dataset, and the `/d/` function serves `latest/<file>` from that folder, on Pages or in R2,
with a five-minute cache and the dated file name to save it as; `latest/source.<ext>` comes from
the raw store. A file an older fetch wrote is never served again, and while a deploy is half out
the old `current.json` keeps pointing at the old folder. A release's `latest/` still redirects
to its newest dated version, and `latest.json` names every dataset's newest snapshot, which the
query API, the catalogue and the hubs read. The older `source.feed: true` is a release read daily,
one version per day it changed; `update: feed` replaces it and an entry may not give both.

Each read is compared with the newest fetch the checkout holds, so the fetch holds a rolling
source or a feed back (`fetch --hold`) while an earlier fetch of it waits in an open pull
request. The gate checks that every change log was compared with the fetch just before it, so a
log that skipped one is never published.

## Periods

[ADR 0009](adr/0009-period-partitions.md) records why.

`period: {field, grain}` names the date field (or an integer year with grain `year`) and the
grain: `year`, `fiscal` (the July to June financial year), `quarter` or `month`. A fetch records
the register's period in its manifest, and a version is split by the period its own manifest
names. Adding a period to an entry with history therefore changes none of its versions: the
next fetch is the first one split.

A table whose rows carry their own date needs a period once its newest version is over 100 MiB of
Parquet or 5 million rows, and a feed always does. The grain is the largest that keeps each
part's Parquet at or under 100 MiB. The gate holds both rules: a dated table over the threshold
whose register entry has no period fails, unless `gate.PERIOD_PENDING` names it with the change
that will split it, and the newest version's grain fails when a part is too large or the next
longer grain would still fit.

Each part is `parts/<period>.parquet` and `parts/<period>.csv.gz` under the version, named
`2025`, `2025-26`, `2025-Q1` or `2025-01`, with four-digit years and an `undated` part for rows
that have no date. Every part carries the provenance header with the period it holds, and every
part follows the Parquet layout the version's manifest records (its sort, lookup and INT32
fields), so every part of a version has the same column types. `revision_window`
(default 2) counts the open periods: the current one and the one before. An older part is
finished. A finished part is written once: a later snapshot whose rows for that period are the
same, volatile columns included, and whose column types are the same does not write it again,
and its manifest points at the earlier version that holds the file. A part is marked `revised`
when the change logs since the snapshot before name its period as revised, which is the same
list the manifest's `revised` holds; for a version fetched as a release, which keeps no change
log, a finished part whose rows outside the volatile columns differ from the snapshot before's.
The two ways never share a cache key. A feed's history
parts change whenever a current row's `last_seen` moves, and are never called revisions. The
undated part is never finished. Which parts a version reuses depends on the snapshot before it,
so a version's cache key takes that snapshot's key and the revisions logged since, and a cold
build lays the parts out as a warm one does. Each part is digested and written on its own, so a
version's parts are separate build units.

`data.<ext>` of a split table is the whole table, written beside the parts while the parts'
Parquet adds up to 100 MiB or less and the table has 5 million rows or fewer. Past that, the version
is its parts and `data.duckdb`, which holds a `parts` table naming each part's URL and a
`records()` table macro that reads every part's Parquet over HTTPS when it is called
(`records(files := [...])` reads the parts named). `"whole": false` in the manifest says so. Such
a version has no console, explorer or pages by place, since each reads one whole file; its
dataset page says so, and says when the query API serves it from its parts, and `llms.txt` lists only the files it has. The gate fails a table
dataset's page that has no query console and gives no reason. A diff or the history archive
reads the parts back, and so do the pages: their figures, sample rows and the home page map
read the parts joined into one Parquet file outside the built tree. The explorer stays on the
newest version published whole and says so. The hubs take one table, so such a version is not
copied, each hub keeps the newest whole version, and the dataset page names it. Either way there
is one dataset page, and it lists the newest snapshot's parts.

## Explorer

`/d/<slug>/explore/` loads DuckDB-WASM and Perspective, downloads one dated version's
data.parquet, loads it into an in-memory table and draws a Perspective workspace over it:
panels, drag layout, master and detail cross-filtering, chart types, and export of any panel as
CSV, JSON, Arrow or PNG. Every chart is a DuckDB query in the browser, so the explorer puts no
load on the query API and has no rate limit. Integer fields that fit 32 bits are written as INT32
under the Parquet profile; the explorer still casts them to INTEGER, which leaves a profile file
unchanged and keeps an older file's BIGINT columns showing as integers in Perspective.

The whole dashboard is the URL fragment: the workspace JSON, deflated and base64url-encoded, plus
the version when it is not the newest. "Save a short link" posts it to `/api/v1/views`, which
checks the dataset and version exist and the settings are ones the viewer knows, and stores it in
the private votes bucket under `dash/<id>.json`, where the id is a hash of the content. A saved
dashboard never changes and is cached for good. `/d/<slug>/embed/?view=<id>` shows it in a frame
with the attribution and a link back; it is the only page that may be framed.

The libraries come from `package-lock.json`. The build copies the files the browser loads under
`/static/vendor/<hash>/`, where the hash covers every file, so a library upgrade is a new path and
never meets a cached copy of the old one. DuckDB's WASM binary is gzipped to fit the Pages file
limit and inflated in the browser. Parquet support is a DuckDB extension, which the build fetches
at a pinned version and SHA-256 and serves from the same tree. The explorer pages, the frame and
the vendor tree carry their own Content-Security-Policy with `'wasm-unsafe-eval'` and `blob:`
workers; every other page keeps the site policy. The gate fails an explorer page whose vendor
files or Parquet are missing.

What shapes the defaults is the register: field types, `key` and `partition_by`. A table keyed by
several fields with a count field is charted as the sum of that count; any other table counts its
rows. A text field with 2 to 30 values becomes the master bar chart; a date field, or an integer
field named for a year, becomes the trend. A dataset whose Parquet is over 100 MB gets no explorer,
because the explorer holds the whole file in the browser.

## Archive

[ADR 0002](adr/0002-versions-are-kept.md) and [ADR 0003](adr/0003-nothing-derived.md) record why.

This site is the version history the portals do not keep. The archive role has its own rules.

- Every version is kept indefinitely. A version is never deleted, including when the publisher
  withdraws or replaces the source file, and its source bytes never change. Its converted files
  are rebuilt only to correct a fault in our conversion or in the publisher's attribution, to
  comply with the law, or when a publisher asks for removal, and the change goes in the
  version's notes. A file is removed only for a legal takedown or a publisher's request to
  remove its dataset, and the version's `tombstone` keeps the manifest and hash on record.
  [CORRECTIONS.md](CORRECTIONS.md) sets out the steps for each.
- History is backfilled. Where a portal still lists earlier releases as separate resources,
  each becomes a version dated by the release's own as-at date, with `backfilled: true` in
  its manifest. A `ckan-resource` entry turns this on with `source.backfill_from`.
- Raw bytes are kept for every version in the R2 bucket `publicdata-raw`, and a `history`
  branch in git holds every manifest and diff report, so the archive can be rebuilt from
  either. R2 keeps no earlier copies of an object, so the push keeps the bucket append-only:
  `publicdata store push` skips any object that already exists under a version whose manifest
  is committed, and it takes no option to replace one.
- A joined version keeps the boundaries it was joined to. Each fetch of a dataset with `enrich`
  records in its manifest (`spine`) the version of each ABS layer it joins: the newest that `main`
  held when the fetch run began, never one fetched in the same run, since each jurisdiction's
  pull request merges on its own. Every later build joins the version to exactly those. A version
  whose manifest records no `spine` was fetched before its dataset was joined and is built
  unjoined. Once a dataset has a pinned version, every later fetch records `spine`: its pin, or
  `[]` when the entry no longer has `enrich`, so removing `enrich` also reaches only versions
  fetched after it. A later fetch that records no `spine` at all, as a fetch on older code would,
  fails the build and the store test.
- A new or re-issued version of a layer, a new ABS edition or an edit to `enrich` reaches only
  versions fetched after it, even when the ABS withdraws a layer version as wrong: that is the
  publisher's error, like any revised source, so earlier versions keep the join they were built
  with and their pin says which layer version that was. The legal and removal grounds above apply
  to them as to any version. The dataset's pages and `schema.json` follow its newest version.
  Every joined dataset moves to a new edition in one pull request, so their newest versions share
  one edition's codes.
- `/places.json`, which the clients' boundary join reads, names each layer's newest version and
  its GeoPackage, and under `joined` every layer version a served version is pinned to. The
  clients join to the newest; a version's own pin is in its manifest.
- Any two versions can be compared: `/d/<slug>/diff/<a>..<b>.json` lists added, removed and
  changed rows by the declared key, and field-level schema differences. `changes.json` is
  the same for consecutive pairs.
- A rolling source or a feed keeps every fetch that changed it, snapshot or not, in the raw store
  with its change log, so the archive holds the dated versions and every state the site read
  between them. `/d/<slug>/changes/` publishes each fetch's log. A finished period's part is kept
  once and named by every later snapshot that holds the same rows.
- `versions.json` per dataset lists every version with date, as-at, row count, field count,
  source hash and encoding. `/d/<slug>/history.tar.zst` bundles every version's data.parquet
  and manifest for offline use.
- Publishers can cite a version URL knowing it will resolve to the same data in ten years.

## Hosting

[ADR 0010](adr/0010-hosting-on-cloudflare.md) and
[ADR 0011](adr/0011-files-stored-at-their-url-paths.md) record why.

Pages are served by Cloudflare Pages (project `publicdata-au`) and data by R2.
`publicdata.com.au` and `publicdata.net.au` redirect here. After the build, `publicdata
split --versioned` moves every file of a dated version, its page included, and anything over the
Pages per-file limit, into a tree that is pushed to the R2 bucket `publicdata-dist` at the same
key as its URL path. Dated keys are written once; a mutable key such as `history.tar.zst` is
rewritten when its SHA-256 changes. `_routes.json` runs the function only on `latest/`, dated
version and fetch trees, diffs, change logs and the history archive, so a dataset page and its
JSON are served as Pages files; split refuses a large file no route reaches. Each data file it
serves saves under a name it gives in `content-disposition`, and no page, folder, diff or index of
versions gets one. The name is `<slug>_<version>` and the file: `data.csv` is
`<slug>_<version>.csv`, a period part adds its period (`_2022.parquet`, `_undated.parquet`), a
feed's history part `_history_` and its period, a file under `latest/` or `fetch/` the fetch's
date, a change log its fetch's date (`_changes.json`), the change log index none, and the history
archive the newest version `latest.json` names. `download_name` in site.py and
`functions/_download.js` hold the rule, tied by `pipeline/tests/fixtures/download_names.json`,
and the dataset page's script takes each format's suffix and the date `latest/` serves from the
build. The Pages Function under `functions/d/` serves a static file
when Pages has it, redirects `latest/` from `latest.json`, and otherwise streams the object from
R2 with a sized HEAD and immutable caching.

### Pages file cap

A Pages deployment may hold only so many files, and the account's plan sets how many: 20,000 on a
free Cloudflare plan and 100,000 on paid ones. `publicdata pages-cap` reads the figure from the
`max_file_count_allowed` claim in the project's upload token, as wrangler does, and takes 20,000
when the token states none. The deploy hands it to `split --max-files`, which puts the count of
files left for Pages beside the cap in the deploy's summary and warns from 80% of the cap. Above the
cap, split fails the deploy before anything is published. When the token cannot be read, `pages-cap`
prints nothing and fails, and the deploy raises a warning that the cap was not read. The summary
then shows the count on its own, and the deploy goes ahead without checking it, since Pages may well
accept it. A preview keeps the version files of the versions it builds on Pages, so its count runs
ahead of production's and it warns first. Near the cap, either the account moves to a plan that
allows more files or the place pages are served from R2
([ADR 0010](adr/0010-hosting-on-cloudflare.md)).

### Gzip at rest and byte ranges

A dated text file (CSV, NDJSON, JSON, GeoJSON, `schema.sql` and any other text over 1 KB) is
stored in R2 gzipped: deterministic gzip at level 6 with no name and mtime 0, marked
`Content-Encoding: gzip`, with the decoded size and SHA-256 as metadata (`size`, `sha256`).
`dist-push` gzips them on upload, with botocore's checksums set to `when_required` so that an
upload is never marked `aws-chunked`; readers still treat Content-Encoding as a list of tokens.
The query layer's files under `_q/` are never gzipped. The function sends the stored bytes with
`Content-Encoding: gzip` to a client that accepts gzip, which it reads from
`request.cf.clientAcceptEncoding` because the runtime always asks for gzip itself, and decodes
them with `DecompressionStream` for any other client. Such a response drops `no-transform`, so the
edge, which caches whichever encoding it was sent first, can decode it for a client that cannot.
A HEAD gives the size of what a GET would send.

Byte ranges are offered on Parquet, DuckDB, SQLite, Arrow, Excel, GeoPackage, PMTiles,
`data.csv.gz` and the publisher's file, which are stored as written. A range asked of a CSV,
NDJSON, JSON or GeoJSON file is answered 200 with the whole file and `Accept-Ranges: none`, which
a range client reads as a server without ranges. A reader that scans lazily or seeks, such as
polars `scan_csv` or `scan_ndjson` or an fsspec file opened over HTTP, should read `data.parquet`
or `data.csv.gz` instead.

A version's `data.csv.gz` is the CSV gzipped the same way, so `dist-push` stores no separate copy of
it once the CSV is stored gzipped: the function serves `data.csv.gz` from the stored CSV's bytes as
`application/gzip`, with no `Content-Encoding` and with byte ranges. A replace writes an existing
`data.csv.gz` again, because the function serves a stored key before the alias. Versions pushed
before this keep their own `data.csv.gz`. `publicdata r2 restore-gzip` rewrites the text files
stored before this in place. It checks every object's hash before and after, makes both the rewrite
and any rollback conditional on the ETag it read, so a deploy writing the same key is never undone,
is a dry run from the listing unless given `--apply`, and skips what is already gzipped;
`--dedupe-csv-gz` also deletes an old `data.csv.gz` whose bytes the gzipped CSV now holds. A
deployment whose function predates gzip at rest serves these objects wrongly, so once they exist a
Pages rollback past that deploy, or a preview from a branch without it, is unsafe. `publicdata r2
shared-report` counts the bytes that storing identical dated files once would save, reading the
bucket only; [ADR 0011](adr/0011-files-stored-at-their-url-paths.md) records the measurement and why
that waits.

### Withheld files, query copies and large files

A dataset missing from `latest.json` (the register withheld it)
answers 410 for every file R2 still holds, `latest/` included, and so does each path in
`withheld.json`, the publisher's files of each version an entry's `source_withheld` covers, which
the build stops writing but R2 kept. The `/d/` function also refuses the raw store's copy when the
version's manifest has `source_withheld`, so that does not depend on `withheld.json` being read.

The checks above belong to the code a deployment was built with, and every deployment, a preview
or an older production one, reads the same `publicdata-raw`. So a withheld version's publisher's
file is kept at `_withheld/<slug>/<version>/source.<ext>`, a key no deployment's `/d/` function
can form, since each reads `<slug>/<date>/source.<ext>` alone. `store push` writes it there and
nowhere else. `store pull` reads it there, and from the ordinary key while it has not been moved.
`publicdata store withhold-move` lists the files still at an ordinary key, and with `--apply` it
copies each one, checks the copy against the manifest's SHA-256 and deletes the original.
`dist-push`, which is how every manifest reaches R2, and `store push` upload nothing while a
committed, withheld version has a file at its ordinary key.

Query copies (`_q/<slug>/<version>.parquet`) go to `publicdata-dist` alone:
split moves every one into the R2 tree whatever its size, no route or page reaches them, and
nothing links them. They are stored as plain bytes, never gzipped, so a reader can take byte
ranges. Beside each copy R2 holds a record of the layout it follows
(`profile.layout_key`, `<version>.layout.json`), and the push lists `_q/` alone to read them. A
missing copy is uploaded, which is how the versions published before the profile get theirs on
the first deploy after it, and a later profile writes beside them (`<version>.p<N>.parquet`). A
copy whose record names the entry's current layout is never uploaded again; one whose record
names another is, so an edit to `sort`, `lookup` or `int32`, which builds the entry's versions
again, reaches every version's copy on that deploy. The record is written after the upload, so
it never names a layout the copy does not follow. A copy written before the records were kept,
or one that cannot be read, is judged from its footer (`profile.follows`) and gets its record
once the push's checks pass. The push stops before any upload when a copy in the tree does not
follow its entry's layout. The gate
wants every table version's query copy in the tree or among the files a cached build left out,
and `dist-push --expect` wants each of those in R2 under a record of the entry's layout, so a
cached version is never published beside a copy in another layout. A version written as parts
alone has no query copy, and `latest/` is no version. For a dataset `current.json` names, a
file under `latest/` is its newest fetch, served from Pages or R2 in place with a five-minute
cache. The edge caches nothing over 512 MB
and, until it learns a file is too large, answers a byte range with the whole file, so a dated
file over 500 MB is redirected to its URL with `?edge=bypass`; a zone Cache Rule placed after
"Dated version trees" bypasses the cache for that query, and without it large files fall back to
the edge's behaviour. A version's page comes from R2 as well,
with the site's security headers from `/static/page-headers.json` and a five-minute cache,
because it says whether it is the newest. Pull-request previews skip
`--versioned`, because they never write to R2.

### Markdown at a page's URL

[ADR 0021](adr/0021-markdown-twins-and-content-signals.md) records why.

Every page but a dataset's embed page has a Markdown twin at `index.md` beside it. `_routes.json`
also runs `functions/_middleware.js` on any `.md` path.
It serves a file Pages has as it is, and sends a guess such as `/x.md` or `/x/index.html.md` to
`/x/index.md` with a 308 when that twin exists. It passes the function routes straight on. It never
builds a redirect from a path that could name another host, such as `//host/x.md`, and the
redirect's `Location` is a path on this site. `_headers` sends
`Content-Signal: search=yes, ai-input=yes, ai-train=no` with every `.md` file Pages serves.

A request for a page that names `text/markdown` in its `Accept` header gets the twin at the page's
URL. Zone rules do this before the request reaches Pages, and a maintainer applies them by hand in
the dashboard under Rules, Transform Rules. A rule's `wildcard` operator matches the whole path,
and its `*` crosses slashes, so each function route is excluded as it is written in `ROUTES` in
`site.py`. A route that names a file has no page and is left out. The embed pages are excluded as
well, since they have no twin. A test holds these rules to `ROUTES` and to the built pages.

Add a URL Rewrite Rule that rewrites the path dynamically to `concat(http.request.uri.path,
"index.md")` when the incoming request matches this expression:

```
(http.request.method in {"GET" "HEAD"}
 and any(lower(http.request.headers["accept"][*])[*] contains "text/markdown")
 and ends_with(http.request.uri.path, "/")
 and not (http.request.uri.path wildcard "/api/*"
   or http.request.uri.path wildcard "/mcp/"
   or http.request.uri.path wildcard "/d/*/latest/*"
   or http.request.uri.path wildcard "/d/*/fetch/*"
   or http.request.uri.path wildcard "/d/*/v/*"
   or http.request.uri.path wildcard "/d/*/diff/*"
   or http.request.uri.path wildcard "/d/*/changes/*"
   or http.request.uri.path wildcard "/d/*/embed/"))
```

Add a Response Header Transform Rule that adds `Vary: Accept` when the response matches this
expression:

```
(ends_with(raw.http.request.uri.path, "/")
 and not (raw.http.request.uri.path wildcard "/api/*"
   or raw.http.request.uri.path wildcard "/mcp/"
   or raw.http.request.uri.path wildcard "/d/*/latest/*"
   or raw.http.request.uri.path wildcard "/d/*/fetch/*"
   or raw.http.request.uri.path wildcard "/d/*/v/*"
   or raw.http.request.uri.path wildcard "/d/*/diff/*"
   or raw.http.request.uri.path wildcard "/d/*/changes/*"
   or raw.http.request.uri.path wildcard "/d/*/embed/"))
```

The rules read no quality values, so any `Accept` that names `text/markdown` gets Markdown, even
`text/html;q=1, text/markdown;q=0.1` or `text/markdown;q=0`. A wildcard such as `*/*` names no type,
so a browser always gets HTML. A dated version's page is excluded and answers in HTML, since a
zone Cache Rule caches that tree. The rules belong to the zone, so a `pages.dev` preview has no
negotiation. The twin keeps its own `ETag` and its headers from `_headers`, and a rewritten request
is one Functions invocation, since `/*.md` runs the middleware. The two rules count against the
zone's Transform Rules allowance, which is 10 on the Free plan.

## Build and deploy

[ADR 0013](adr/0013-deterministic-builds.md) and [ADR 0014](adr/0014-build-cache-in-r2.md) record
why.

### Build cache

A version built once is not built again while its inputs are unchanged: its source, its register
entry, its manifest and the rebuild numbers. The build code is not among them. The deploy keeps
a build cache in the R2 bucket `publicdata-build-cache` (`publicdata cache pull|push`), apart from
the raw store so that no credential the fetch runner holds can write it. It holds for each version
only its small files: the manifest, the schema and the SQL. Its other files were pushed to `publicdata-dist` by
the deploy that built them, so a cached build lists them in `absent.json` instead of writing them,
the gate counts them as present, and `dist-push --expect` stops the deploy if R2 lacks any of
them or holds one of their query copies in another layout. The Parquet a diff, the history archive or a page reads is read back from
`publicdata-dist` when needed (`build --published`). The build never reads a data.sqlite: its
figures, query console and D1 load query the Parquet through DuckDB (`records.connect`), as a
view shaped like the SQLite file's records table, with SQLite's tie order, NaN read as null and
parameters compared as SQLite's column affinity would (`Records.param`). Its rowid is the row's
place in the Parquet, and floats are summed in that order as SQLite sums them, so the pages come
out as they did from SQLite for an entry in the publisher's order; for a sorted entry the order is
the sorted one, and a float total can differ from data.sqlite's in its last digit.

The cache key splits in two. A version's entry is named by its inputs (`build.version_key`):
the register entry as `cache.entry_key` reads it, which is the fields in its repr that differ from
their defaults, so a field added to the register changes no key; the manifest; for a joined
dataset, the source its manifest pins for each spine layer and that layer's register entry, its
rebuild number among it, while the pin itself is left out of the manifest part (`keyed_json`);
for a dataset with geometry or a spine join, the installed DuckDB spatial extension, which the
deploy's plan records and every later job checks it also has
(`PUBLICDATA_SPATIAL`); for a database, `database.py`, which only G-NAF runs and which no sample
can afford to build (`cache.KIND_MODULES`); and `cache.environment_key`, which holds the global
rebuild number `cache.REBUILD`, the JSON and GeoJSON writers that also make the partition files,
and the Python, SQLite and library versions. The register entry includes its licence's title, URL
and condition, which come from the grant files in `register/licences/` and go into every header. Because a field at its default is left out,
changing the default of an existing field needs `REBUILD`, and the plan job fails a change that
edits one without it (`verify plan --before`). The rest of the build code is left out, so an edit to it reuses every
version. An edit that changes a version's bytes raises `rebuild` in the register entry of each
dataset it affects, or `REBUILD` for every dataset. Either moves the versions' keys and with them
the keys of their diffs and history archive, which are named by the keys of the versions they
come from. Each writer under
`serialise/writers/` has a key of its own (`cache.writer_key`), recorded in the entry per format.
A format's key reads every writer module its entry in `WRITERS` calls and the writer modules those
import (`cache.writer_files`). The Parquet writer of a table and of a shape layer are keyed apart
(`serialise.WRITER_VARIANTS`), so an edit to the GeoParquet writer rewrites only the shape layers.
A writer added or changed does not invalidate an entry: the build reads the version's rows back
from the cached Parquet, the way the diff does, writes only the files whose writer the entry has
not seen, and records them. A sorted version's Parquet no longer holds the source order, so its
cache entry keeps that order beside the record (`order.parquet`, written before it), with the SHA-256 and size of the
Parquet it belongs to. The build puts the rows back in it before it writes a format that keeps the
publisher's order, and only when the Parquet it read back is that very file and carries the
profile key and its sorting columns; otherwise the version is built again from its source.

The query copies are outside the cache: a cached version's copy is listed as already published. A changed Parquet writer, or a change to the JSON and
GeoJSON writers that also make the partition files, rebuilds the version from its source. The
Parquet profile is build code like the rest: a change to it that alters a data.parquet or a query
copy raises a rebuild number. A format the build writes into a reused version is made from the
Parquet the site already serves, and the entry records that file's SHA-256 beside each one. A capped version keeps its recorded format set
through either, and a rewritten NDJSON, CSV or GeoJSON has its new size recorded in the
manifest. A format left out by its cap is never published: SQLite, Excel and JSON are not
written, and GeoJSON is written only to be measured and is deleted before the version is
cached, so none of them is in the entry or `absent.json`. The limits live in
`serialise/__init__.py` and apply only to versions built for the first time. The
determinism job proves this by building the fixtures with a subset of formats into a cache and
then with every format, and comparing the result with a plain build (`build --formats`).

The cache is saved only after the R2 push succeeds, each entry's record after its files,
and the last push of a deploy to main notes the entries its build pruned in `.unused.json`.
An entry is deleted, its record first, only once it has stayed unused for a day, so a preview
that listed it before main stopped using it still finds it whole. Source bytes are
pulled only for versions the cache does not hold. A deploy dispatched with `replace` builds
without it, plans every dataset, and purges the versions it rewrote and their query API answers
from the edge cache (`publicdata purge`), which otherwise serves a dated file as immutable for a
year. The purge needs the `CLOUDFLARE_PURGE_TOKEN` secret, with Zone Read and Cache Purge on the
zone.

### Checksums and signing

Every dated version in R2 carries `SHA256SUMS`, one `sha256sum` line per file under the name the
site saves it as (`site.download_name`), so `sha256sum -c --ignore-missing SHA256SUMS` checks a
download (`shasum -a 256 -c` on a Mac). The build never writes it, so the cache key does not cover
it. A production deploy runs `publicdata checksums` straight after the Pages deploy. It lists each
dataset's versions in R2 and writes the list for any version that has none. The hashes are the
SHA-256 that `dist-push` stores with each object, so no data file is read back. A source file served
from the raw store takes the SHA-256 its `manifest.json` records. A version with a file stored
without a hash is skipped and reported. The step may fail without failing the deploy, since the next
deploy catches up. The list is part of its version ([ADR 0002](adr/0002-versions-are-kept.md)), so
it is written once and served like every dated file, as immutable for a year. Only a `replace`
dispatch makes it again. The step deletes the replaced version's list before it writes the new one,
so a run that stops leaves no list for the next deploy to write, and it runs before the purge, which
then drops the old list from the edge with the other files. Outside a replace, a file R2 holds that
is newer than its version's list breaks the rule that dated files never change. The step names each
one in a `::warning::` and leaves the list as it is. A file stored again with the SHA-256 its line
already holds, as a file compressed at rest would be, passes without a warning. A deploy of main
signs the lists it wrote with one GitHub artifact attestation (`--subjects`, then
`actions/attest-build-provenance` in a `sign` job of its own, since the deploy job also runs a pull
request's code). `gh attestation verify SHA256SUMS --repo National-Digital/publicdata.au
--source-ref refs/heads/main` ties a list to a run on main, which a pull request's run cannot sign
as. An attestation takes at most 1,024 subjects; a deploy signs the first 1,024 and warns. The
Checksums workflow, run by hand, writes any missing list across R2 (`--all --download`) and signs
every list again (`--resign`) in parts of 1,024. It never rewrites a list that exists. It fills in
versions that have no list and catches up after a failed write or signature.

### Shards

One runner's disk cannot hold a build of every version at once, so the deploy builds in shards.
A plan job lists the versions the cache cannot serve, those with no entry and those a writer
would grow (`publicdata shards`), and packs their datasets by source bytes into at most four
shard jobs; a dataset larger than a share builds alone, and a few small changes build in one job.
Each shard pulls only the cache entries its datasets key to (`cache pull --only`), builds its datasets without pages (`build --no-site`, `gate --versions-only`), pushes their dated files to R2 (`dist-push --dated-only`) and
hands over the cache entries it wrote. On a pull request it also hands over the version files the
preview serves from Pages and the Parquet of those over the Pages limit; the other files over the
limit stay in the shard, whose gate has checked them, since a preview never publishes them. The
deploy job then builds the whole site from the cache those entries filled, links the handed-over
files in with `build --built`, and pushes the pages. A deploy therefore takes about as long as its largest
dataset takes to build.

### Checking a code change

Because the build code is not in a version's key, the deploy checks a change to it against real
versions. The plan job lists the files the change touches since its base, which for a pull
request is the branch it targets and for a push to main is the last release tag. Only a deploy
that passed the check cuts a tag, so a change whose deploy failed or was cancelled while it waited
is checked again by the next push. When one of the files is a module the build imports outside the
keyed format writers (`cache.code_files`), it picks a sample of datasets
(`publicdata verify plan`). The cheapest dataset of each stratum comes first, where a stratum is a
combination of kind, adapter, file format, geometry, spine join, sort, partitions, wide or unpivoted
reading and suppression; others follow in an order a seed picks, up to 300 MB of source. The seed is
the base's commit and a hash of the code diff, so a retry or a later push draws the same sample
until the code changes or a release moves past it. Of each dataset the check builds the newest
versions whose source fits in 60 MB, and always the newest. One dataset whose newest version alone
is over 60 MB is added by the same seed, so the largest are checked in turn. Every dataset whose
`rebuild` the change raises is added too: two changes that raise the same number merge without a
conflict, and the later one is then compared with the entries the earlier one built. The plan
prints the strata no sampled dataset covers. The spine layer versions a joined dataset pins are
pulled beside it and not counted, so the join is checked whenever a joined dataset is drawn. A
verify job builds those versions of each from its source with the new code
and compares it with the cache entry a deploy would reuse, file by file through the SHA-256 the
entry records, its query copy among them and data.duckdb through a digest of its tables, rows in
their stored order, constraints, comments, block size and storage version, and compares the diffs
between them and, when every version was built, the history archive with theirs (`publicdata verify
run`). When a format's writer changed, the manifest is compared without the sizes it measures,
since the deploy measures the rewritten file again. A version whose key the change moved, by a raised number or a new input, is built again
anyway and is not compared. A format whose writer changed is left to the deploy, which writes it
again, and so is one the code no longer makes, which the deploy drops from the record. A format
the deploy grew into a reused version from a published Parquet other than the one the entry
records is made again from that Parquet and compared. A difference fails the deploy job, on a pull request and again on the push to main, and
names the dataset, the version and the file. The shard jobs wait for the check, so no version built
with code it rejects reaches R2, where a dated file is written once. A check that times out or is
cancelled stops the deploy too. A fork's pull request has no access to the store, so its change is
first checked on the push to main, and a failure there stops every deploy until it is fixed.

The reference is the cache entry because it records
what the build made when the version was last built, which is what a reuse stands for. A dated
file in R2 is never overwritten outside a replace dispatch, so it keeps the bytes of the version's
first build, and a raised number alone does not change it. Outside a replace, a push also adds no
partition file to a version whose manifest R2 holds. An edit to `partition_by` builds every
stored version again, and `dist-push` stops before it writes the new `by/` files and names the
versions for a replace dispatch ([CORRECTIONS.md](CORRECTIONS.md#a-change-to-partition_by)). The diffs and the history archive are
therefore made from the published copy of each version's Parquet and manifest wherever R2 holds
one, in a deploy and in the check alike (`published.served`), so they describe the files the site
serves and old bytes in R2 are no difference. When the sampled datasets that differ are more than
one, the message asks for `REBUILD`, since the check passes once the sampled entries are raised
and the unsampled ones would be reused unchanged.

## Storage cost

[ADR 0012](adr/0012-storage-budget.md) records why.

R2 bills storage, and the archive only grows. `/health.json` carries two figures under `storage`,
each saying what it covers. `projected` is the build's estimate, with the versions-a-year model of
`python -m publicdata cost`: the bytes every built version holds in `publicdata-dist` with its
publisher's file once in `publicdata-raw`, the same a year on, the growth a year from each entry's
newest version and the versions its cadence and history give, and the D1 rows written a year. The
two differ in how they size a version: `cost` reads the live catalogue and counts every stored
version at its newest one's size, where the build counts each version's own files. `measured` is
Cloudflare's own figure for every object in those two buckets, build cache and query copies
included. Each bucket's figure is its newest reading from the past 7 days, and `measured_at` is
the time of the older of the two. The deploy to production writes it into the built `health.json`
before pushing the pages (`publicdata measure`), so the build stays the same from the same inputs.
When it cannot be read, `available` is false with a reason from a fixed set, and the deploy goes
on. The step reads with its own token, `CLOUDFLARE_ANALYTICS_TOKEN` in the `production`
environment, which holds Account Analytics Read and nothing else. Without it the reason says no
token is set. Neither figure is priced; R2 Standard is $0.015 per GB-month after 10 GB free.

The Cloudflare account also holds a budget alert on its usage-based spend, and the maintainers
receive it.

## Query API

[ADR 0016](adr/0016-mcp-server.md) and [ADR 0017](adr/0017-how-queries-are-answered.md) record why.

### Endpoints and filters

Everything the site answers dynamically is under `/api/v1/`. `/api/v1/datasets/<slug>/rows` and
`/aggregate` answer for the newest version, the same under
`/api/v1/datasets/<slug>/versions/<date>/` for a dated version, and `/api/v1/datasets/<slug>/versions`
lists every version with a table to query; `/api/v1/datasets?q=` searches the datasets served here
and returns the best 50, and without `q` it lists every one,
votes are `/api/v1/votes`, the catalogue search `/api/v1/catalogue` and requests `/api/v1/requests`.
Filters follow PostgREST (`field=gte.2020`, `in.(a,b)`, `is.null`,
`like.*x*`, `not.` to negate), every name is checked against the field list and every value is
bound. `like` and `ilike` treat `*` as the wildcard and ignore case in ASCII letters only, as
SQLite's LIKE does. Paging asks for one row more than the limit and returns a `next` URL on the version's own
path. JSON responses carry the version, licence and attribution; CSV and NDJSON carry them in
headers. Dated answers are cached at the edge for good, the newest for five minutes. Above 60
requests per 10 seconds from one address the zone answers 429 with `Retry-After`,
`RateLimit-Policy` and a JSON body; every API answer carries the same policy header.

### One query path

Every version you can download you can query, through the query API and the MCP server alike, with
the same answers. Both ask one query path (`functions/_answer.js`), so a tool's answer and the query
URL it cites give the same rows. D1 answers the versions it holds, and the
version's Parquet in R2 answers every other version. An aggregate comes from the version's rollup
first when the rollup holds it exactly; for a version D1 holds, only when the query's order leaves
no ties, since a rollup breaks them by group where D1 leaves them to SQLite, and then under D1's
provenance and with D1's shape, so the answer is the one D1 gives. Without a version the newest live
version answers. When D1 does not hold it and its Parquet refuses the query or cannot be read, the
newest version D1 holds answers instead, and the answer names
it. A row query without an order counts its matches from the rollup where a cube holds them, through
the API and the MCP tools alike, so a page the Parquet budget refuses only for counting is still read. JSON carries the
provenance header and links the manifest, CSV and NDJSON carry it in headers, and `next` pages on
the version's own path. An answer from the Parquet engine also names the file it read in `file`, or
the periods it read in `parts`, and a sorted file's sort in `order`. A version stored as parts
answers with the header D1 loads it with (`d1.parts_header`): its date, rows, source, hash,
attribution, citation, places and field count from its built manifest, as `d1.as_built` reads them,
and the dataset's fields (title, publisher, licence and the rest of `d1.DATASET_KEYS`) from the
dataset's `fields.json`, which gives them from the register the deployment was built with. A
finished part can be an earlier version's file written under an older entry, so its own header
stands in only when `fields.json` gives none. The two still differ after an edit to the entry that
changes no field, until D1 loads the version again, since D1 keeps the header it loaded with. A
query the Parquet engine cannot afford answers 422 with DuckDB SQL that answers it from the
published file, and a version with no table answers 404. When D1 fails, to find the version or to
run the query on it, the failure is logged and the files answer if R2 is bound. When the files
cannot answer it either, or there is no R2, the answer is D1's JSON 500, naming the files' reason
too. Answers are kept at the edge under their own URL with a marker added, which is raised when what a
cached answer holds changes, and `publicdata purge` clears a version's answers by its path. D1's answers are kept as well under the table they were read from, which a load of other
rows renames, so the MCP tools are not sent to D1 twice for one answer.

Rows without an order, and ties, come in the order of the file they are read from. D1 holds a
version in the order of its own data.parquet, which keeps the publisher's order unless the entry
sorted it. The Parquet engine reads the query copy, which follows the entry's current `sort`, so an
older version can come in another order than D1 gave it while D1 held it; its answer says so in
`order`.

### D1 load

The deploy loads the latest
version of each live dataset from that version's own data.parquet, typed as its data.sqlite and
in the Parquet's row order (`publicdata d1 sql`), one table
per version with indexes on the key and partition fields, and records it in `_versions` with its
field list, licence and attribution, and in `_orders` with the order its rows were taken in
(`profile.signature`); a loaded version whose Parquet is in another order is loaded again, so its
rowid agrees with the Parquet and the console. At most two versions per dataset are loaded; every version
stays available as files. A version stored as period parts is loaded from its parts in the
manifest's order, each part in its own order, with the provenance header its DuckDB file holds,
while the CSVs of its parts together come to 500 MB or less; each part's manifest record keeps
its CSV's size (`csv_bytes`) for that. A version whose data.csv is over 500 MB, or a dataset whose entry sets
`query: false`, is not loaded, so its page offers no query console and no OpenAPI of its own, and
the
query API and the row tools answer it from its Parquet;
`d1.queryable` is the one rule both the build and the loader read. Every other version is for the
Parquet engine, which reads the version's query copy in `publicdata-dist` first. Up to four versions load at
once, each one's parts in order.

D1 bills rows written, and each index entry is a row, so a load is planned before it runs. Each
load fills a table named for the version and a digest of its rows, which no `_versions` row
names yet; the last part builds the indexes and registers the table in one statement that holds
only when the table has every row and every index. The version it replaces keeps answering until
then and is dropped after, so the API never reads a partial table and always names the version
it answers from. `_loads` records, per dataset, the version waiting, how many parts of it are in
place and the rows they hold, how many deploys failed it, and since when the dataset has waited. A
part that reports an error is checked by count: one that applied is kept, one that did not runs
again, and anything else fails the version. The next deploy carries on after the last part in
place when the table still holds exactly the rows recorded, and otherwise starts the version
again. Failures count per dataset, across its versions, and a failure sends the dataset to the
back of the queue. After three it is skipped, with a warning on the deploy, until a dispatch names
it in `d1_retry`; a load that succeeds clears the count. Each deploy plans up to 10 million rows
written (`d1.BUDGET`, or `d1_budget` on a dispatch, such as `25M`): a load part way through goes
first, then the dataset that has waited longest, then the smaller, and the first in line always
loads, so a version larger than the budget loads alone. The budget is a soft cap: parts run again
and resumes that start over are charged as they happen, and once they have spent it the loads not
yet started wait, but a load under way finishes. The rest wait for later deploys. The step summary
lists what loaded, waited and was skipped, and names every dataset skipped or waiting over seven
days, whose API answers come from the version before. Each deploy also drops the load tables that
neither `_versions` nor `_loads` names, as a failed cleanup can leave. Only deploys of main load,
one at a time.

### Parquet engine

Any version D1 does not hold, older than the two loaded, over the size limit or in an entry with
`query: false`, is read from Parquet in R2 (`functions/_parquet.js`) with the same filters. The
build writes a field list, `d/<slug>/fields.json`, for every dataset whose newest version has a
data.parquet, from that file, or is stored as period parts, from its parts in order, whether or not
D1 loads it, so `list_fields` answers for every dataset the row tools serve. The build writes a
profile copy of every version, old ones included, at `_q/<slug>/<version>.parquet` in
`publicdata-dist`, which no route serves, and the engine reads that first when its row count,
version and source hash match the published file's footer. A failed read of the copy fails the call,
so the published file never stands in for it by accident. Without a matching copy it reads the
published `data.parquet`, but only when that file carries the profile's footer key
`publicdata.profile` ([ADR 0008](adr/0008-parquet-is-the-base-format.md)). Otherwise the query is
refused with DuckDB SQL that answers it from the published file. Answers, errors and the SQL always
name the published file, never `_q/`. A version written only as period parts has neither file, so
the engine reads it as the list of part files its manifest gives, in the manifest's period order,
and treats them as one table whose rows come in that order and then in each part's own order. The
newest part's footer gives the fields. A filter on the period field is compared with each part's
label, which bounds the dates or the year it can hold, and a part that cannot match is never opened.
The footers of the parts left, at most 120 for one call, are read six at a time and kept by key and
ETag; row groups and pages are then ruled out in each part as in one file, under one budget for the
whole call, and counts and aggregates combine across the parts. A refused call gives DuckDB SQL over
the parts it would have read, ordered by `list_position` of each part in that list and then
`file_row_number`, which returns the same rows in the same order. An answer names the periods it
read and the version's manifest, and takes the attribution the manifest records. The manifest is
read through `storedText`, since R2 holds it gzipped once it passes 1 KB. A correction rewrites a
version's parts under the same keys and its manifest with a note, so an answer is cached under the
digest of the manifest's text, and the manifest an isolate holds is checked against its ETag after a
minute, as a footer is. A sorted profile file has a page index, and one without is read a column
chunk at a time. Each version's footer, and the page index of each column a query touches, are read
once per isolate and held to the file's ETag. The page index is written just before the footer, so
when the 64 KB read of a file's tail holds it too, that part of the tail is kept and the index costs
no read of its own. A query copy is written again in place when its entry's `sort`, `lookup` or
`int32` changes, so every range read passes `onlyIf: { etagMatches }`; a read the copy refuses drops
the footer, and the call reads it again once. A footer over a minute old is checked against the
copy's ETag before it is used. Row-group statistics, and page statistics where there is a page
index, rule out what cannot match, and rows that the statistics prove match are counted without
being read. The pages left are fetched six at a time, ranges less than 256 KB apart read as one, and
decoded with hyparquet a few row groups at a time. Before any data is read, the pages a query needs
are priced from the page index, and a call may read 64 row groups, 8 MB, 4 million values and 160
ranges. An ordered page holds every row before it, so offset + limit, or the rows that can match
where that is fewer, may come to at most 100,000 rows there. Each candidate row of an order costs
one more value for every eight levels of that heap, since it is compared once per level. An
aggregate holds one bucket per distinct group and may hold 50,000. Each value a `like` pattern with
a `*` is matched against counts once more for every eight characters of the pattern. A query that
needs more is refused with the same DuckDB SQL. Values come back as D1 gives them: booleans as 1 and
0, dates as text, the suppressed flags joined by semicolons, and a 64-bit integer as a number while
it is exact and as its digits beyond that. Sums and averages are compensated as SQLite's are, and
`like` is matched without backtracking. Rows the statistics prove match are counted and paged by
arithmetic, never one index per row. Without an order, and for ties, an answer from Parquet follows
the file's own order: the declared sort, then the key, then the source position. D1 keeps the
publisher's order, and the DuckDB SQL rebuilds the file's order from the published file with
`file_row_number`. Footers are kept least recently used first. Answers are cached at the edge by
version, engine version and the ETag of the file read, so a copy written again never answers from
the cache of the one before. Each answer links the version's manifest. A file with no `publicdata`
provenance key is refused.

### Counting a page from a rollup

A page of rows without an order that the budget refuses, because counting every match reads too
much, takes its count from the version's rollup when a cube holds every filter field and the file
follows the profile. It then reads in file order only until the page is full or the count is
reached, a few pages of the first filter column at a time and doubling, reading the column whose
page statistics leave the fewest rows first and each other one only over the rows still matching. A
page still over the budget is refused with the full query's cost. The picked rows' columns are read
over runs of picks that lie on the same or the next page, so pages between two distant picks are
skipped, and a column chunk's dictionary is charged once per read however many ranges it serves.

### Switching it on

The endpoints answer 503 when neither D1 (`DB` in wrangler.toml) nor R2 (`DIST`) is bound. The
deploy loads D1 only while the repository variable `D1_ENABLED` is true, and `QUERY_API` in
site.py lists the API in OpenAPI and puts the query console on the pages. The query builder is
tested against node:sqlite in CI.

## Rollups

[ADR 0017](adr/0017-how-queries-are-answered.md) records why.

An aggregate, through the query API or `count_rows`, is answered from a version's rollup before D1
or the Parquet engine is asked. A rollup is one
gzipped JSON object in `publicdata-dist` under `_rollup/<slug>/<version>.json.gz`, outside the
published tree, holding the version's counts and totals grouped several ways ("cubes"). It is a
cache of answers the query API gives and is not offered as a download. It carries the version's
provenance header. The build never imports `rollup.py`, so rollups shape no version and the build
cache does not key on them.

`publicdata rollup` runs after the D1 load and follows what D1 holds, which `_versions` lists, so a
version too large or too wide for D1 and a deploy with D1 off get no rollup. An entry with `query:
false` is in no D1 table, so every version its built `versions.json` lists, less those taken down,
gets one: the Parquet engine answers those versions, and a count over a field the file is not sorted
by costs more than its budget there. Each rollup is stored with the identity of the Parquet it was
built from: the SHA-256 the push stores with every object, or the ETag of one pushed before it did.
A version whose published Parquet has another identity, or which `--replace` names, gets its rollup
written again, and the rollups of versions D1 no longer holds are deleted. The Parquet is read from
a built tree when the tree holds the same bytes, and from `publicdata-dist` otherwise, so a version
this deploy took from the build cache still gets its rollup. DuckDB reads it on one thread with a
float's NaN as null, as `data.sqlite` holds it, and totals floats with compensated summation, so the
same Parquet always gives the same rollup. A version whose totals include an infinity has no JSON
form and is left to D1.

A published version keeps the schema it was built with, so a rollup takes its fields from the
version. They are the fields `_versions` lists for it, or the register's when D1 lists none, kept
only where the Parquet has the column and typed by the column when the stated type does not fit
it. A version that fails for any other reason, such as a download error, is logged as a warning
and skipped. Its rollup stays when it was built from the bytes R2 still publishes, the other
versions are written and pushed, and the next deploy tries it again.

A version gets a rollup when its table has at least 5,000 rows; a smaller table is answered at once
by any engine. The candidate cubes are the field sets the entry's `rollup`, `example` and `chart`
ask about, each field readers count by (at most 1,000 values, or any date), and each pair of the 24
most likely such fields. They are taken greedily by the weight of questions each newly answers per
byte (a register question 100, a count by one field 10, a pair 2) until 1 MB, each costed for the
totals it holds, which leave out the fields it groups on. A cube with more groups than half the rows
is left out. Each cube totals up to four numeric fields, the register's example and chart measures
first, as sum, non-null count, minimum and maximum, so counts, sums, averages, minima and maxima all
come from it. A sum or average of a decimal field is left to D1 or the Parquet engine, since a total
of per-group sums can differ from theirs in the last digits; counts, minima, maxima and the sums and
averages of integer and true-or-false fields are exact while they stay under 2^53. The cap holds
on the gzipped bytes: a rollup over it drops its last-chosen cubes and
is built again.

The function picks the smallest cube that holds every field a query filters or groups on and the
field its metric totals. Filters, nulls, LIKE and ordering follow SQLite, so the answer is the one
`/aggregate` gives; `functions/_rollup.test.mjs` runs random queries through both on the fixture in
`pipeline/tests/fixtures/rollup`, whose rollup the Python tests pin byte for byte. Each filter is
decided once per distinct value, and LIKE patterns match without backtracking. `count_rows` orders
equal totals by its groups, so its top groups are the same from either engine and from the query it
cites. The function reads a rollup only while its stored identity matches the published Parquet's,
and checks again after a minute. A withheld dataset is refused with 410 before any rollup is read. A
version with a current rollup is answered from it, except that for a version D1 holds the rollup
answers only a query whose order leaves no ties, and a query no cube holds falls through to D1 or
the Parquet engine. Answers name the version, its `/aggregate` URL, the Parquet file the rollup was
counted from and the version's manifest; for a version D1 holds, the answer has D1's provenance and
shape, with no file named.

The settings come from a measurement over every live dataset in October 2026, which
[ADR 0017](adr/0017-how-queries-are-answered.md) records.

## Catalogue

`publicdata catalogue fetch` reads the dataset list of every government open-data portal:
data.gov.au, the NSW, Victorian, Queensland, SA, WA and NT portals, the Department of
Infrastructure's catalogue and NSW's Sharing and Enabling Environmental Data portal (SEED) over
CKAN, the ACT portal over the Socrata catalogue API, the ABS dataflows over SDMX, and CSIRO's Data
Access Portal over its web service. The Data Access Portal search returns at most 10,000
collections, so it is read in windows of publication date that are halved until each fits. A
collection is downloadable when its full record offers the public at least one file. The full record
is read once for each version of an open, unrestricted data collection, and again once an embargo it
states has ended, at most 2,000 in one harvest. A collection whose full record has never been read
is not downloadable. One due a reread past that cap, or whose full record cannot be read, keeps its
earlier answer until it is read. Tasmania has no CKAN portal. theLIST, the Tasmanian Government's
spatial catalogue, is a GeoNetwork catalogue read over CSW 2.0.2 in ISO 19139, 100 records a page.
A page that comes back empty before the match count is reached fails the read.
Each of its records names its own custodian as publisher. Its licence is read from the record's
constraints. A record has a licence when its statements are one known wording or one Creative
Commons deed URL, with nothing beside them but a label such as "Other". theLIST writes the data
licence in the metadata constraints, which are read only when a record has no resource
constraints. Any other statement holds the record as `assessing`, which is not open.
Other Tasmanian agencies publish on data.gov.au. Geoscience Australia's eCat is read the same way as
theLIST. Its records name the agency's units and partners as custodians, so the portal is marked as
one body's catalogue and every record, a partner's included, is filed under Geoscience Australia.
eCat cites a licence by a known wording. Beside it may stand the licence's short form and version, a
release to any user, one restriction code that adds no terms and a copyright line that names only a
holder and a year, and such a citation is read as one statement. A restriction or classification
code outside a short list of codes that add no terms holds a record for review. A security marking
that says only "unclassified" under the Australian Government Security Classification System states
no terms. data.gov.au's copies of theLIST and eCat are replaced by title, since its search index
drops their harvest source. A copy whose title the source does not list is kept. The Department
of Climate Change, Energy, the Environment and Water's ArcGIS Hub is read like a council's Hub
site, and every record on it is that department's. Each record is
re-keyed onto one shape (id, portal, title, organisation, licence as the portal states it and as an
SPDX-style id, formats, created and modified dates, landing URL, a 280-character summary) and
nothing is scored. A record data.gov.au copied from a portal read here directly is dropped so the
original is the only copy; records it harvested from elsewhere, such as the ocean
catalogues, are kept and name their origin. data.nsw.gov.au names the page it copied a record from
in `harvest_url`. A record it copied from SEED or another CKAN portal read here is dropped in the
same way when that portal still lists the original, and kept as data.nsw's own when it does not. Its
copies of a council's site are left to the council portal's rule below. The original lists the
dropped copy's id under `copies`, matched on the page the copy names or on the package id CKAN's
harvester keeps, so votes and contributor issues under the copy's id follow the original. A council
portal's record lists a copy it replaces when the copy's title names that one record. A data.gov.au
copy with no match is dropped and listed nowhere. The original also keeps each copy's page under
`copy_pages`, so a register entry served from or planned on a copy that is later dropped finds the
original. A record keeps the copies it listed in earlier snapshots, so a portal that cannot be read
for a week loses none of them. The carry is never pruned. Each copy ever seen is written twice, as
an id under `copies` and as the key of its page under `copy_pages`. The 34,481 copies dropped in the
2026-10-12 snapshot come to about 6 MB of the uncompressed snapshot and about 1.2 MB gzipped. A
snapshot from before the fields existed reads as records with no copies. SEED's own licence ids are
read as its license_list and deeds define them. Its third-party licence allows personal,
non-commercial use only, so a record under it is not open.

data.gov.au's search does not name the origin of its copies of the Data Access Portal, so the
portal replaces that organisation as a council portal replaces its copies below. data.gov.au puts
the collection's PID in each copy's name. A copy is dropped when the Data Access Portal lists that
collection, and the collection lists the copy under `copies`. A copy whose name gives a PID the
portal does not list is kept, and a copy whose name gives no PID is matched on its title.

Councils that run a portal of their own are read directly: Opendatasoft portals through the
explore API's catalogue and ArcGIS Hub sites through the OGC Records search of the site's own
catalogue. The list in `catalogue.py` holds only portals that add datasets no other portal lists
in full. Each council portal is one publisher, named in that list and placed under its state as a
council. A portal names the organisations on other portals that copy it, and a record there is
dropped when the council portal lists the same title or the record's source URL is on the council
portal. Anything else such an organisation holds is kept, because data.gov.au often harvests a
council's map services as well.

An ArcGIS Hub site that hosts many bodies names no publisher in that list. Each of its items is
filed under the body its Source field names, and an item with no Source is filed as unknown. The
item's owner is an account name and is never used. `publicdata catalogue publishers` proposes
curation for these bodies as it does for data.gov.au's organisations. Two such sites are read:
ACTmapi, the ACT Government's spatial catalogue, and the Digital Atlas of Australia, which
Geoscience Australia runs for Commonwealth bodies. data.gov.au harvests ACTmapi into one
organisation of its own, and its copies there name no harvest origin in the fields the reader
asks for. A portal therefore also names the organisations that hold nothing but its copies. While
the portal has records in the snapshot, one more search reads each such organisation's download
links, which name the Hub item a copy came from. A copy is dropped and listed under that record's
`copies` when its links name a record on the portal, or else when its title names one. A copy
that matches nothing is kept, since the Hub's dataset search does not list everything the
organisation holds, and the snapshot's stats count it as unmatched. data.gov.au holds no harvest
of the Digital Atlas.

A Hub search that answers fewer items than it matched, or flags a page as partial, counts as a
portal that could not be read, so its records are kept from the last snapshot. A Hub item's
licence is decided from the whole of its terms, and the 280-character summary is kept for
display. A stated open licence is held as `custom` when the terms grant it for only some data
owners' or providers' data, or for only some layers, datasets or items. Custom terms name a
licence through a Creative Commons deed link, by being a CC licence's name and nothing else, or
by a CC licence named with its version. Custom terms that say the data is not licensed or not in
the public domain, reserve all rights or mention permission are held as `custom`.

The Australian Institute of Health and Welfare's data downloads are read from the list its site
fetches for every data page (`/api/search/all-downloadable-resources`). Each report is one
record at the report's address, with the formats of the files it lists and the files' addresses,
and a file that names no report is a record of its own. A report with no file in a readable
format, such as a PDF publication, is left out. The id is the report's last path segment, with
its parent segments added while that segment is a generic one such as `data`, so one report
listed under two topics is one record. Ids that differ only in case or punctuation are one record,
and a record at an address on another site has that site's host in its id.
A file on the Institute's own site carries CC BY 4.0, which
its copyright page states for its material, and a file hosted elsewhere states no licence. A
report takes the least open of its files' terms, so it is not marked open when any file names a
licence that is not open or mentions third-party material, copyright or terms of use. The
Institute replaces data.gov.au's `aihw` organisation under the same rule as a council portal. A
live register entry that fetches one of a report's files, or its data page, marks the report's
record served, and a planned entry that fetches one claims the record for its votes.

Record ids are the portal code plus the portal's own stable id (CKAN package UUID, Socrata
four-by-four, ABS dataflow id, Opendatasoft dataset uid, ArcGIS item id, Data Access Portal
collection PID, AIHW report path or media id, ISO file identifier), so they survive renames and
serve as vote keys. The snapshot is
one gzipped NDJSON file sorted by id and stored like a source at `store/catalogue/<date>/`; the
weekly harvest, a workflow of its own so a slow portal never holds up a dataset, writes a new version only when the bytes change, and builds pull only the newest. A portal that cannot be read keeps
its records from the latest snapshot and the snapshot's stats name it and the date the records
come from; the government and browse pages say so. The first harvest has nothing to carry, so
such a portal is marked as not read.

## Directory

Every government and every publisher has a page: `/browse/`, `/<jurisdiction>/` for the nine
governments, and `/<jurisdiction>/<publisher>/`, so each tier of a dataset's breadcrumb resolves.
A publisher page lists the datasets its organisation lists on the portals, newest first, with the
licence and formats the portal states, links to the portal, and a vote button on each record
that has an open licence and a file or API we can read. A catalogue record never gets a page of
its own; it gets a dataset page when it is serialised. Publisher pages with fewer than three
records and nothing served carry `noindex` and stay out of the sitemap.

Each catalogue organisation is one publisher, named as its portal names it, in its portal's
jurisdiction. `register/publishers/<jurisdiction>.yaml` overrides that where the portal cannot
say: a council or state body publishing through data.gov.au, one agency listed on several
portals, a federal agency listed on a state portal, and bodies that are not government at all.
`publicdata catalogue publishers` proposes entries for organisations nothing claims yet, using
name prefixes, place names and the ABS council-area list; proposals are reviewed and committed by
hand, never applied at build time. `/catalogue/publishers.json` and each publisher's
`catalogue.json` carry the same lists as data. `/catalogue/votable/<portal>-<c>.json` shards the
votable record ids so the vote endpoint reads one small file per check.

## Raw store

[ADR 0005](adr/0005-fetch-runs-on-our-own-runner.md) and
[ADR 0006](adr/0006-no-circumventing-bot-checks.md) record why.

`store/<slug>/<version>/manifest.json` is committed. The bytes beside it (`source.<ext>`) are
not; they live in the R2 bucket `publicdata-raw` under the same path, or under `_withheld/` for
a file the register withholds, and are pulled by hash
before every build (`publicdata store pull`). No built tree holds them: the `/d/` function serves
a version's `source.<ext>` from `publicdata-raw`, only once that version's manifest is published,
and `dist-push` stops the deploy if a published version's file is missing there, listing only
the directories of the datasets it publishes. A committed manifest with no matching object is a
build failure, never a silent skip. A download that is empty, or an HTML page where a data file should be, is
refused and reported; it never becomes a version. One dataset that cannot be fetched does not
stop the others, and the fetch workflow ends red when anything failed. The scheduled fetch workflow pushes new bytes and opens one
pull request per government with its new manifests, so a source that fails its checks holds back
only its own government's; merging a PR is what publishes its versions. A changed file dated on a
day an earlier version already holds takes the fetch date, or the next free day, and its manifest
notes say so. A source whose file host turns automated clients away is marked `manual`: the fetch
reads its portal record, lists a changed file in the **Manual downloads due** issue, and takes the
bytes from a file a person downloaded (`fetch --file`).

A rolling source's or a feed's fetches sit in the same layout, one dated folder each, with
`changes.json` committed beside the manifest, and a feed's `history.parquet` beside the source
and its `read.json` beside its folders in R2, neither of them in git. The fetch compares each read with the newest
fetch, so it first pulls that fetch's bytes (`store pull --rolling`, the feeds alone on the daily
run); a dataset whose bytes cannot be pulled is reported and its fetch fails alone. A build pulls every snapshot and only the newest fetch, which `latest/`
is built from. The weekly run reads every entry and the daily run reads the feeds, and a fetch
that is no snapshot goes into its government's pull request like a version.

## Votes and requests

The backlog is the whole catalogue. The build writes one search row per listed record
(`directory.search_rows`) to a SQLite file, and the deploy loads it into D1 as the `_catalogue`
table with an FTS5 index over title, summary and publisher, once per harvest.
`/api/v1/catalogue` searches it, and the backlog page and the home page's most-wanted list read
it. A record the register has already planned votes under the register slug, so its votes and
the entry's are one count. Votes are one object per browser per day per dataset in the private
R2 bucket `publicdata-votes`, keyed by a salted hash of address and user agent, and a count is a
prefix listing. `/api/v1/votes` reads one rollup object, `_counts.json` in the same bucket, which is recounted from the vote objects once it is a minute old. `/catalogue/aliases.json` maps each record id a register entry has claimed to the entry's slug, so votes cast under the id before the entry existed count for it, and a new vote under the id is stored under the slug. `/catalogue/copies/<portal>-<c>.json` maps each dropped copy's id to the record that replaced it, sharded like the vote shards because data.gov.au's copies number in the tens of thousands. A vote under a copy's id is stored under the record, the counts fold earlier votes under the copy into it, and a record's vote shard entry lists its copies so its count includes them. A record that takes no votes, such as one served here or one without an open licence, lists its copies in `/catalogue/copied/<portal>-<c>.json`, so its count includes them too. A copy of a claimed record is in `aliases.json` under the entry's slug. Asked for a copy's id, `/api/v1/catalogue?ids=` answers with the record that replaced it and names the pair in `moved`, so the contributor sync moves an open issue to the record. A copies shard that cannot be read is answered 503, both by the vote endpoint and by `?ids=`, and the sync stops on any answer other than 200, so a failed read never closes an issue. "Have a link?"
resolves a pasted portal URL against the catalogue (`locate()` in directory.py and
functions/_catalogue.js, held together by tests) and casts a vote for the record it names. A URL
it does not hold is not stored; the answer points to National Digital's contact form. Both endpoints keep the query API's fair-use limit per address in the edge cache
(`functions/_limit.js`), as the MCP server does, because the zone's rule covers
`/api/v1/datasets/*` only.

The most-wanted datasets become issues a contributor can start on (`contribute.py`,
CONTRIBUTING.md "Pick up a dataset task"). A daily workflow reads the votes and the catalogue
records they name from the public API and writes issues from those records and the register
alone, so text from a vote never reaches one. The deploy reads the open issues before the build
(`contribute issues`, `build --tasks`) and the backlog and publisher pages link each one.

A vote's key ends in the first 12 bytes of an HMAC-SHA-256 of the date, the dataset, the address
and the user agent, keyed by the Pages secret `VOTE_SALT` (`voter()` in `functions/_lib.js`). The
note behind the daily limit on dashboard saves uses the same hash with `_dash`, which no dataset
slug can match, in place of the dataset. The secret is held in the Pages project's settings, outside the votes bucket, so someone
who can read the bucket alone cannot test an address against a vote. Someone with the secret as
well could, by trying every IPv4 address with common user agents. The hash is one HMAC because a
slow hash would cost CPU on every vote and buys nothing while the secret stays secret.

Without the secret, or with one under 32 characters, a vote, its withdrawal and a dashboard save
answer 503 and store nothing. Counts and saved dashboards still load. Preview deployments get the
secret only if it is set for the preview environment as well, and without it they refuse votes
and dashboard saves. A new secret starts every browser's day again, so a browser can vote a
second time on the day the secret changes, and cannot withdraw a vote it cast before the change.

Votes made before the secret existed were keyed by a salt stored in the bucket as `_salt`. To set
the secret, or to move from that salt to it:

1. Set the secret for production from a fresh random value. Wrangler prompts for it, or reads it
   from a pipe, so the value never appears on a command line or in the shell history:
   `openssl rand -base64 32 | npx wrangler pages secret put VOTE_SALT --project-name publicdata-au`.
   Nobody needs to see or keep the value, because replacing it costs only that day's dedupe.
2. Merge the change that reads it, or redeploy. A Pages secret reaches only deployments made
   after it is set.
3. Confirm that a vote on `/backlog/` counts and that the explorer saves a dashboard.
4. Delete the old salt, so the votes made with it can no longer be tested either:
   `npx wrangler r2 object delete publicdata-votes/_salt --remote`.

## Site-wide files

A file that lists every dataset grows with the register, so the large ones are kept to a fixed
size or split. The site's `openapi.json` has one rows path with the slug as an enum, and each
dataset's own `/d/<slug>/openapi.json` names its fields as filters. `sitemap.xml` is a sitemap
index over `/sitemaps/<jurisdiction>.xml` and `/sitemaps/site.xml`. `search_datasets` asks
`/api/v1/datasets`, which searches the `_served` table in D1: one row per live dataset with a
full-text index over title, summary, publisher, keywords and field names. The build writes it
into the catalogue index file with a version that is a hash of its rows, so it loads again when
the register changes rather than once per harvest. Without it the endpoint reads `catalog.json`.

## Hubs

[ADR 0018](adr/0018-copies-on-the-hubs.md) records why.

`publicdata hubs` copies each served dataset's newest version to Hugging Face, Zenodo and Kaggle,
and the Hubs workflow runs it after each production deploy and weekly. It reads the live
`catalog.json`, so a dataset or version the site serves reaches the hubs with no code change. Each
hub is asked which versions it holds first (Hugging Face by its `v<date>` tags, Zenodo by the
record versions whose `isVersionOf` is the dataset page, Kaggle by the `publicdata.json` in the
dataset), and only a newer version is uploaded. Every copy carries `publicdata.json` (version,
licence, attribution, the publisher's file hash) and text that links the version URL, so the link
back survives a re-upload. A licence with no hub mapping in `hubs.LICENCES` is refused, a licence with a
condition of use is refused since no hub can state it, a database is refused since the hubs take
one table, and an Australian port goes up as "other" with the licence named in the text where a
hub has no id for it. A rolling source or a feed goes to each hub at most once a month, from a snapshot: only when its
newest snapshot is in a later month than the newest copy that hub holds. Zenodo takes Parquet and
gzipped CSV alone for it. Zenodo gets a DOI per version under one concept DOI, and relates each record to the version
URL, the dataset page and the publisher's page. `--render <dir>` writes what each hub would
receive, without the data, for review.

Kaggle copies carry everything Kaggle's usability rating counts: tags, update frequency, sources,
file and column descriptions, a cover image cut from the social card and a public starter
notebook. Kaggle scores a page from its newest version, so settings are sent before each upload
and again after it. `--refresh` re-applies cards, settings and notebooks to versions a hub already
holds.

Each run records where every copy is (`--record store/hubs.json`): the Hugging Face repository,
the Kaggle dataset and the Zenodo concept DOI, and each hub account. On main a changed record goes
up as a `data(hubs)` pull request that `data-pr.yml` approves and that merges itself once its
checks are green, like the fetch's. The build
reads the committed record: a dataset page lists its copies in an "Also published on" card, its
Dataset JSON-LD adds them to `sameAs` and gives the DOI as an `identifier`, and the home page's
operator names the hub accounts in `sameAs`.

## Analytics

The site uses Cloudflare Web Analytics, loaded first-party from Cloudflare's beacon, with no
cookies and no other tracking. The Content-Security-Policy in `_headers` names it and nothing else.
