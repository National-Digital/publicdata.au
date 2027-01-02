"""Load and validate register/*.yaml. The register is the only input a human edits."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Literal, NotRequired, TypedDict

import yaml

from .spine import LAYERS, SOURCE_PREFIX
from .topics import TOPICS

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    # An entry as the YAML holds it, before parse checks it. A value parse converts with str()
    # or checks itself is an object; the rest are what the register's format writes there.
    class RawPublisher(TypedDict, total=False):
        name: object
        short: object
        jurisdiction: object
        url: object

    class RawLicence(TypedDict, total=False):
        id: object
        evidence: object
        attribution: object
        portal_id: object
        statement: object
        reviewed: object

    class RawSource(TypedDict, total=False):
        adapter: object
        url: object
        portal: object
        package: object
        resource: object
        cadence: object
        encoding: object
        delimiter: object
        manual: object
        header_match: object
        section_match: object
        header_depth: int
        group_match: object
        footnote_marks: object
        file_match: object
        as_at_regex: object
        release_regex: object
        sheet: object
        sheet_match: object
        header_row: int
        package_match: object
        resource_match: object
        member: object
        licence_member: object
        search: object
        providers: list[object]
        feed: object
        record: object
        explode: object
        format: object
        page_size: int
        backfill_from: object
        header_row_before: object
        browser: object

    class RawField(TypedDict, total=False):
        name: object
        source: object
        type: object
        description: object
        true_values: list[str]
        false_values: list[str]
        date_format: object
        note: object
        null_values: list[object]
        label: object
        references: object
        was: list[object]
        since: object
        until: object
        by_date: bool

    class RawUnpivot(TypedDict, total=False):
        headers: object

    class RawWide(TypedDict, total=False):
        sheets: list[object]
        header_row: int
        header_rows: int
        first_column: int
        row_headers: int
        fill_down: list[int]
        column_match: object
        sheet_match: object

    class RawFaq(TypedDict, total=False):
        q: object
        a: object

    class RawDatabase(TypedDict, total=False):
        member_match: object
        delimiter: object
        encoding: object

    class RawTable(TypedDict, total=False):
        name: object
        source: object
        description: object
        fields: list[RawField]
        key: list[object]
        until: object

    class RawView(TypedDict, total=False):
        name: object
        sql: object
        description: object
        example: object

    class RawEntry(TypedDict, total=False):
        slug: object
        status: object
        title: object
        publisher: RawPublisher
        licence: RawLicence
        source: RawSource
        chart_where: object
        kind: object
        fields: list[RawField]
        geometry: Geometry | None
        enrich: list[object]
        key: list[str]
        partition_by: list[str]
        unpivot: RawUnpivot
        wide: RawWide
        description: object
        summary: object
        collection: object
        collection_title: object
        sort: object
        lookup: object
        int32: object
        suppression: list[str]
        markers: object
        note: object
        blocked_reason: object
        planned: object
        temporal_start: object
        order: int
        search_title: object
        also_known_as: list[object]
        keywords: list[object]
        faq: list[RawFaq]
        collection_description: object
        landing: object
        row_label: object
        topics: list[object]
        example: object
        chart: object
        sample: object
        rollup: object
        collection_search_title: object
        place_field: object
        rebuild: object
        query: object
        omit: object
        source_withheld: object
        database: RawDatabase
        tables: list[RawTable]
        views: list[RawView]
        update: object
        volatile: list[object]
        period: object

    class RawGrant(TypedDict, total=False):
        id: object
        kind: object
        read: object
        grants: dict[str, object]
        letter: object
        title: object
        url: object
        hub: object
        condition: object


OPEN_LICENCES = {
    "CC-BY-4.0": ("CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/"),
    "CC-BY-3.0-AU": ("CC BY 3.0 AU", "https://creativecommons.org/licenses/by/3.0/au/"),
    "CC-BY-2.5-AU": ("CC BY 2.5 AU", "https://creativecommons.org/licenses/by/2.5/au/"),
    "CC0-1.0": ("CC0 1.0", "https://creativecommons.org/publicdomain/zero/1.0/"),
    "CC-BY-SA-4.0": ("CC BY-SA 4.0", "https://creativecommons.org/licenses/by-sa/4.0/"),
    "CC-BY-SA-3.0-AU": ("CC BY-SA 3.0 AU", "https://creativecommons.org/licenses/by-sa/3.0/au/"),
}
# A grant that is not a Creative Commons licence is admitted from register/licences/, one file per
# grant quoting the publisher's words for each of GRANT_TESTS (see the README there). Grants join
# OPEN_LICENCES at the end of this module, and a grant's condition joins LICENCE_CONDITIONS: it is
# shown on every page and in every provenance header, and the hubs job never copies such a
# dataset, since a hub can only name a licence it has an id for.
GRANTS_DIR = Path(__file__).resolve().parents[2] / "register" / "licences"
GRANT_TESTS = ("reproduce", "adapt", "commercial", "attribution")
GRANT_KINDS = ("notice", "eula", "permission")
PERMISSION_RE = re.compile(r"^[A-Z0-9]+(-[A-Z0-9]+)*-PERMISSION-\d{4}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Ids the gate will never let through, whatever the status says.
CLOSED_LICENCES = {
    "CC-BY-ND-4.0",
    "CC-BY-NC-ND-4.0",
    "CC-BY-NC-4.0",
    "CC-BY-NC-SA-4.0",
    "CC-BY-ND-3.0-AU",
    "CC-BY-NC-3.0-AU",
    "CC-BY-NC-SA-3.0-AU",
    "CC-BY-NC-ND-3.0-AU",
}
# A dataset is one table, or a database: a publisher's release of several related tables that are
# served together as one DuckDB file and one Parquet file per table.
type Kind = Literal["table", "database"]
KINDS: tuple[Kind, ...] = ("table", "database")
# A wide table whose columns are dates is turned into one row per cell: the column's header goes
# to the field whose source is HEADER_SOURCE and the cell to the one whose source is CELL_SOURCE.
HEADER_SOURCE = "(column header)"
CELL_SOURCE = "(cell)"
# In a stack of files, the name the publisher gives each file, which often names its period.
FILE_SOURCE = "(file)"
# A GeoJSON source's point coordinates are read as two columns with these source names.
LON_SOURCE = "(longitude)"
LAT_SOURCE = "(latitude)"
UNPIVOT_HEADERS = ("date",)
# A presentation table, with header rows above and row headers to the left, is read cell by cell.
# Field sources name where each value comes from: the sheet, a row header or a header row by
# position, and the cell itself, or one cell per value of the last header row.
SHEET_SOURCE = "(sheet)"
ROW_HEADER_RE = re.compile(r"^\(row header (\d+)\)$")
COLUMN_HEADER_RE = re.compile(r"^\(column header (\d+)\)$")
CELL_OF_RE = re.compile(r"^\(cell: (.+)\)$")
WIDE_KEYS = {
    "sheets",
    "header_row",
    "header_rows",
    "first_column",
    "row_headers",
    "fill_down",
    "column_match",
    "sheet_match",
}
type Status = Literal["live", "building", "backlog", "blocked", "assessing"]
STATUSES: tuple[Status, ...] = ("live", "building", "backlog", "blocked", "assessing")
# How a source changes. A release is a dated edition. A rolling table is the whole table sent again
# each time, and a feed is current state only; both keep a change log for every fetch and a dated
# snapshot only when updates.cut says so.
type Update = Literal["release", "rolling", "feed"]
UPDATES: tuple[Update, ...] = ("release", "rolling", "feed")
type Grain = Literal["year", "fiscal", "quarter", "month"]
GRAINS: tuple[Grain, ...] = ("year", "fiscal", "quarter", "month")
type FieldType = Literal["string", "integer", "number", "boolean", "date", "datetime"]
TYPES: tuple[FieldType, ...] = ("string", "integer", "number", "boolean", "date", "datetime")
JURISDICTIONS = ("Cth", "NSW", "Vic", "Qld", "WA", "SA", "Tas", "ACT", "NT", "Local")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
FIELD_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class RegisterError(ValueError):
    pass


class Wide(TypedDict):
    sheets: list[str]
    header_row: int
    header_rows: int
    first_column: int
    row_headers: int
    fill_down: list[int]
    column_match: str
    sheet_match: str


class Geometry(TypedDict):
    kind: str
    crs: str
    crs_note: NotRequired[str]
    lon: NotRequired[str]
    lat: NotRequired[str]
    maxzoom: NotRequired[int]


class Condition(TypedDict):
    """A where condition; its op is the query API's name, or the SQL operator in a chart or sample."""

    field: str
    op: str
    value: str


class Example(TypedDict):
    filters: tuple[Condition, ...]
    group: tuple[str]
    metric: str
    label: str


class Chart(TypedDict):
    off: NotRequired[bool]
    where: tuple[Condition, ...]
    split: str | None
    metric: str
    label: str
    year: str


