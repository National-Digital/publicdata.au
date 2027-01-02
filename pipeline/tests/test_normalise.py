import datetime as dt
import io
import json
import sqlite3
import zipfile
from dataclasses import replace
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from publicdata import fetch
from publicdata.build import build_version
from publicdata.normalise import NormaliseError, normalise, read_csv, read_xlsx, xls_to_xlsx
from publicdata.provenance import changes
from publicdata.register import LAT_SOURCE, LON_SOURCE, Field, Source
from publicdata.serialise import profile, table_schema

from .conftest import make_dataset, make_manifest, present

CSV = b"\xef\xbb\xbfId,Name,Count,Flag,When,Extra\n1, Alpha ,5,Yes,03/02/2024,zzz\n2,,<5,No,,zzz\n3,Gamma,,Yes,31/12/2025,\n"
FIELDS = [
    Field("id", "Id", "integer"),
    Field("name", "Name"),
    Field("count", "Count", "integer"),
    Field("flag", "Flag", "boolean", true_values=("Yes",), false_values=("No",)),
    Field("when", "When", "date", date_format="%d/%m/%Y"),
]


def test_types_blanks_suppression_and_allow_list() -> None:
    ds = make_dataset(FIELDS, suppression=("<5",), key=("id",))
    t = normalise(ds, make_manifest(CSV, encoding="utf-8-sig"), CSV)
    rows = t.table.to_pylist()
    assert t.unknown_columns == ["Extra"]
    assert t.suppressed_cells == 1
    assert rows[0]["name"] == "Alpha"
    assert rows[1]["name"] is None
    assert rows[0]["count"] == 5
    assert rows[1]["count"] is None
    assert rows[2]["count"] is None
    assert rows[1]["suppressed"] == ["count"]
    assert rows[2]["suppressed"] == []
    assert rows[0]["flag"] is True
    assert rows[1]["flag"] is False
    assert str(rows[0]["when"]) == "2024-02-03"
    assert rows[1]["when"] is None
    assert "Extra" not in t.table.column_names


def test_missing_register_column_stops_the_build() -> None:
    ds = make_dataset([*FIELDS, Field("gone", "Gone")])
    with pytest.raises(NormaliseError, match="absent upstream"):
        normalise(ds, make_manifest(CSV, encoding="utf-8-sig"), CSV)


def test_untypable_value_stops_the_build() -> None:
    bad = b"Id,Name,Count,Flag,When,Extra\n1,A,many,Yes,01/01/2024,\n"
    ds = make_dataset(FIELDS)
    with pytest.raises(NormaliseError, match="count"):
        normalise(ds, make_manifest(bad), bad)
    bad2 = b"Id,Name,Count,Flag,When,Extra\n1,A,1,Maybe,01/01/2024,\n"
    with pytest.raises(NormaliseError, match="true/false"):
        normalise(ds, make_manifest(bad2), bad2)


def test_cp1252_source_becomes_utf8() -> None:
    data = "Id,Name,Count,Flag,When,Extra\n1,Caf\xe9,1,Yes,01/01/2024,\n".encode("cp1252")
    ds = make_dataset(FIELDS)
    t = normalise(ds, make_manifest(data, encoding="cp1252"), data)
    assert t.table.to_pylist()[0]["name"] == "Café"


def test_geojson_source_becomes_rows_with_the_point_as_two_fields() -> None:
    fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [147.33, -42.88]},
                "properties": {"ID": 1, "WHEN": 1364602560000, "SPEED": "060"},
            },
            {
                "type": "Feature",
                "geometry": None,
                "properties": {"ID": 2, "WHEN": None, "SPEED": "100", "LATE": "x"},
            },
        ],
    }
    data = json.dumps(fc).encode()
    ds = make_dataset(
        [
            Field("id", "ID", "integer"),
            Field("when", "WHEN", "datetime", date_format="epoch_ms"),
            Field("speed_zone", "SPEED"),
            Field("longitude", LON_SOURCE, "number"),
            Field("latitude", LAT_SOURCE, "number"),
        ],
        key=("id",),
    )
    t = normalise(ds, make_manifest(data, filename="t.geojson", encoding="utf-8"), data)
    rows = t.table.to_pylist()
    assert t.unknown_columns == ["LATE"]
    assert rows[0]["longitude"] == 147.33
    assert rows[0]["latitude"] == -42.88
    assert rows[1]["longitude"] is None
    assert rows[1]["latitude"] is None
    assert str(rows[0]["when"]) == "2013-03-30 00:16:00"
    assert rows[1]["when"] is None
    assert rows[0]["speed_zone"] == "060"


