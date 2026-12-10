"""The ASIN set every report is requested for, deduplicated.

config/asins.txt lists ASIN/product-name pairs as they appear in the table. An ASIN may be listed
under several names; it is requested once and every name is kept for the log.

With SQP_ASIN_SOURCE=table (the default) the set is every child and every parent ASIN of the
marketplace in the product table (powerbidb.product_categorisation_us_ca_uk_it), together with
config/asins.txt. The short names there name ASINs that 2024BrandAnalytics has no name for yet.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .config import Settings
from .exceptions import ConfigurationError
from .report import validate_asins


@dataclass
class AsinList:
    path: Path
    lines: int
    asins: list[str]  # sorted, unique
    names: dict[str, list[str]] = field(default_factory=dict)  # ASIN -> names in file order
    invalid: list[tuple[int, str]] = field(default_factory=list)  # (line number, text)

    def repeated(self) -> dict[str, list[str]]:
        """ASINs listed more than once, with every name they were listed under."""
        return {asin: names for asin, names in self.names.items() if len(names) > 1}

    def summary(self, expected: int) -> list[str]:
        lines = [f"{self.path.name}: {self.lines} lines, {len(self.asins)} unique ASINs (expected {expected})"]
        for asin, names in self.repeated().items():
            lines.append(f"  {asin} listed {len(names)} times: {' | '.join(names)}")
        for number, text in self.invalid:
            lines.append(f"  line {number} is not 'ASIN  name': {text!r}")
        return lines


def load_asin_list(path: Path) -> AsinList:
    if not path.is_file():
        raise ConfigurationError(f"ASIN list {path} does not exist")
    count, names, invalid = 0, {}, []
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        text = raw.strip()
        if not text or text.startswith("#"):
            continue
        count += 1
        token, _, name = text.partition(" ")
        valid, _ = validate_asins([token])
        if not valid:
            invalid.append((number, text))
            continue
        names.setdefault(valid[0], []).append(name.strip())
    if not names:
        raise ConfigurationError(f"ASIN list {path} has no ASINs")
    return AsinList(path, count, sorted(names), names, invalid)


def load_asin_table(settings: Settings, conn=None) -> AsinList:
    """Every child and parent ASIN of the configured marketplace in ``settings.asin_table``, plus the
    ASINs of config/asins.txt. Values that are not ASINs are listed in ``invalid`` and left out."""
    from . import powerbi

    code = settings.marketplace_code
    if not code:
        raise ConfigurationError(f"No marketplace code for SPAPI_MARKETPLACE_ID {settings.marketplace_id!r}; "
                                 "set SQP_ASIN_SOURCE=file")
    table = f"`{settings.asin_table.replace('`', '``')}`"
    sql = (f"SELECT `Child ASIN` AS child, `Parent ASIN` AS parent, `Child Short Name` AS child_name, "
           f"`Parent Short name` AS parent_name FROM {table} WHERE UPPER(TRIM(MarketPlace)) = %s")
    if conn is None:
        with powerbi.connect(settings, read_only=True) as own, own.cursor() as cur:
            cur.execute(sql, (code,))
            rows = cur.fetchall()
    else:
        with conn.cursor() as cur:
            cur.execute(sql, (code,))
            rows = cur.fetchall()
    names: dict[str, list[str]] = {}
    invalid: list[tuple[int, str]] = []
    for number, row in enumerate(rows, start=1):
        for column, name_column in (("child", "child_name"), ("parent", "parent_name")):
            raw = row[column]
            if raw is None or not str(raw).strip():
                continue
            valid, _ = validate_asins([raw])
            if not valid:
                invalid.append((number, f"{column} ASIN {raw!r}"))
                continue
            name = str(row[name_column] or "").strip()
            known = names.setdefault(valid[0], [])
            if name and name not in known:
                known.append(name)
    if not names:
        raise ConfigurationError(f"{settings.db_name}.{settings.asin_table} has no ASINs for marketplace {code}")
    lines = len(rows)
    if settings.asin_file.is_file():  # the ASINs always requested until now stay in, whatever the table says
        for asin, file_names in load_asin_list(settings.asin_file).names.items():
            names.setdefault(asin, []).extend(n for n in file_names if n and n not in names[asin])
    path = Path(f"{settings.db_name}.{settings.asin_table} ({code}) + {settings.asin_file.name}")
    return AsinList(path, lines, sorted(names), names, invalid)