class Sample(TypedDict):
    where: tuple[Condition, ...]
    order: tuple[tuple[str, bool], ...]
    spread: str | None
    label: str


@dataclass(frozen=True)
class Field:
    name: str
    source: str
    type: FieldType = "string"
    description: str = ""
    true_values: tuple[str, ...] = ("Yes", "YES", "Y", "true", "True")
    false_values: tuple[str, ...] = ("No", "NO", "N", "false", "False")
    date_format: str = "%Y-%m-%d"
    note: str = ""
    null_values: tuple[str, ...] = ()
    label: str = ""
    # In a database, the table and field this one refers to, as "table.field".
    references: str = ""
    # The column's names in an earlier source, read by a version whose source lacks `source`.
    was: tuple[str, ...] = ()
    # The first version whose source carries the column; earlier versions hold it as null.
    since: str = ""
    # The first version whose source no longer carries the column; it and later ones hold null.
    until: str = ""
    # since and until also empty the field where the source has its column.
    by_date: bool = False

    @property
    def display(self) -> str:
        """The name a reader sees in the explorer: the register's label, or the field name as words."""
        return self.label or _words(self.name)


ACRONYMS = {"abs", "id", "lga", "dca", "nsw", "qld", "sa2", "sa3", "sa4"}


def draft_label(name: str, names: Iterable[str]) -> str:
    """A first label for review, from the field name.

    A prefix most of the dataset's fields share is dropped (crash_ in crash_severity), involving_x
    reads as X involved, and count_x as X.
    """
    heads = [n.split("_", 1)[0] for n in names if "_" in n]
    words = name.split("_")
    if len(words) > 1 and heads.count(words[0]) >= max(3, len(heads) // 4):
        words = words[1:]
    if words[0] == "count" and len(words) > 1:
        words = words[1:]
    tail = ""
    if words[0] == "involving" and len(words) > 1:
        words, tail = words[1:], " involved"
    return _words("_".join(words)) + tail


def _words(name: str) -> str:
    text = " ".join(w.upper() if w in ACRONYMS else w for w in name.split("_"))
    return text[:1].upper() + text[1:]


@dataclass(frozen=True)
class Publisher:
    name: str
    short: str
    jurisdiction: str
    url: str


@dataclass(frozen=True)
class Licence:
    id: str
    evidence: str
    attribution: str
    portal_id: str = ""
    # For a file with no portal record: words of the evidence page that grant the licence. The
    # fetch reads the page every run and stops when they are gone.
    statement: str = ""
    # The date the evidence page was read and the licence decided for this entry. Each fetch
    # records in the version's manifest where and when it read the licence again.
    reviewed: str = field(default="", repr=False, compare=False)

    @property
    def open(self) -> bool:
        return self.id in OPEN_LICENCES

    @property
    def title(self) -> str:
        return OPEN_LICENCES.get(self.id, (self.id, ""))[0]

    @property
    def url(self) -> str:
        return OPEN_LICENCES.get(self.id, ("", ""))[1]

    @property
    def condition(self) -> str:
        return LICENCE_CONDITIONS.get(self.id, "")


@dataclass(frozen=True)
class TableSpec:
    """One table of a database: its upstream name, its allow-listed fields and its key."""

    name: str
    source: str
    fields: tuple[Field, ...]
    description: str = ""
    key: tuple[str, ...] = ()
    # The first version whose archive no longer carries the table.
    until: str = ""

    def field(self, name: str) -> Field:
        for f in self.fields:
            if f.name == name:
                return f
        raise KeyError(name)


@dataclass(frozen=True)
class View:
    """A query over the tables the publisher ships beside them, kept in the database file."""

    name: str
    sql: str
    description: str = ""
    # A column of the view the page's example query groups by.
    example: str = ""


@dataclass(frozen=True)
class Database:
    # A pattern matched against each member of the publisher's archive; its `table` group names
    # the table the member belongs to, so a release split by state loads as one table.
    member_match: str
    delimiter: str = ","
    encoding: str = "utf-8"


@dataclass(frozen=True)
class Period:
    """The date field a table is split on, and the length of each part.

    Parts in the newest `revision_window` periods are open; older ones are finished and written
    once.
    """

    field: str
    grain: Grain
    revision_window: int = 2


@dataclass(frozen=True)
class Source:
    adapter: str
    url: str
    portal: str = ""
    package: str = ""
    resource: str = ""
    cadence: str = ""
    encoding: str = ""
    # The column separator of a text file, when it is not a comma: "tab" or the character itself.
    delimiter: str = ""
    # True when the file's host turns automated clients away. The fetch reads the portal's record
    # and reports when the file has changed; a person downloads it and runs the fetch with --file.
    manual: bool = False
    # For a stack of workbooks whose header sits on a different row in each: the first cell of
    # the header row.
    header_match: str = ""
    # For a stack whose files each hold several small tables: a pattern for the title above each
    # table, whose `section` group names the table. Every cell is read as its own row. This and the
    # options below shape the fetched bytes, not the build, so they stay out of the repr the build
    # cache keys on.
    section_match: str = field(default="", repr=False)
    # For a stack: header rows below the matched one, a pattern for the rows that name a group
    # of the rows below them, footnote numbers at the end of the first cell, and a pattern whose
    # first group is what the (file) column takes from each file's name.
    header_depth: int = field(default=1, repr=False)
    group_match: str = field(default="", repr=False)
    footnote_marks: bool = field(default=False, repr=False)
    file_match: str = field(default="", repr=False)
    as_at_regex: str = ""
    release_regex: str = ""
    sheet: str = ""
    # A sheet the publisher renames each release, found by pattern; exactly one sheet matches.
    sheet_match: str = ""
    header_row: int = 1
    # A publisher that adds a file (or a package) for each release instead of replacing one is
    # followed by name: the newest match is fetched.
    package_match: str = ""
    resource_match: str = ""
    # The data file inside a zip the publisher serves, by name.
    member: str = ""
    # A licence file inside that zip: each new download must still carry licence.statement in it.
    licence_member: str = field(default="", repr=False)
    # An API that answers a search: the search, and the providers whose rows are taken, by id.
    search: str = ""
    providers: tuple[str, ...] = ()
    # A live feed: a view of what is current, with no change date of its own. It is fetched daily,
    # and each day it changes is one version dated by that day.
    feed: bool = False
    # The element each row is read from, for an XML file, or the dotted path to the list of
    # records in a JSON file.
    record: str = ""
    # A list in each JSON record that gives one row per element.
    explode: str = ""
    # The file's format when its URL does not end in one, such as a WFS request: geojson, csv or xml.
    format: str = ""
    # A WFS GetFeature that caps each answer: the features asked for per request, read page by page
    # with startIndex into one GeoJSON file.
    page_size: int = 0
    # The earliest as-at date of the earlier releases a package still lists that are kept too.
    backfill_from: str = ""
    # Where the publisher moved the header: (version, row) pairs, each the header row of the
    # versions dated before that version. Later versions use header_row.
    header_row_before: tuple[tuple[str, int], ...] = ()

    def header_row_for(self, version: str) -> int:
        """The header row of the source file of one version."""
        return next((r for v, r in self.header_row_before if version < v), self.header_row)


def _sheet_match(src: RawSource, ctx: str) -> str:
    pattern = str(src.get("sheet_match", ""))
    if pattern and src.get("sheet"):
        msg = f"{ctx}: source names a sheet or a sheet_match, not both"
        raise RegisterError(msg)
    try:
        re.compile(pattern)
    except re.error as e:
        msg = f"{ctx}: source.sheet_match is not a valid pattern: {e}"
        raise RegisterError(msg) from e
    return pattern


def _header_rows_before(raw: object, ctx: str) -> tuple[tuple[str, int], ...]:
    if raw is None:
        return ()
    if not isinstance(raw, dict) or not raw:
        msg = f"{ctx}: source.header_row_before maps a version date to the header row before it"
        raise RegisterError(msg)
    out = []
    for v, r in raw.items():
        if not DATE_RE.match(str(v)) or not isinstance(r, int) or isinstance(r, bool) or r < 1:
            msg = f"{ctx}: source.header_row_before '{v}: {r}' is not a version date and a row"
            raise RegisterError(msg)
        out.append((str(v), r))
    return tuple(sorted(out))


def _check_backfill(ds: Dataset, ctx: str) -> None:
    """A backfill reads each earlier release by name and dates it by its own as-at date."""
    src = ds.source
    if not (src.adapter == "ckan-resource" and src.resource_match and src.as_at_regex):
        msg = (
            f"{ctx}: source.backfill_from needs a ckan-resource with resource_match and as_at_regex"
        )
        raise RegisterError(msg)
    if src.manual or ds.update != "release":
        msg = f"{ctx}: source.backfill_from is for a release whose files the fetch downloads"
        raise RegisterError(msg)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", src.backfill_from):
        msg = f"{ctx}: source.backfill_from is a date, YYYY-MM-DD"
        raise RegisterError(msg)


@dataclass(frozen=True)
class Dataset:
    slug: str
    title: str
    status: Status
    publisher: Publisher
    licence: Licence
    source: Source
    description: str = ""
    summary: str = ""
    collection: str = ""
    collection_title: str = ""
    key: tuple[str, ...] = ()
    partition_by: tuple[str, ...] = ()
    # The Parquet's row order, its bloom-filtered fields and its INT32 fields (docs/adr/0008).
    sort: tuple[str, ...] = ()
    lookup: tuple[str, ...] = ()
    int32: tuple[str, ...] = ()
    unpivot: str = ""
    wide: Wide | None = None
    geometry: Geometry | None = None
    # The place spine layers a point dataset is joined to by location (spine.LAYERS).
    enrich: tuple[str, ...] = ()
    fields: tuple[Field, ...] = ()
    suppression: tuple[str, ...] = ()
    # Each token the publisher writes in place of a value, with what it means, in the publisher's
    # words where it gives them. When set, each row records the token of every cell one emptied.
    markers: dict[str, str] = field(default_factory=dict)
    note: str = ""
    blocked_reason: str = ""
    planned: str = ""
    temporal_start: str = ""
    order: int = 100
    search_title: str = ""
    also_known_as: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    faq: tuple[tuple[str, str], ...] = ()
    collection_description: str = ""
    landing: str = ""
    row_label: str = ""
    topics: tuple[str, ...] = ()
    example: Example | None = None
    chart: Chart | None = None
    # The rows the page shows as a sample. It shapes no version's bytes, so it stays out of the repr.
    sample: Sample | None = field(default=None, repr=False)
    # Field sets a version's rollup weighs as the register's own questions, for counts no other
    # engine answers within its budget. Rollups are built after the build, so it is not in the repr.
    rollup: tuple[tuple[str, ...], ...] = field(default=(), repr=False)
    # Upstream columns knowingly left out, each with the reason, such as a third party's series.
    # They are recorded in the manifest and are not held as unknown.
    omit: dict[str, str] = field(default_factory=dict)
    # Why the publisher's own file is not republished beside each version, as when it carries a
    # column that omit leaves out for its terms. Empty republishes it.
    source_withheld: str = ""
    # The first version source_withheld applies to; empty applies it to every version.
    source_withheld_since: str = ""
    # The search phrase the collection page targets, given on the entry that carries the
    # collection description, so a collection and its largest table never target one phrase.
    collection_search_title: str = ""
    # A partition field whose values are places. Each value gets a page of its own rows.
    place_field: str = ""
    # Raised in a reviewed change whose code edit alters this dataset's built files: every
    # version, diff and history archive of it is built again (CONTRIBUTING.md).
    rebuild: int = 0
    # False keeps a dataset out of the query API; its files are served as usual. Neither field
    # shapes a version's bytes, so both stay out of the repr the build cache keys on.
    query: bool = field(default=True, repr=False)
    path: str = field(default="", repr=False, compare=False)
    extra: dict[str, object] = field(default_factory=dict)
    kind: Kind = "table"
    database: Database | None = None
    tables: tuple[TableSpec, ...] = ()
    # Every table the entry declares, when `tables` holds only one version's.
    every: tuple[TableSpec, ...] = field(default=(), repr=False)
    views: tuple[View, ...] = ()
    # The class decides when a fetch is cut as a snapshot and shapes no version's bytes. The
    # volatile columns decide which changed parts are revisions, so they stay in the key.
    update: Update = field(default="release", repr=False)
    volatile: tuple[str, ...] = ()
    # Recorded in each fetch's manifest when it is stored, and a version is split by the period
    # its own manifest names, so adding one to an entry never changes the versions before it.
    period: Period | None = field(default=None, repr=False)

    @property
    def publishable(self) -> bool:
        return self.status in ("live", "building") and self.licence.open

    @property
    def field_count(self) -> int:
        """Every published field: the table's, or in a database every table's."""
        return sum(len(t.fields) for t in self.tables) if self.tables else len(self.fields)

    def field(self, name: str) -> Field:
        for f in self.fields:
            if f.name == name:
                return f
        raise KeyError(name)

    @property
    def gone(self) -> tuple[TableSpec, ...]:
        """The tables this version's release no longer carries."""
        return tuple(t for t in self.every if t not in self.tables)

    def withholds(self, version: str) -> str:
        """Why this version's publisher file is not republished, or "" when it is."""
        return self.source_withheld if version >= self.source_withheld_since else ""

    def at(self, version: str) -> Dataset:
        """The entry as a version holds it: a database without the tables dropped by then."""
        every = self.every or self.tables
        kept = tuple(t for t in every if not t.until or version < t.until)
        if kept == self.tables:
            return self
        return replace(self, tables=kept, every=every if len(kept) < len(every) else ())

    def table(self, name: str) -> TableSpec:
        for t in self.tables:
            if t.name == name:
                return t
        raise KeyError(name)

    def wide_spec(self) -> Wide:
        """The wide table's layout, for code that runs only for an entry that declares one."""
        if self.wide is None:
            msg = f"{self.slug}: the entry declares no wide table"
            raise RegisterError(msg)
        return self.wide

    def geometry_spec(self) -> Geometry:
        """The geometry, for code that runs only for a layer that declares one."""
        if self.geometry is None:
            msg = f"{self.slug}: the entry declares no geometry"
            raise RegisterError(msg)
        return self.geometry

    def database_spec(self) -> Database:
        """The archive layout, for code that runs only for a database entry."""
        if self.database is None:
            msg = f"{self.slug}: the entry declares no database"
            raise RegisterError(msg)
        return self.database


def _bool(v: object, ctx: str) -> bool:
    if not isinstance(v, bool):
        msg = f"{ctx}: must be true or false"
        raise RegisterError(msg)
    return v


def _rebuild(v: object, ctx: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        msg = f"{ctx}: rebuild is a whole number, 0 or more"
        raise RegisterError(msg)
    return v


def _req(d: Mapping[str, object], key: str, ctx: str) -> object:
    if key not in d or d[key] in (None, ""):
        msg = f"{ctx}: missing '{key}'"
        raise RegisterError(msg)
    return d[key]


def spine_fields(keys: tuple[str, ...]) -> list[Field]:
    """The code and name fields each place spine layer adds, in the order the layers are named."""
    out = []
    for k in keys:
        layer = LAYERS[k]
        for name, label in (layer.code, layer.name):
            out.append(
                Field(
                    name=name,
                    source=f"{SOURCE_PREFIX}{k})",
                    label=label,
                    description=f"{'Code' if name == layer.code[0] else 'Name'} of the {layer.title} the point falls in. Joined by location from {layer.slug}, not published by the publisher.",
                )
            )
    return out


def parse(raw: RawEntry, ctx: str) -> Dataset:  # noqa: C901, PLR0912, PLR0915 - one check per register field, in the entry's order
    slug = str(_req(raw, "slug", ctx))
    if not SLUG_RE.match(slug):
        msg = f"{ctx}: bad slug '{slug}'"
        raise RegisterError(msg)
    status = str(_req(raw, "status", ctx))
    if status not in STATUSES:
        msg = f"{ctx}: status '{status}' not one of {STATUSES}"
        raise RegisterError(msg)
    pub = raw.get("publisher") or {}
    publisher = Publisher(
        name=str(_req(pub, "name", f"{ctx}.publisher")),
        short=str(pub.get("short") or pub["name"]),
        jurisdiction=str(_req(pub, "jurisdiction", f"{ctx}.publisher")),
        url=str(pub.get("url", "")),
    )
    if publisher.jurisdiction not in JURISDICTIONS:
        msg = f"{ctx}: jurisdiction '{publisher.jurisdiction}' unknown"
        raise RegisterError(msg)
    lic = raw.get("licence") or {}
    licence = Licence(
        id=str(_req(lic, "id", f"{ctx}.licence")),
        evidence=str(lic.get("evidence", "")),
        attribution=str(lic.get("attribution", "")),
        portal_id=str(lic.get("portal_id", "")),
        statement=" ".join(str(lic.get("statement", "")).split()),
        reviewed=str(lic.get("reviewed", "")),
    )
    if licence.reviewed and not DATE_RE.match(licence.reviewed):
        msg = f"{ctx}: licence.reviewed is a date, YYYY-MM-DD"
        raise RegisterError(msg)
    src = raw.get("source") or {}
    source = Source(
        adapter=str(src.get("adapter", "none")),
        url=str(_req(src, "url", f"{ctx}.source")),
        portal=str(src.get("portal", "")),
        package=str(src.get("package", "")),
        resource=str(src.get("resource", "")),
        cadence=str(src.get("cadence", "")),
        encoding=str(src.get("encoding", "")),
        delimiter=str(src.get("delimiter", "")),
        manual=_bool(src.get("manual", False), f"{ctx}.source.manual"),
        header_match=str(src.get("header_match", "")),
        section_match=str(src.get("section_match", "")),
        header_depth=int(src.get("header_depth", 1)),
        group_match=str(src.get("group_match", "")),
        footnote_marks=_bool(src.get("footnote_marks", False), f"{ctx}.source.footnote_marks"),
        file_match=str(src.get("file_match", "")),
        as_at_regex=str(src.get("as_at_regex", "")),
        release_regex=str(src.get("release_regex", "")),
        sheet=str(src.get("sheet", "")),
        sheet_match=_sheet_match(src, ctx),
        header_row=int(src.get("header_row", 1)),
        package_match=str(src.get("package_match", "")),
        resource_match=str(src.get("resource_match", "")),
        member=str(src.get("member", "")),
        licence_member=str(src.get("licence_member", "")),
        search=str(src.get("search", "")),
        providers=tuple(str(x) for x in (src.get("providers") or [])),
        feed=_bool(src.get("feed", False), f"{ctx}.source.feed"),
        record=str(src.get("record", "")),
        explode=str(src.get("explode", "")),
        format=str(src.get("format", "")).lstrip(".").lower(),
        page_size=int(src.get("page_size", 0)),
        backfill_from=str(src.get("backfill_from", "")),
        header_row_before=_header_rows_before(src.get("header_row_before"), ctx),
    )
    if source.manual and source.adapter not in ("ckan-resource", "ckan-stack"):
        msg = f"{ctx}: source.manual needs a ckan-resource or ckan-stack, whose portal records date it"
        raise RegisterError(msg)
    if "browser" in src:
        msg = f"{ctx}: source.browser is now source.manual"
        raise RegisterError(msg)
    if source.explode and not source.record:
        msg = f"{ctx}: source.explode names a list inside the records source.record points to"
        raise RegisterError(msg)
    if source.delimiter and source.delimiter != "tab" and len(source.delimiter) != 1:
        msg = f"{ctx}: source.delimiter is 'tab' or one character"
        raise RegisterError(msg)
    for k in ("package_match", "resource_match", "section_match", "group_match", "file_match"):
        try:
            re.compile(getattr(source, k))
        except re.error as e:
            msg = f"{ctx}: source.{k} is not a valid pattern: {e}"
            raise RegisterError(msg) from e
    if "chart_where" in raw:
        msg = f"{ctx}: chart_where is now chart.where"
        raise RegisterError(msg)
    kind = str(raw.get("kind", "table"))
    if kind not in KINDS:
        msg = f"{ctx}: kind '{kind}' not one of {KINDS}"
        raise RegisterError(msg)
    fields = _fields(raw.get("fields") or [], ctx)
    seen = {f.name for f in fields}
    geometry = _geometry(raw.get("geometry"), seen, ctx)
    enrich = tuple(str(x) for x in raw.get("enrich") or ())
    if enrich:
        if not geometry or geometry["kind"] != "point":
            msg = f"{ctx}: enrich joins points to the place spine; declare point geometry"
            raise RegisterError(msg)
        for k in enrich:
            if k not in LAYERS:
                msg = f"{ctx}: enrich '{k}' is not a spine layer, one of {sorted(LAYERS)}"
                raise RegisterError(msg)
        if len(set(enrich)) < len(enrich):
            msg = f"{ctx}: enrich names a layer twice"
            raise RegisterError(msg)
        for f in spine_fields(enrich):
            if f.name in seen:
                msg = f"{ctx}: field '{f.name}' is the spine's; rename the publisher's"
                raise RegisterError(msg)
            fields.append(f)
            seen.add(f.name)
    key = tuple(raw.get("key") or ())
    partition_by = tuple(raw.get("partition_by") or ())
    for k in (*key, *partition_by):
        if k not in seen:
            msg = f"{ctx}: key/partition field '{k}' is not a declared field"
            raise RegisterError(msg)
        if any(f.name == k and f.since for f in fields):
            msg = f"{ctx}: key/partition field '{k}' cannot have since, as its earlier versions hold null"
            raise RegisterError(msg)
        if any(f.name == k and f.until for f in fields):
            msg = f"{ctx}: key/partition field '{k}' cannot have until, as its later versions hold null"
            raise RegisterError(msg)
    unpivot = str((raw.get("unpivot") or {}).get("headers", "")) if raw.get("unpivot") else ""
    if unpivot and raw.get("wide"):
        msg = f"{ctx}: a table is read as wide or unpivoted, not both"
        raise RegisterError(msg)
    if unpivot:
        if unpivot not in UNPIVOT_HEADERS:
            msg = f"{ctx}: unpivot.headers '{unpivot}' not one of {UNPIVOT_HEADERS}"
            raise RegisterError(msg)
        for marker in (HEADER_SOURCE, CELL_SOURCE):
            if sum(1 for f in fields if f.source == marker) != 1:
                msg = f"{ctx}: unpivot needs exactly one field with source '{marker}'"
                raise RegisterError(msg)
    wide = _wide(raw["wide"], fields, ctx) if raw.get("wide") else None
    ds = Dataset(
        slug=slug,
        title=str(_req(raw, "title", ctx)),
        status=status,
        publisher=publisher,
        licence=licence,
        source=source,
        description=str(raw.get("description", "")).strip(),
        summary=str(raw.get("summary", "")).strip(),
        collection=str(raw.get("collection", "")),
        collection_title=str(raw.get("collection_title", "")),
        key=key,
        partition_by=partition_by,
        **_profile(raw, fields, kind, ctx),
        unpivot=unpivot,
        wide=wide,
        geometry=geometry,
        enrich=enrich,
        fields=tuple(fields),
        suppression=tuple(raw.get("suppression") or ()),
        markers=(
            _markers(raw.get("markers"), fields, tuple(raw.get("suppression") or ()), ctx)
            if kind != "database"
            else {}
        ),
        note=str(raw.get("note", "")).strip(),
        blocked_reason=str(raw.get("blocked_reason", "")).strip(),
        planned=str(raw.get("planned", "")).strip(),
        temporal_start=str(raw.get("temporal_start", "")),
        order=int(raw.get("order", 100)),
        search_title=str(raw.get("search_title", "")).strip(),
        also_known_as=tuple(str(x) for x in raw.get("also_known_as") or ()),
        keywords=tuple(str(x) for x in raw.get("keywords") or ()),
        faq=tuple(
            (str(_req(q, "q", f"{ctx}.faq[{i}]")), str(_req(q, "a", f"{ctx}.faq[{i}]")))
            for i, q in enumerate(raw.get("faq") or ())
        ),
        collection_description=str(raw.get("collection_description", "")).strip(),
        landing=str(raw.get("landing", "")),
        row_label=str(raw.get("row_label", "")).strip(),
        topics=tuple(str(x) for x in raw.get("topics") or ()),
        example=_example(raw.get("example"), fields, ctx),
        chart=_chart(raw.get("chart"), fields, ctx),
        sample=_sample(raw.get("sample"), fields, ctx),
        rollup=_rollup(raw.get("rollup"), fields, ctx),
        collection_search_title=str(raw.get("collection_search_title", "")).strip(),
        place_field=str(raw.get("place_field", "")).strip(),
        rebuild=_rebuild(raw.get("rebuild", 0), ctx),
        query=_bool(raw.get("query", True), f"{ctx}.query") and kind == "table",
        omit=_omit(raw.get("omit"), fields, ctx),
        **_source_withheld(raw.get("source_withheld"), ctx),
        kind=kind,
        **(_database(raw, ctx) if kind == "database" else {}),
        **_update(raw, fields, key, ctx, kind=kind, geometry=geometry),
    )
    if kind == "database":
        for k in (
            "fields",
            "key",
            "partition_by",
            "sort",
            "lookup",
            "int32",
            "geometry",
            "wide",
            "unpivot",
            "omit",
        ):
            if raw.get(k):
                msg = f"{ctx}: a database has no top-level {k}; it goes on a table"
                raise RegisterError(msg)
        # A database's cells are typed by DuckDB with no suppressed flag, so a release that
        # suppresses cells is not a database until that is built.
        if raw.get("suppression") or raw.get("markers"):
            msg = f"{ctx}: a database does not support suppression or markers"
            raise RegisterError(msg)
        # The archive is linked whole, so there is no source file to leave out.
        if raw.get("source_withheld"):
            msg = f"{ctx}: a database does not support source_withheld"
            raise RegisterError(msg)
    labels = [f.display for f in ds.fields]
    if len(set(labels)) < len(labels):
        msg = f"{ctx}: a spine column's label is also a publisher field's label"
        raise RegisterError(msg)
    if ds.place_field and ds.place_field not in partition_by:
        msg = f"{ctx}: place_field '{ds.place_field}' is not a partition_by field"
        raise RegisterError(msg)
    if ds.collection_search_title and not ds.collection_description:
        msg = f"{ctx}: collection_search_title goes on the entry with collection_description"
        raise RegisterError(msg)
    if ds.source.adapter == "ala" and not (ds.source.search and ds.source.providers):
        msg = f"{ctx}: an ala source needs a search and providers"
        raise RegisterError(msg)
    if ds.status in ("live", "building"):
        if not ds.licence.open:
            msg = f"{ctx}: status '{ds.status}' needs an open licence, got {ds.licence.id}"
            raise RegisterError(msg)
        # A draft is built for review before a person has read the licence; a live entry has been.
        for k in ("evidence", "attribution", *(("reviewed",) if ds.status == "live" else ())):
            if not getattr(ds.licence, k):
                msg = f"{ctx}: status '{ds.status}' needs licence.{k}"
                raise RegisterError(msg)
        if ds.status == "live" and not (ds.tables if kind == "database" else ds.fields):
            msg = f"{ctx}: a live dataset needs a field allow-list"
            raise RegisterError(msg)
        if ds.status == "live":
            # The search-facing text is part of publishing, so a live entry cannot skip it.
            for k, n in (("search_title", 1), ("also_known_as", 2), ("keywords", 3), ("faq", 1)):
                v = getattr(ds, k)
                if (len(v) if isinstance(v, tuple) else int(bool(v))) < n:
                    raise RegisterError(
                        f"{ctx}: a live dataset needs {k}"
                        + (f" with at least {n} entries" if n > 1 else "")
                    )

        if ds.status == "live" and ds.source.adapter == "none":
            msg = f"{ctx}: a live dataset needs a fetch adapter"
            raise RegisterError(msg)
        # A topic is how the home page and the topic pages find a served entry.
        if ds.status == "live" and not ds.topics:
            msg = f"{ctx}: a live dataset needs at least one topic"
            raise RegisterError(msg)
        if (
            ds.source.adapter in ("file", "file-stack", "kiwis", "aihw")
            and not ds.licence.statement
        ):
            msg = f"{ctx}: a {ds.source.adapter} source needs licence.statement, the evidence page's own words"
            raise RegisterError(msg)
        if ds.source.licence_member and not ds.licence.statement:
            msg = f"{ctx}: source.licence_member needs licence.statement, the words that file must carry"
            raise RegisterError(msg)
        if ds.source.adapter == "aihw" and not ds.source.resource_match:
            msg = f"{ctx}: an aihw source needs resource_match, the file's listed title"
            raise RegisterError(msg)
        if ds.source.adapter == "zenodo" and not (ds.source.package and ds.source.resource_match):
            msg = f"{ctx}: a zenodo source needs package (the concept record id) and resource_match"
            raise RegisterError(msg)
        if ds.source.adapter == "kiwis" and not (
            ds.source.search and ds.source.package and ds.source.resource in ("stations", "values")
        ):
            msg = (
                f"{ctx}: a kiwis source needs search (the parameter), package (the series name) "
                "and resource, stations or values"
            )
            raise RegisterError(msg)
        if ds.source.adapter == "ckan-stack" and not (
            ds.source.portal
            and ds.source.package
            and ds.source.package_match
            and ds.source.header_match
        ):
            msg = (
                f"{ctx}: a ckan-stack source needs portal, package (the search text), package_match "
                "and header_match"
            )
            raise RegisterError(msg)
        if ds.source.adapter == "file-stack" and not (
            ds.source.resource_match and ds.source.header_match
        ):
            msg = (
                f"{ctx}: a file-stack source needs resource_match (the pattern each file's link "
                "matches) and header_match"
            )
            raise RegisterError(msg)
        if ds.source.adapter == "ckan-resource":
            # With package_match, package is the search text; a blank search would see only the
            # portal's newest page of packages.
            if not ds.source.package:
                msg = f"{ctx}: source needs package, the search text for package_match"
                raise RegisterError(msg)
            if not (ds.source.resource or ds.source.resource_match):
                msg = f"{ctx}: source needs resource or resource_match"
                raise RegisterError(msg)
        if ds.source.backfill_from:
            _check_backfill(ds, ctx)
    for topic in ds.topics:
        if topic not in TOPICS:
            msg = f"{ctx}: unknown topic '{topic}', the topics are {sorted(TOPICS)}"
            raise RegisterError(msg)
    if ds.licence.id in CLOSED_LICENCES and ds.status != "blocked":
        msg = f"{ctx}: licence {ds.licence.id} must be status 'blocked'"
        raise RegisterError(msg)
    if ds.status == "blocked" and not ds.blocked_reason:
        msg = f"{ctx}: blocked needs blocked_reason"
        raise RegisterError(msg)
    return ds


class _DatabaseParts(TypedDict, total=False):
    database: Database
    tables: tuple[TableSpec, ...]
    views: tuple[View, ...]


class _Profile(TypedDict):
    sort: tuple[str, ...]
    lookup: tuple[str, ...]
    int32: tuple[str, ...]


def _profile(raw: RawEntry, fields: list[Field], kind: str, ctx: str) -> _Profile:
    """The Parquet profile an entry declares.

    `sort`, `lookup` and `int32` must be declared fields, each named once. A boolean has two
    values, which a bloom filter cannot tell apart, and only an integer field can be INT32.
    """
    by = {f.name: f for f in fields}
    out = {}
    for name in ("sort", "lookup", "int32"):
        val = raw.get(name) or []
        if val and kind == "database":
            # A database's tables keep the publisher's order and DuckDB's types.
            msg = f"{ctx}: {name} is for a table entry; a kind: database entry takes none"
            raise RegisterError(msg)
        if not isinstance(val, list):
            msg = f"{ctx}: {name} is a list of fields"
            raise RegisterError(msg)
        names = tuple(str(v) for v in val)
        if len(set(names)) < len(names):
            msg = f"{ctx}: {name} names a field twice"
            raise RegisterError(msg)
        for n in names:
            if n not in by:
                msg = f"{ctx}: {name} field '{n}' is not a declared field"
                raise RegisterError(msg)
            if name == "lookup" and by[n].type == "boolean":
                msg = f"{ctx}: lookup field '{n}' is a boolean"
                raise RegisterError(msg)
            if name == "int32" and by[n].type != "integer":
                msg = f"{ctx}: int32 field '{n}' is not an integer"
                raise RegisterError(msg)
        out[name] = names
    return {"sort": out["sort"], "lookup": out["lookup"], "int32": out["int32"]}


class _Update(TypedDict):
    update: Update
    volatile: tuple[str, ...]
    period: Period | None


def _update(  # noqa: C901, PLR0913 - one check per rule of the update class; the options are keyword-only
    raw: RawEntry,
    fields: list[Field],
    key: tuple[str, ...],
    ctx: str,
    *,
    kind: str,
    geometry: Geometry | None,
) -> _Update:
    """The update class, its volatile columns and the period a table is split on."""
    update = str(raw.get("update", "release"))
    if update not in UPDATES:
        msg = f"{ctx}: update '{update}' not one of {UPDATES}"
        raise RegisterError(msg)
    by = {f.name: f for f in fields}
    volatile = tuple(str(x) for x in raw.get("volatile") or ())
    if update != "release":
        if kind != "table":
            msg = f"{ctx}: a {update} source is one table"
            raise RegisterError(msg)
        # The change log compares fetches row by row, which needs the rows' own key.
        if not key:
            msg = f"{ctx}: a {update} source needs a key"
            raise RegisterError(msg)
        if (raw.get("source") or {}).get("feed"):
            msg = f"{ctx}: update: feed replaces source.feed; give one"
            raise RegisterError(msg)
    elif volatile:
        msg = f"{ctx}: volatile columns are for a rolling source or a feed"
        raise RegisterError(msg)
    for v in volatile:
        if v not in by:
            msg = f"{ctx}: volatile '{v}' is not a declared field"
            raise RegisterError(msg)
        if v in key:
            msg = f"{ctx}: volatile '{v}' is part of the key"
            raise RegisterError(msg)
    period = _period(raw.get("period"), by, kind, geometry, ctx)
    if update == "feed" and period is None:
        msg = f"{ctx}: a feed's history grows without end, so it needs a period"
        raise RegisterError(msg)
    return {"update": update, "volatile": volatile, "period": period}


def _period(
    p: object, by: dict[str, Field], kind: str, geometry: Geometry | None, ctx: str
) -> Period | None:
    if not p:
        return None
    if not isinstance(p, dict) or not set(p) <= {"field", "grain", "revision_window"}:
        msg = f"{ctx}: period takes field, grain and revision_window"
        raise RegisterError(msg)
    name = str(_req(p, "field", f"{ctx}.period"))
    grain = str(_req(p, "grain", f"{ctx}.period"))
    window = int(p.get("revision_window", 2))
    if kind != "table":
        msg = f"{ctx}: a database is not split into periods"
        raise RegisterError(msg)
    if geometry and geometry.get("kind") != "point":
        msg = f"{ctx}: a {geometry['kind']} layer is not split into periods"
        raise RegisterError(msg)
    if grain not in GRAINS:
        msg = f"{ctx}: period.grain '{grain}' not one of {GRAINS}"
        raise RegisterError(msg)
    period = Period(field=name, grain=grain, revision_window=window)
    f = by.get(period.field)
    if f is None:
        msg = f"{ctx}: period.field '{period.field}' is not a declared field"
        raise RegisterError(msg)
    if f.type not in ("date", "datetime") and not (f.type == "integer" and period.grain == "year"):
        msg = f"{ctx}: period.field is a date or datetime field, or an integer year for grain year"
        raise RegisterError(msg)
    if period.revision_window < 1:
        msg = f"{ctx}: period.revision_window counts the open periods, at least 1"
        raise RegisterError(msg)
    return period


LABEL_MAX = 60


class _Withheld(TypedDict):
    source_withheld: str
    source_withheld_since: str


def _source_withheld(v: object, ctx: str) -> _Withheld:
    """A reason for every version, or {since, reason} for the versions from a date on."""
    if v is None or isinstance(v, str):
        return {"source_withheld": (v or "").strip(), "source_withheld_since": ""}
    if isinstance(v, dict) and set(v) == {"since", "reason"} and isinstance(v["reason"], str):
        since, reason = str(v["since"]), v["reason"].strip()
        if DATE_RE.match(since) and reason:
            return {"source_withheld": reason, "source_withheld_since": since}
    msg = f"{ctx}: source_withheld is the reason, or since (a version date, YYYY-MM-DD) and reason"
    raise RegisterError(msg)


def _span(f: RawField, fctx: str) -> tuple[str, str]:
    """A field's since and until: the versions whose source carries its column."""
    since = str(f.get("since") or "")
    until = str(f.get("until") or "")
    for word, v in (("since", since), ("until", until)):
        if v and not DATE_RE.match(v):
            msg = f"{fctx}: {word} '{v}' is not a version date, YYYY-MM-DD"
            raise RegisterError(msg)
    if since and until and until <= since:
        msg = f"{fctx}: until '{until}' is not after since '{since}'"
        raise RegisterError(msg)
    return since, until


def _by_date(f: RawField, fctx: str) -> bool:
    v = f.get("by_date", False)
    if not isinstance(v, bool) or (v and not (f.get("since") or f.get("until"))):
        msg = f"{fctx}: by_date is true or false, and needs a since or an until"
        raise RegisterError(msg)
    return v


def _fields(raw: list[RawField], ctx: str) -> list[Field]:
    fields = []
    seen = set()
    for i, f in enumerate(raw):
        fctx = f"{ctx}.fields[{i}]"
        name = str(_req(f, "name", fctx))
        if not FIELD_RE.match(name):
            msg = f"{fctx}: bad field name '{name}'"
            raise RegisterError(msg)
        if name in seen:
            msg = f"{fctx}: duplicate field '{name}'"
            raise RegisterError(msg)
        seen.add(name)
        ftype = str(f.get("type", "string"))
        if ftype not in TYPES:
            msg = f"{fctx}: type '{ftype}' not one of {TYPES}"
            raise RegisterError(msg)
        since, until = _span(f, fctx)
        fields.append(
            Field(
                name=name,
                source=str(_req(f, "source", fctx)),
                type=ftype,
                description=str(f.get("description", "")),
                true_values=tuple(f.get("true_values", Field.true_values)),
                false_values=tuple(f.get("false_values", Field.false_values)),
                date_format=str(f.get("date_format", "%Y-%m-%d")),
                note=str(f.get("note", "")),
                null_values=tuple(str(v) for v in f.get("null_values") or ()),
                label=str(f.get("label", "")).strip(),
                references=str(f.get("references", "")).strip(),
                was=tuple(str(v) for v in f.get("was") or ()),
                since=since,
                until=until,
                by_date=_by_date(f, fctx),
            )
        )
    labels = [f.display for f in fields]
    for fld in fields:
        if len(fld.label) > LABEL_MAX:
            msg = f"{ctx}: label for '{fld.name}' is over 60 characters"
            raise RegisterError(msg)
        # The explorer names its columns by label, so a label must not be another field's name.
        if labels.count(fld.display) > 1 or fld.label in seen:
            msg = f"{ctx}: label '{fld.display}' is not unique"
            raise RegisterError(msg)
    return fields


def _database(raw: RawEntry, ctx: str) -> _DatabaseParts:  # noqa: C901, PLR0912, PLR0915 - one check per database field
    """The tables, views and archive layout of a database entry."""
    db = raw.get("database") or {}
    match = str(_req(db, "member_match", f"{ctx}.database"))
    try:
        if "table" not in re.compile(match).groupindex:
            msg = f"{ctx}: database.member_match needs a (?P<table>...) group"
            raise RegisterError(msg)
    except re.error as e:
        msg = f"{ctx}: database.member_match is not a valid pattern: {e}"
        raise RegisterError(msg) from e
    delimiter = str(db.get("delimiter", ","))
    if delimiter == "tab":
        delimiter = "\t"
    if len(delimiter) != 1:
        msg = f"{ctx}: database.delimiter is 'tab' or one character"
        raise RegisterError(msg)
    tables = []
    names: set[str] = set()
    sources: set[str] = set()
    for i, t in enumerate(raw.get("tables") or []):
        tctx = f"{ctx}.tables[{i}]"
        name = str(_req(t, "name", tctx))
        if not FIELD_RE.match(name):
            msg = f"{tctx}: bad table name '{name}'"
            raise RegisterError(msg)
        if name in names:
            msg = f"{tctx}: duplicate table '{name}'"
            raise RegisterError(msg)
        names.add(name)
        source = str(_req(t, "source", tctx))
        if source in sources:
            msg = f"{tctx}: two tables read the upstream table '{source}'"
            raise RegisterError(msg)
        sources.add(source)
        fields = _fields(t.get("fields") or [], tctx)
        if not fields:
            msg = f"{tctx}: a table needs a field allow-list"
            raise RegisterError(msg)
        key = tuple(str(k) for k in t.get("key") or ())
        declared = {f.name for f in fields}
        for k in key:
            if k not in declared:
                msg = f"{tctx}: key field '{k}' is not a declared field"
                raise RegisterError(msg)
        until = str(t.get("until") or "")
        if until and not DATE_RE.match(until):
            msg = f"{tctx}: until '{until}' is not a version date, YYYY-MM-DD"
            raise RegisterError(msg)
        tables.append(
            TableSpec(
                name=name,
                source=source,
                fields=tuple(fields),
                description=str(t.get("description", "")).strip(),
                key=key,
                until=until,
            )
        )
    by_name = {t.name: t for t in tables}
    for spec in tables:
        for f in spec.fields:
            if not f.references:
                continue
            target, _, column = f.references.partition(".")
            if target not in by_name or column not in {x.name for x in by_name[target].fields}:
                msg = f"{ctx}.tables: {spec.name}.{f.name} references '{f.references}', which is not a table.field here"
                raise RegisterError(msg)
            until = by_name[target].until
            if until and not (spec.until and spec.until <= until):
                msg = f"{ctx}.tables: {spec.name}.{f.name} references {target}, which ends before {until}, so {spec.name} needs an until no later"
                raise RegisterError(msg)
    views = []
    for i, v in enumerate(raw.get("views") or []):
        vctx = f"{ctx}.views[{i}]"
        name = str(_req(v, "name", vctx))
        if not FIELD_RE.match(name) or name in names:
            msg = f"{vctx}: bad or duplicate view name '{name}'"
            raise RegisterError(msg)
        names.add(name)
        sql = str(_req(v, "sql", vctx)).strip()
        for spec in tables:
            if spec.until and re.search(rf"\b{spec.name}\b", sql, re.IGNORECASE):
                msg = f"{vctx}: reads {spec.name}, which has until, so later versions could not create it"
                raise RegisterError(msg)
        views.append(
            View(
                name=name,
                sql=sql,
                description=str(v.get("description", "")).strip(),
                example=str(v.get("example", "")).strip(),
            )
        )
    return {
        "database": Database(
            member_match=match, delimiter=delimiter, encoding=str(db.get("encoding", "utf-8"))
        ),
        "tables": tuple(tables),
        "views": tuple(views),
    }


def _wide(raw: RawWide, fields: list[Field], ctx: str) -> Wide:  # noqa: C901 - one check per wide-layout field
    unknown = set(raw) - WIDE_KEYS
    if unknown:
        msg = f"{ctx}: wide has unknown keys {sorted(unknown)}"
        raise RegisterError(msg)
    w: Wide = {
        "sheets": [str(x) for x in raw.get("sheets") or ()],
        "header_row": int(raw.get("header_row", 1)),
        "header_rows": int(raw.get("header_rows", 1)),
        "first_column": int(raw.get("first_column", 1)),
        "row_headers": int(raw.get("row_headers", 1)),
        "fill_down": [int(x) for x in raw.get("fill_down") or ()],
        # Only columns whose last header matches are cells; the rest are held, like a column
        # of notes or a derived percentage beside the years.
        "column_match": str(raw.get("column_match", "")),
        # A publisher that names the sheet for the period it covers renames it each release.
        "sheet_match": str(raw.get("sheet_match", "")),
    }
    for k in ("column_match", "sheet_match"):
        try:
            re.compile(w[k])
        except re.error as e:
            msg = f"{ctx}: wide.{k} is not a valid pattern: {e}"
            raise RegisterError(msg) from e
    if w["sheets"] and w["sheet_match"]:
        msg = f"{ctx}: wide names sheets or a sheet_match, not both"
        raise RegisterError(msg)
    if min(w["header_row"], w["header_rows"], w["first_column"]) < 1 or w["row_headers"] < 0:
        msg = f"{ctx}: wide rows and columns count from 1"
        raise RegisterError(msg)
    cells = [f for f in fields if f.source == CELL_SOURCE]
    measures = [f for f in fields if CELL_OF_RE.match(f.source)]
    if bool(cells) == bool(measures) or len(cells) > 1:
        msg = f"{ctx}: wide needs one field with source '{CELL_SOURCE}' or fields with '(cell: <header>)'"
        raise RegisterError(msg)
    # With one cell per value of the last header row, that row names fields instead of a value.
    levels = w["header_rows"] - 1 if measures else w["header_rows"]
    for f in fields:
        rm, cm = ROW_HEADER_RE.match(f.source), COLUMN_HEADER_RE.match(f.source)
        ok = (
            f.source in (SHEET_SOURCE, CELL_SOURCE)
            or CELL_OF_RE.match(f.source)
            or (rm and 1 <= int(rm.group(1)) <= w["row_headers"])
            or (cm and 1 <= int(cm.group(1)) <= levels)
        )
        if not ok:
            msg = f"{ctx}: field '{f.name}' source '{f.source}' is not in the wide table"
            raise RegisterError(msg)
    sources = [f.source for f in fields]
    if len(set(sources)) < len(sources):
        msg = f"{ctx}: two fields of a wide table read the same source"
        raise RegisterError(msg)
    if any(not 1 <= p <= w["row_headers"] for p in w["fill_down"]):
        msg = f"{ctx}: wide.fill_down names a row header that is not there"
        raise RegisterError(msg)
    return w


GEOMETRY_KINDS = ("point", "polygon", "line")


def _geometry(raw: Geometry | None, seen: set[str], ctx: str) -> Geometry | None:
    """The geometry an entry declares.

    Points name their longitude and latitude fields; polygons and lines are read whole from a
    shapefile, GeoPackage or GeoJSON and carry their geometry beside the fields. `crs` is the
    publisher's datum.
    """
    if not raw:
        return None
    # A copy of the YAML's mapping, checked below; keys the build does not read pass through.
    g: Geometry = {**raw}
    g["kind"] = str(g.get("kind", "point"))
    if g["kind"] not in GEOMETRY_KINDS:
        msg = f"{ctx}: geometry.kind '{g['kind']}' not one of {GEOMETRY_KINDS}"
        raise RegisterError(msg)
    if not re.match(r"^EPSG:\d+$", str(g.get("crs", ""))):
        msg = f"{ctx}: geometry.crs is the publisher's datum, such as EPSG:7844"
        raise RegisterError(msg)
    if g["kind"] == "point":
        for k in ("lon", "lat"):
            if g.get(k) not in seen:
                msg = f"{ctx}: geometry.{k} is not a declared field"
                raise RegisterError(msg)
    elif g.get("lon") or g.get("lat"):
        msg = f"{ctx}: a {g['kind']} layer carries its geometry, not lon and lat"
        raise RegisterError(msg)
    return g


def _rollup(raw: object, fields: list[Field], ctx: str) -> tuple[tuple[str, ...], ...]:
    if raw is None:
        return ()
    ctx = f"{ctx}: rollup"
    names = {f.name for f in fields}
    if not isinstance(raw, list):
        msg = f"{ctx} is a list of field lists"
        raise RegisterError(msg)
    out: list[tuple[str, ...]] = []
    for s in raw:
        if (
            not isinstance(s, list)
            or not s
            or not all(isinstance(x, str) for x in s)
            or len(set(s)) != len(s)
            or not set(s) <= names
        ):
            msg = f"{ctx}: {s!r} must list distinct declared fields"
            raise RegisterError(msg)
        out.append(tuple(str(x) for x in s))
    return tuple(out)


def _markers(
    raw: object, fields: list[Field], suppression: tuple[str, ...], ctx: str
) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict) or not all(
        isinstance(v, str) and v.strip() and str(k).strip() for k, v in raw.items()
    ):
        msg = f"{ctx}: markers maps each token to what the publisher says it means"
        raise RegisterError(msg)
    tokens = {str(t) for t in suppression} | {v for f in fields for v in f.null_values}
    unknown = sorted(str(k) for k in raw if str(k) not in tokens)
    if unknown:
        msg = f"{ctx}: markers names {unknown}, which no suppression or null_values declares"
        raise RegisterError(msg)
    # A token left out would empty a cell with no marker, as if the publisher had left it blank.
    missing = sorted(tokens - {str(k) for k in raw})
    if missing:
        msg = f"{ctx}: markers does not say what {missing} mean"
        raise RegisterError(msg)
    return {str(k): " ".join(str(v).split()) for k, v in raw.items()}


def _omit(raw: object, fields: list[Field], ctx: str) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict) or not all(isinstance(v, str) and v.strip() for v in raw.values()):
        msg = f"{ctx}: omit maps each left-out upstream column to its reason"
        raise RegisterError(msg)
    declared = {f.source for f in fields}
    for col in raw:
        if col in declared:
            msg = f"{ctx}: omit names '{col}', which a field reads"
            raise RegisterError(msg)
    return {str(k): str(v).strip() for k, v in raw.items()}