def test_geojson_multipoint_gives_coordinates_only_when_it_holds_one_point() -> None:
    def feature(i: int, geometry: dict[str, object] | None) -> dict[str, object]:
        return {"type": "Feature", "geometry": geometry, "properties": {"ID": i}}

    fc = {
        "type": "FeatureCollection",
        "features": [
            feature(1, {"type": "MultiPoint", "coordinates": [[144.73, -37.27]]}),
            feature(2, {"type": "MultiPoint", "coordinates": [[145.44, -37.92], [145.45, -37.93]]}),
            feature(3, {"type": "MultiPoint", "coordinates": []}),
            {"type": "Feature", "properties": {"ID": 4}},
        ],
    }
    data = json.dumps(fc).encode()
    ds = make_dataset(
        [
            Field("id", "ID", "integer"),
            Field("longitude", LON_SOURCE, "number"),
            Field("latitude", LAT_SOURCE, "number"),
        ],
        key=("id",),
    )
    t = normalise(ds, make_manifest(data, filename="t.geojson", encoding="utf-8"), data)
    got = [(r["id"], r["longitude"], r["latitude"]) for r in t.table.to_pylist()]
    assert got == [(1, 144.73, -37.27), (2, None, None), (3, None, None), (4, None, None)]


def test_a_version_from_an_earlier_source_reads_the_column_by_its_earlier_name() -> None:
    fields = [
        Field("id", "ID", "integer"),
        Field("x", LON_SOURCE, "number", was=("X",)),
        Field("y", LAT_SOURCE, "number", was=("Y",)),
    ]
    ds = make_dataset(fields, key=("id",))
    csv = b"X,Y,ID\n115.86,-31.95,1\n"
    old = normalise(ds, make_manifest(csv), csv)
    assert old.table.to_pylist() == [{"id": 1, "x": 115.86, "y": -31.95}]
    assert old.unknown_columns == []
    assert [f.source for f in old.dataset.fields] == ["ID", "X", "Y"]
    fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [115.86, -31.95]},
                "properties": {"ID": 1},
            }
        ],
    }
    data = json.dumps(fc).encode()
    new = normalise(ds, make_manifest(data, filename="t.geojson", encoding="utf-8"), data)
    assert new.table.to_pylist() == old.table.to_pylist()
    assert new.dataset == ds
    neither = b"ID\n1\n"
    with pytest.raises(NormaliseError, match=r"absent upstream: \['\(longitude\)'"):
        normalise(ds, make_manifest(neither), neither)


def test_a_column_first_published_later_is_null_before_its_since_version() -> None:
    fields = [Field("id", "ID", "integer"), Field("min_id", "MIN_ID", since="2026-10-24")]
    ds = make_dataset(fields, key=("id",))
    old = b"ID\n1\n2\n"
    got = normalise(ds, make_manifest(old, version="2026-10-22"), old)
    assert got.table.to_pylist() == [{"id": 1, "min_id": None}, {"id": 2, "min_id": None}]
    assert got.table.schema.field("min_id").type == pa.string()
    assert got.unknown_columns == []
    schema = table_schema(got)
    assert schema["fields"][1]["publicdata:since"]["version"] == "2026-10-24"  # type: ignore[index, call-overload]
    new = b"ID,MIN_ID\n1,13646688\n"
    got = normalise(ds, make_manifest(new, version="2026-10-24"), new)
    assert got.table.to_pylist() == [{"id": 1, "min_id": "13646688"}]
    with pytest.raises(NormaliseError, match=r"absent upstream: \['MIN_ID'\]"):
        normalise(ds, make_manifest(old, version="2026-10-24"), old)
    with pytest.raises(NormaliseError, match=r"absent upstream: \['MIN_ID'\]"):
        normalise(ds, make_manifest(old, version="2026-11-01"), old)


