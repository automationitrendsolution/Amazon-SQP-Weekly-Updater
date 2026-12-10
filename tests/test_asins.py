"""config/asins.txt: the explicit ASIN set, deduplicated, names kept for reference."""
from __future__ import annotations

import pytest

from app.asins import load_asin_list
from app.config import PROJECT_ROOT
from app.exceptions import ConfigurationError
from app.spapi import ASIN_OPTION_MAX_CHARS, batch_asins


def test_the_project_list_has_60_unique_asins():
    asin_list = load_asin_list(PROJECT_ROOT / "config" / "asins.txt")
    assert asin_list.lines == 65 and len(asin_list.asins) == 60 and not asin_list.invalid
    assert asin_list.repeated() == {
        "B095WNGQ35": ["RV", "Moss Pole"],
        "B01I90VP0G": ["Classic", "Small"],
        "B08T75LT1Z": ["steeringdesk", "Steering Desk"],
        "B086RL1HPM": ["windowshade XL 2 Semi + 2 Trans", "windowshade XL 2 Semi 2 Trans"],
        "B0CR6LVYJL": ["Blindspot Mirror & Rain Visor 2pack", "Name Not Found"],
    }


def test_the_project_list_fits_in_four_reports():
    batches = batch_asins(load_asin_list(PROJECT_ROOT / "config" / "asins.txt").asins)
    assert len(batches) == 4 and all(len(" ".join(b)) <= ASIN_OPTION_MAX_CHARS for b in batches)


def test_case_and_comments_are_normalised(tmp_path):
    path = tmp_path / "asins.txt"
    path.write_text("# header\n\nb0testaaaa  One\nB0TESTAAAA  one again\nnot-an-asin  Bad\n", encoding="utf-8")
    asin_list = load_asin_list(path)
    assert asin_list.asins == ["B0TESTAAAA"] and asin_list.lines == 3
    assert asin_list.invalid == [(5, "not-an-asin  Bad")]
    assert "1 unique ASINs (expected 62)" in asin_list.summary(62)[0]


def test_missing_or_empty_list_is_a_configuration_error(tmp_path):
    with pytest.raises(ConfigurationError):
        load_asin_list(tmp_path / "nope.txt")
    (tmp_path / "empty.txt").write_text("# nothing\n", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        load_asin_list(tmp_path / "empty.txt")


# --------------------------------------------------------------------------- the product table (SQP_ASIN_TABLE)


class _ProductTable:
    """A connection whose one query returns ``rows`` filtered by the marketplace parameter."""

    def __init__(self, rows):
        self.rows, self.sql = rows, []

    def cursor(self):
        table = self

        class Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def execute(self, sql, params=()):
                table.sql.append(sql)
                self.result = [r for r in table.rows if r["market"] == params[0]]

            def fetchall(self):
                return self.result

        return Cursor()


def _row(child, parent, child_name="", parent_name="", market="US"):
    return {"child": child, "parent": parent, "child_name": child_name, "parent_name": parent_name, "market": market}


def test_the_product_table_gives_every_child_and_parent_asin_of_the_marketplace(monkeypatch, tmp_path):
    import dataclasses

    from app import config
    from app.asins import load_asin_table

    monkeypatch.setenv("SPAPI_MARKETPLACE_ID", "ATVPDKIKX0DER")
    asin_file = tmp_path / "asins.txt"
    asin_file.write_text("B0FILEONLY  Snow Cover\nB0CHILD001  Old name\n", encoding="utf-8")
    settings = config.load_settings()
    monkeypatch.setattr(type(settings), "asin_file", property(lambda self: asin_file))
    conn = _ProductTable([
        _row("B0CHILD001", "B0PARENT01", "Circle Large", "Circle Sunshade"),
        _row("b0child002 ", "B0PARENT01", "Circle Small", "Circle Sunshade"),
        _row("B0SAMEASIN", "B0SAMEASIN", "Snow Brush", "Snow Brush"),
        _row("B0H4H8G44", "B0PARENT02", "broken", "Parent Two"),  # 9 characters: not an ASIN
        _row("B0CANADA01", "B0CANADA02", market="CA"),
    ])
    result = load_asin_table(settings, conn)
    assert result.asins == ["B0CHILD001", "B0CHILD002", "B0FILEONLY", "B0PARENT01", "B0PARENT02", "B0SAMEASIN"]
    assert result.names["B0CHILD001"] == ["Circle Large", "Old name"]
    assert result.names["B0PARENT01"] == ["Circle Sunshade"]
    assert result.names["B0FILEONLY"] == ["Snow Cover"]
    assert [text for _, text in result.invalid] == ["child ASIN 'B0H4H8G44'"]
    assert "`Child ASIN`" in conn.sql[0] and "`Parent ASIN`" in conn.sql[0]


def test_a_new_asin_is_named_from_the_product_table_and_a_known_one_keeps_its_name(fake_table):
    from datetime import date

    from app import config, powerbi
    from app.report import combine
    from app.spapi import ReportResult
    from tests.conftest import make_item, make_report

    settings = config.load_settings()
    fake_table.add(asin="B0KNOWN001", search_query="old query", name="Name in 2024BrandAnalytics",
                   reporting_date=__import__("datetime").datetime(2026, 10, 10))
    payload = make_report([make_item(asin="B0KNOWN001"), make_item(asin="B0NEWASIN1")])
    week = combine([ReportResult("R1", "D1", ["B0KNOWN001", "B0NEWASIN1"], payload, None)],
                   date(2026, 10, 11), date(2026, 10, 17), "ATVPDKIKX0DER")
    plan = powerbi.plan_week(settings, week, {"B0KNOWN001": "Short name", "B0NEWASIN1": "Snow Brush"})
    assert {row["asin"]: row["name"] for row in plan.inserts} == {"B0KNOWN001": "Name in 2024BrandAnalytics",
                                                                  "B0NEWASIN1": "Snow Brush"}
    assert plan.unnamed == []