# The query API's operators, and the SQL each one is for the chart.
WHERE_OPS = {"eq": "=", "neq": "!=", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}
AGGREGATES = ("sum", "avg", "min", "max")
# A where value that stands for the field's newest value in the version being built.
NEWEST = "newest"


def _where(raw: object, by: dict[str, Field], ctx: str) -> tuple[Condition, ...]:
    """Conditions on fields, as the register writes them.

    Each is field: value for an exact match, or field: {op: value, ...} for the query API's other
    operators, where neq may take a list.
    """
    if not isinstance(raw, dict):
        msg = f"{ctx}: where maps each field to a value"
        raise RegisterError(msg)
    out: list[Condition] = []
    for name, cond in raw.items():
        if name not in by:
            msg = f"{ctx}: where names '{name}', not a declared field"
            raise RegisterError(msg)
        for op, value in cond.items() if isinstance(cond, dict) else [("eq", cond)]:
            if op not in WHERE_OPS:
                msg = f"{ctx}: where.{name} operator '{op}' not one of {list(WHERE_OPS)}"
                raise RegisterError(msg)
            # A list under neq leaves out each value, such as a total and its percentage row.
            values = value if op == "neq" and isinstance(value, list) and value else [value]
            for v in values:
                if v is None or isinstance(v, (dict, list)):
                    msg = f"{ctx}: where.{name}.{op} needs a single value"
                    raise RegisterError(msg)
                text = ("true" if v else "false") if isinstance(v, bool) else str(v)
                out.append({"field": str(name), "op": op, "value": text})
    return tuple(out)