def test_a_column_the_publisher_dropped_is_null_from_its_until_version() -> None:
    fields = [Field("id", "ID", "integer"), Field("globalid", "GlobalID", until="2026-11-26")]
    ds = make_dataset(fields, key=("id",))
    old = b"ID,GlobalID\n1,{a1}\n"
    got = normalise(ds, make_manifest(old, version="2026-10-29"), old)
    assert got.table.to_pylist() == [{"id": 1, "globalid": "{a1}"}]
    assert "publicdata:until" not in table_schema(got)["fields"][1]  # type: ignore[index, operator]
    new = b"ID\n1\n2\n"
    got = normalise(ds, make_manifest(new, version="2026-11-26"), new)
    assert got.table.to_pylist() == [{"id": 1, "globalid": None}, {"id": 2, "globalid": None}]
    assert got.table.schema.field("globalid").type == pa.string()
    assert got.unknown_columns == []
    schema = table_schema(got)
    assert schema["fields"][1]["publicdata:until"]["version"] == "2026-11-26"  # type: ignore[index, call-overload]
    with pytest.raises(NormaliseError, match=r"absent upstream: \['GlobalID'\]"):
        normalise(ds, make_manifest(new, version="2026-11-25"), new)
    # A later version that carries the column again publishes it.
    got = normalise(ds, make_manifest(old, version="2026-12-24"), old)
    assert got.table.to_pylist() == [{"id": 1, "globalid": "{a1}"}]


def test_by_date_applies_since_and_until_where_the_source_has_the_column() -> None:
    fields = [
        Field("id", "ID", "integer"),
        Field("month", "Month", "integer", until="2026-12-04", by_date=True),
        Field("month_name", "Month", since="2026-12-04", by_date=True),
    ]
    ds = make_dataset(fields, key=("id",))
    old = b"ID,Month\n1,7\n"
    got = normalise(ds, make_manifest(old, version="2026-09-03"), old)
    assert got.table.to_pylist() == [{"id": 1, "month": 7, "month_name": None}]
    assert got.unknown_columns == []
    schema = table_schema(got)
    assert "publicdata:until" not in schema["fields"][1]  # type: ignore[index, operator]
    assert "source" not in schema["fields"][2]["publicdata:since"]["note"]  # type: ignore[index, call-overload, operator]
    new = b"ID,Month\n1,July\n"
    got = normalise(ds, make_manifest(new, version="2026-12-04"), new)
    assert got.table.to_pylist() == [{"id": 1, "month": None, "month_name": "July"}]
    assert got.unknown_columns == []
    note = table_schema(got)["fields"][1]["publicdata:until"]["note"]  # type: ignore[index, call-overload]
    assert "source" not in note  # type: ignore[operator]


def test_a_moved_header_row_is_read_from_each_versions_own_row() -> None:
    src = Source(
        adapter="ckan-resource", url="u", header_row=1, header_row_before=(("2026-10-30", 2),)
    )
    ds = make_dataset([Field("id", "ID", "integer")], key=("id",), source=src)
    old = b"Licences as at 1 April\nID\n1\n"
    new = b"ID,Validation\n2,2\n"
    assert normalise(ds, make_manifest(old, version="2026-05-07"), old).table.to_pylist() == [
        {"id": 1}
    ]
    got = normalise(ds, make_manifest(new, version="2026-10-30"), new)
    assert got.table.to_pylist() == [{"id": 2}]
    assert got.unknown_columns == ["Validation"]


API = {
    "result": [
        {
            "code": "H1",
            "type": {"code": "H"},
            "names": ["Old name", "Older name"],
            "closed": False,
            "maps": [
                {"to": {"code": "LHN1"}, "kind": "H_LHN"},
                {"to": {"code": "NSW"}, "kind": "STATE"},
            ],
        },
        {"code": "NSW", "type": {"code": "S"}, "names": [], "closed": None, "maps": []},
    ],
    "version_information": {"requested_time_stamp": "2026-10-23T08:15:19"},
}