def _metric(raw: object, by: dict[str, Field], ctx: str) -> str:
    metric = str(raw)
    if metric == "count":
        return metric
    fn, _, name = metric.partition(".")
    if fn not in AGGREGATES or name not in by:
        msg = f"{ctx}: metric is count or one of {AGGREGATES}.<field>"
        raise RegisterError(msg)
    if by[name].type not in ("integer", "number"):
        msg = f"{ctx}: metric {metric} needs a numeric field"
        raise RegisterError(msg)
    return metric


def _example(raw: object, fields: list[Field], ctx: str) -> Example | None:
    """The dataset page's first query, chosen for what a reader comes to the table to ask.

    The query tile answers it and the console starts from it. Without it the build picks one from
    the field statistics.
    """
    if raw is None:
        return None
    ctx = f"{ctx}: example"
    if not isinstance(raw, dict) or not set(raw) <= {"where", "group", "metric", "label"}:
        msg = f"{ctx} takes where, group, metric and label"
        raise RegisterError(msg)
    by = {f.name: f for f in fields}
    # The tile shows the groups, so an example without one would answer with nothing to read.
    if raw.get("group") not in by:
        msg = f"{ctx}.group must name a declared field"
        raise RegisterError(msg)
    return {
        "filters": _where(raw.get("where") or {}, by, ctx),
        "group": (str(raw["group"]),),
        "metric": _metric(raw.get("metric", "count"), by, ctx),
        "label": str(raw.get("label", "")).strip(),
    }


def _chart(raw: object, fields: list[Field], ctx: str) -> Chart | None:
    """What the yearly chart and its sparkline draw, where the build's choice reads wrong.

    It applies where the example's measure or the build's choice of colour reads wrong: the rows
    kept, such as leaving out the crashes a publisher stopped recording, the field colour splits
    by (none for one series), the measure and its words. The rows themselves are never filtered.
    """
    if raw is None:
        return None
    ctx = f"{ctx}: chart"
    # A table of one period, or one whose only date is when a row was edited, has no year to draw.
    if raw == "none":
        return {"off": True, "where": (), "split": None, "metric": "", "label": "", "year": ""}
    if not isinstance(raw, dict) or not set(raw) <= {"where", "split", "metric", "label", "year"}:
        msg = f"{ctx} takes where, split, metric, label and year, or is none"
        raise RegisterError(msg)
    by = {f.name: f for f in fields}
    year = str(raw.get("year", ""))
    if year and (year not in by or by[year].type not in ("integer", "date", "datetime", "string")):
        msg = f"{ctx}.year must name an integer, date or financial-year field"
        raise RegisterError(msg)
    where = _where(raw.get("where") or {}, by, ctx)
    if any(w["value"] == NEWEST for w in where):
        msg = f"{ctx}.where cannot use {NEWEST}; the chart draws every year"
        raise RegisterError(msg)
    split = raw.get("split")
    if split is not None and split != "none" and split not in by:
        msg = f"{ctx}.split must name a declared field, or none"
        raise RegisterError(msg)
    return {
        "where": tuple({**w, "op": WHERE_OPS[w["op"]]} for w in where),
        "split": None if split is None else ("" if split == "none" else str(split)),
        "metric": _metric(raw["metric"], by, ctx) if raw.get("metric") else "",
        "label": str(raw.get("label", "")).strip(),
        "year": year,
    }