def test_json_records_are_read_by_dotted_path_and_a_list_explodes_into_rows() -> None:
    data = json.dumps(API).encode()
    m = make_manifest(data, filename="t.json", encoding="utf-8")
    units = [
        Field("code", "code"),
        Field("type_code", "type.code"),
        Field("alternative_names", "names"),
        Field("closed", "closed", "boolean", true_values=("true",), false_values=("false",)),
    ]
    src = Source(adapter="file", url="https://example.gov.au/api", record="result")
    t = normalise(make_dataset(units, source=src), m, data)
    assert t.table.to_pylist() == [
        {
            "code": "H1",
            "type_code": "H",
            "alternative_names": "Old name | Older name",
            "closed": False,
        },
        {"code": "NSW", "type_code": "S", "alternative_names": None, "closed": None},
    ]
    assert t.unknown_columns == ["maps.to.code", "maps.kind"]

    maps = [Field("code", "code"), Field("kind", "maps.kind"), Field("to", "maps.to.code")]
    src = Source(adapter="file", url="https://example.gov.au/api", record="result", explode="maps")
    t = normalise(make_dataset(maps, source=src), m, data)
    assert t.table.to_pylist() == [
        {"code": "H1", "kind": "H_LHN", "to": "LHN1"},
        {"code": "H1", "kind": "STATE", "to": "NSW"},
    ]

    src = Source(adapter="file", url="https://example.gov.au/api", record="results")
    with pytest.raises(NormaliseError, match="no list at 'results'"):
        normalise(make_dataset(maps, source=src), m, data)


def test_zip_source_reads_the_named_member() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("License.txt", "CC BY")
        z.writestr("a.csv", "Id,Name\n1,A\n")
        z.writestr("b.csv", "Id,Name\n2,B\n")
    data = buf.getvalue()
    fields = [Field("id", "Id", "integer"), Field("name", "Name")]
    src = Source(adapter="ckan-resource", url="https://example.gov.au/data", member="b.csv")
    t = normalise(
        make_dataset(fields, source=src),
        make_manifest(data, filename="x.zip", encoding="zip"),
        data,
    )
    assert t.table.to_pylist() == [{"id": 2, "name": "B"}]
    with pytest.raises(NormaliseError, match="holds 2 data files"):
        normalise(make_dataset(fields), make_manifest(data, filename="x.zip", encoding="zip"), data)


def test_tab_delimited_source_reads_by_the_declared_delimiter() -> None:
    data = b"\xef\xbb\xbfId\tName, Ltd\tWhen\r\n1\t  Alpha, Beta Ltd\t03/02/2024\r\n"
    fields = [
        Field("id", "Id", "integer"),
        Field("name", "Name, Ltd"),
        Field("when", "When", "date", date_format="%d/%m/%Y"),
    ]
    src = Source(adapter="ckan-resource", url="https://example.gov.au/data", delimiter="tab")
    t = normalise(make_dataset(fields, source=src), make_manifest(data, encoding="utf-8-sig"), data)
    assert t.table.to_pylist() == [
        {"id": 1, "name": "Alpha, Beta Ltd", "when": t.table[2][0].as_py()}
    ]
    assert str(t.table[2][0].as_py()) == "2024-02-03"
    # Without the declaration the commas in the header split it and the register's columns are absent.
    with pytest.raises(NormaliseError, match="absent upstream"):
        normalise(make_dataset(fields), make_manifest(data, encoding="utf-8-sig"), data)