def _sample(raw: object, fields: list[Field], ctx: str) -> Sample | None:
    """The rows the dataset page shows, where the build's pick of the newest rows reads dull.

    It gives the rows kept, the order as the query API writes it, the field whose values take
    turns (none for no turns) and the words that say how the rows were picked.
    """
    if raw is None:
        return None
    ctx = f"{ctx}: sample"
    if not isinstance(raw, dict) or not set(raw) <= {"where", "order", "spread", "label"}:
        msg = f"{ctx} takes where, order, spread and label"
        raise RegisterError(msg)
    by = {f.name: f for f in fields}
    order = []
    for term in raw.get("order") or ():
        name, _, way = str(term).partition(".")
        if name not in by or way not in ("", "asc", "desc"):
            msg = f"{ctx}.order term '{term}' is not field, field.asc or field.desc"
            raise RegisterError(msg)
        order.append((name, way == "desc"))
    spread = raw.get("spread")
    if spread is not None and spread != "none" and spread not in by:
        msg = f"{ctx}.spread must name a declared field, or none"
        raise RegisterError(msg)
    where = _where(raw.get("where") or {}, by, ctx)
    if (raw.get("where") or raw.get("order")) and not str(raw.get("label", "")).strip():
        msg = f"{ctx} needs a label that says which rows its where and order pick"
        raise RegisterError(msg)
    return {
        "where": tuple({**w, "op": WHERE_OPS[w["op"]]} for w in where),
        "order": tuple(order),
        "spread": None if spread is None else ("" if spread == "none" else str(spread)),
        "label": str(raw.get("label", "")).strip(),
    }