def test_a_csv_with_a_preamble_starts_at_the_header_row_and_drops_separator_only_rows() -> None:
    data = (
        b"\xef\xbb\xbfTABLE A2\nTitle,Rate,Other\n\n\nSeries ID,ARBAX,ARBAY\n23-Jan-1990,17.00 to 17.50\n"
        b"15-Feb-1990,16.50,1\n,,\n,,\n"
    )
    fields = [
        Field("date", "Series ID", "date", date_format="%d-%b-%Y"),
        Field("rate", "ARBAX", "number", null_values=("17.00 to 17.50",)),
        Field("other", "ARBAY", "integer"),
    ]
    src = Source(adapter="file", url="https://example.gov.au/a2.csv", header_row=5)
    t = normalise(make_dataset(fields, source=src), make_manifest(data, encoding="utf-8-sig"), data)
    rows = t.table.to_pylist()
    assert [str(r["date"]) for r in rows] == ["1990-01-23", "1990-02-15"]
    assert [r["rate"] for r in rows] == [None, 16.5]
    # The first row is short of a cell, as a spreadsheet export leaves it; the cell is null and
    # the padding is counted so a truncated download shows up.
    assert [r["other"] for r in rows] == [None, 1]
    assert t.short_rows == 1


def test_thousands_separators_are_read_as_the_figure_they_write() -> None:
    data = b'Id,Count,Amount,Code\n1,"19,918","1,234.5","1,2"\n2,7,8.5,x\n'
    fields = [
        Field("id", "Id", "integer"),
        Field("count", "Count", "integer"),
        Field("amount", "Amount", "number"),
        Field("code", "Code"),
    ]
    t = normalise(make_dataset(fields), make_manifest(data), data)
    rows = t.table.to_pylist()
    assert [r["count"] for r in rows] == [19918, 7]
    assert [r["amount"] for r in rows] == [1234.5, 8.5]
    # A string keeps its commas, and "1,2" is not a grouped figure.
    assert [r["code"] for r in rows] == ["1,2", "x"]


def test_a_figure_written_with_a_dollar_sign_is_read_as_the_number() -> None:
    data = b'Id,Cost,Code\n1,43698.28,$5\n2,"$1,210",a\n3,$55,b\n4,"$2,679,161.50",c\n5,-$7,d\n'
    fields = [Field("id", "Id", "integer"), Field("cost", "Cost", "number"), Field("code", "Code")]
    t = normalise(make_dataset(fields), make_manifest(data), data)
    rows = t.table.to_pylist()
    assert [r["cost"] for r in rows] == [43698.28, 1210.0, 55.0, 2679161.5, -7.0]
    # A string keeps its dollar sign.
    assert rows[0]["code"] == "$5"
    for bad in (b"Id,Cost\n1,$ 5\n", b"Id,Cost\n1,US$5\n", b'Id,Cost\n1,"$1,21"\n'):
        with pytest.raises(NormaliseError, match="cannot type as number"):
            normalise(make_dataset(fields[:2]), make_manifest(bad), bad)


def test_a_date_may_come_in_any_of_several_declared_formats() -> None:
    data = b"Id,When\n1,2023-07-01\n2,1/07/2023 12:00:00 AM\n3,\n"
    fields = [
        Field("id", "Id", "integer"),
        Field("when", "When", "date", date_format="%Y-%m-%d|%d/%m/%Y %I:%M:%S %p"),
    ]
    t = normalise(make_dataset(fields), make_manifest(data), data)
    assert [str(r["when"]) for r in t.table.to_pylist()] == ["2023-07-01", "2023-07-01", "None"]
    bad = b"Id,When\n1,July 2023\n"
    with pytest.raises(NormaliseError, match="none of the formats"):
        normalise(make_dataset(fields), make_manifest(bad), bad)


def test_a_column_the_register_omits_on_purpose_is_recorded_and_not_held() -> None:
    ds = make_dataset(
        FIELDS, suppression=("<5",), omit={"Extra": "A vendor's series, not the publisher's."}
    )
    t = normalise(ds, make_manifest(CSV, encoding="utf-8-sig"), CSV)
    assert t.unknown_columns == []
    assert t.omitted_columns == ["Extra"]


def test_a_header_with_trailing_or_non_breaking_spaces_is_still_read_as_text() -> None:
    t = read_csv("Supplier \u00a0,Value \n001,2\n,\n".encode(), "utf-8")
    assert [c.type for c in t.columns] == [pa.string(), pa.string()]
    assert t.column(0).to_pylist() == ["001"]