@dataclass(frozen=True)
class Grant:
    id: str
    title: str
    url: str
    kind: str
    read: str
    hub: str
    grants: dict[str, str]
    condition: str = ""
    letter: str = ""


def parse_grant(raw: RawGrant, ctx: str, root: Path) -> Grant:
    gid = str(_req(raw, "id", ctx))
    if gid in CC_LICENCES or gid in CLOSED_LICENCES:
        msg = f"{ctx}: {gid} is a Creative Commons id, not a grant"
        raise RegisterError(msg)
    kind = str(_req(raw, "kind", ctx))
    if kind not in GRANT_KINDS:
        msg = f"{ctx}: kind '{kind}' not one of {GRANT_KINDS}"
        raise RegisterError(msg)
    read = str(_req(raw, "read", ctx))
    if not DATE_RE.match(read):
        msg = f"{ctx}: read is the date the words were read, YYYY-MM-DD"
        raise RegisterError(msg)
    words = raw.get("grants") or {}
    for test in GRANT_TESTS:
        if not str(words.get(test) or "").strip():
            msg = f"{ctx}: a grant must quote the publisher on '{test}'; one that cannot is not admitted"
            raise RegisterError(msg)
    letter = str(raw.get("letter", ""))
    if kind == "permission":
        if not PERMISSION_RE.match(gid):
            msg = f"{ctx}: a permission's id is <AGENCY>-PERMISSION-<year>"
            raise RegisterError(msg)
        if not letter or not (root / letter).is_file():
            msg = f"{ctx}: a permission names the stored reply in letter"
            raise RegisterError(msg)
    return Grant(
        id=gid,
        title=str(_req(raw, "title", ctx)),
        url=str(_req(raw, "url", ctx)),
        kind=kind,
        read=read,
        hub=str(raw.get("hub") or "other"),
        grants={t: " ".join(str(words[t]).split()) for t in GRANT_TESTS},
        condition=" ".join(str(raw.get("condition") or "").split()),
        letter=letter,
    )