def test_a_legacy_xls_workbook_reads_like_an_xlsx_one() -> None:
    data = (Path(__file__).parent / "fixtures" / "legacy.xls").read_bytes()
    t = read_xlsx(xls_to_xlsx(data), "", 1)
    assert t.column_names == ["Name", "Count", "When"]
    assert t.column("Count").to_pylist() == ["3", "4"]
    assert present(t.column("When").to_pylist()[0]).startswith(dt.date(2024, 7, 1).isoformat())


MARKED = b"Id,Count,Median,Peer\n1,<5,NP,Not peered\n2,-,-,\n3,7,12,30\n4,NP,9,\n"
MARKED_FIELDS = [
    Field("id", "Id", "integer"),
    Field("count", "Count", "integer", null_values=("-",)),
    Field("median", "Median", "integer", null_values=("-",)),
    Field("peer", "Peer", "integer", null_values=("Not peered",)),
]
MEANINGS = {
    "<5": "Fewer than five.",
    "NP": "Not published.",
    "-": "No patients.",
    "Not peered": "No peer group.",
}


def test_markers_keep_the_token_of_every_cell_a_marker_emptied() -> None:
    ds = make_dataset(MARKED_FIELDS, suppression=("<5", "NP"), markers=MEANINGS, key=("id",))
    t = normalise(ds, make_manifest(MARKED), MARKED)
    rows = t.table.to_pylist()
    assert t.table.column_names[-2:] == ["suppressed", "markers"]
    assert [json.loads(r["markers"]) if r["markers"] else None for r in rows] == [
        {"count": "<5", "median": "NP", "peer": "Not peered"},
        {"count": "-", "median": "-"},
        None,
        {"count": "NP"},
    ]
    # The flag still names only the suppressed cells; a dash and a blank are no suppression.
    assert [r["suppressed"] for r in rows] == [["count", "median"], [], [], ["count"]]
    assert rows[1]["peer"] is None
    assert rows[3]["peer"] is None


def test_without_markers_the_table_keeps_its_shape() -> None:
    ds = make_dataset(MARKED_FIELDS, suppression=("<5", "NP"), key=("id",))
    t = normalise(ds, make_manifest(MARKED), MARKED)
    assert "markers" not in t.table.column_names
    marked = replace(ds, markers=MEANINGS)
    plain = normalise(marked, make_manifest(MARKED), MARKED).table.drop_columns(["markers"])
    assert plain.equals(t.table)


def test_markers_reach_every_format_and_the_schema(tmp_path: Path) -> None:
    ds = make_dataset(MARKED_FIELDS, suppression=("<5", "NP"), markers=MEANINGS, key=("id",))
    m = make_manifest(MARKED, parquet=profile.layout(ds))
    build_version(ds, m, MARKED, tmp_path)
    vdir = tmp_path / "d" / "t" / "v" / m.version
    want = ['{"count":"-","median":"-"}', None]
    assert pq.read_table(vdir / "data.parquet").column("markers").to_pylist()[1:3] == want
    with sqlite3.connect(vdir / "data.sqlite") as con:
        got = [r[0] for r in con.execute("SELECT markers FROM records ORDER BY id")]
    assert got[1:3] == want
    with duckdb.connect(str(vdir / "data.duckdb"), read_only=True) as con:
        row = con.execute("SELECT markers->>'count' FROM records WHERE id = 2").fetchone()
    assert row == ("-",)
    assert '"{""count"":""-"",""median"":""-""}"' in (vdir / "data.csv").read_text()
    schema = json.loads((vdir / "schema.json").read_text())
    assert schema["publicdata:markers"] == MEANINGS
    field = schema["fields"][-1]
    assert (field["name"], field["type"]) == ("markers", "object")
    assert '"-" means: No patients.' in field["description"]
    assert "markers column" in changes(ds, "2026-09-03")


def test_the_rows_digest_leaves_the_markers_out() -> None:
    ds = make_dataset(MARKED_FIELDS, suppression=("<5", "NP"), key=("id",))
    m = make_manifest(MARKED)
    assert fetch._rows(ds, m, MARKED)[0] == fetch._rows(replace(ds, markers=MEANINGS), m, MARKED)[0]