def load_grants(root: Path = GRANTS_DIR) -> dict[str, Grant]:
    out = {}
    for p in sorted(root.glob("*.yaml")) if root.is_dir() else ():
        g = parse_grant(yaml.safe_load(p.read_text(encoding="utf-8")) or {}, p.name, root)
        if g.id != p.stem:
            msg = f"{p.name}: id '{g.id}' does not match the filename"
            raise RegisterError(msg)
        out[g.id] = g
    return out


def withholding(datasets: Iterable[Dataset]) -> Callable[[str, str], bool]:
    """Whether the register withholds the publisher's file of a dataset's version."""
    by_slug = {ds.slug: ds for ds in datasets}
    return lambda slug, version: slug in by_slug and bool(by_slug[slug].withholds(version))


def load(register_dir: Path) -> list[Dataset]:
    out = []
    slugs: dict[str, str] = {}
    # Entries may sit in folders, such as one per jurisdiction; publishers/ and licences/ are not
    # entries.
    paths = sorted(
        p
        for p in register_dir.rglob("*.yaml")
        if p.relative_to(register_dir).parts[0] not in ("publishers", "licences")
    )
    for p in paths:
        name = p.relative_to(register_dir).as_posix()
        raw: RawEntry = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        ds = parse(raw, name)
        if ds.slug != p.stem:
            msg = f"{name}: slug '{ds.slug}' does not match filename"
            raise RegisterError(msg)
        if ds.slug in slugs:
            msg = f"{name}: duplicate slug, also in {slugs[ds.slug]}"
            raise RegisterError(msg)
        slugs[ds.slug] = name
        out.append(replace(ds, path=str(p)))
    for coll in sorted({d.collection for d in out if d.collection and d.status == "live"}):
        if not any(d.collection_description for d in out if d.collection == coll):
            msg = f"collection '{coll}' needs collection_description on one of its entries"
            raise RegisterError(msg)
    # One search phrase, one page: a title tag shared by two pages splits the ranking.
    phrases: dict[str, str] = {}
    for d in out:
        for phrase in (d.search_title, d.collection_search_title):
            key = phrase.strip().lower()
            if not key:
                continue
            if key in phrases and phrases[key] != d.slug:
                msg = f"{slugs[d.slug]}: search title '{phrase}' is also used by {phrases[key]}"
                raise RegisterError(msg)
            phrases[key] = d.slug
    out.sort(key=lambda d: (d.order, d.collection or d.slug, d.slug))
    return out


CC_LICENCES = dict(OPEN_LICENCES)
# Read at import on purpose: every command that touches the register sees the same licences, and a
# grant that fails its tests stops them all rather than only `register validate`.
GRANTS = load_grants()
OPEN_LICENCES.update({g.id: (g.title, g.url) for g in GRANTS.values()})
LICENCE_CONDITIONS = {g.id: g.condition for g in GRANTS.values() if g.condition}
