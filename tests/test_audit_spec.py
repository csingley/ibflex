""" Unit tests for scripts/audit_spec.py, against synthetic spec pages """

from __future__ import annotations

import dataclasses
import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch

from ibflex import Types

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "audit_spec.py"
_spec = importlib.util.spec_from_file_location("audit_spec", _PATH)
assert _spec is not None and _spec.loader is not None
audit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(audit)


def fields_page(*labels: str, header: str = "Field") -> str:
    rows = "".join(f"<tr><td>{lb}</td><td>About {lb}.</td></tr>" for lb in labels)
    return f"<table><tr><th>{header}</th><th>Description</th></tr>{rows}</table>"


def index_page(**links: str) -> str:
    return "".join(f'<a href="{href}">{title}</a>' for title, href in links.items())


SPEC = {
    "index.htm": index_page(**{
        "Cash Transactions": "cash%20transactions.htm",
        "Soft Dollar Activity": "soft.htm",
        "Codes": "codes.htm",
        "Corporate Actions": "corp.htm",
    }),
    "tc index.htm": index_page(**{"Trade Confirmations Configuration": "tc.htm"}),
    "cash transactions.htm": fields_page("Account ID", "Asset Class", "Frobnication"),
    "soft.htm": fields_page("Account ID", header="Column"),
    #  Codes ibflex has (A, TC, LMT) mixed with made-up ones it never will
    #  (Zz, ZQ, ZZLMT, ZZPSV), so adding real codes doesn't break these tests.
    "codes.htm": (
        "<table><tr><th>Code</th><th>Description</th></tr>"
        "<tr><td>A</td><td>Assignment</td></tr>"
        "<tr><td>Zz</td><td>Pretend Code</td></tr></table>"
    ),
    #  Reorg codes are in a table nested inside the field table.
    "corp.htm": (
        "<table><tr><th>Field</th><th>Description</th></tr>"
        "<tr><td>Type</td><td>One of:<table><tr><th>ID</th><th>Type</th></tr>"
        "<tr><td>TC</td><td>Merger</td></tr>"
        "<tr><td>ZQ</td><td>Pretend Event</td></tr></table></td></tr></table>"
    ),
    "tc.htm": (
        "<table><tr><th>Field</th><th>Description</th></tr>"
        "<tr><td>ClientAccountID</td><td>The account.</td></tr>"
        "<tr><td>OrderType</td><td>One of:<br>LMT - Limit<br>"
        "ZZLMT, ZZPSV - Pretend Order<p>Some prose - not a code.</p></td></tr></table>"
    ),
}

EXPECTED = [
    "enum Code: missing 'Zz' (Pretend Code)",
    "enum OrderType: missing 'ZZLMT' (Pretend Order)",
    "enum OrderType: missing 'ZZPSV' (Pretend Order)",
    "enum Reorg: missing 'ZQ' (Pretend Event)",
    "field CashTransaction: Frobnication",
    "section unmodelled: SoftDollars (Soft Dollar Activity)",
]


class AuditTestCase(unittest.TestCase):
    def setUp(self):
        sections = {t: audit.SECTIONS[t] for t in (
            "Cash Transactions", "Soft Dollar Activity", "Corporate Actions",
            "Trade Confirmations Configuration")}
        for name, value in [
            ("INDEX_PAGES", ("index.htm", "tc index.htm")),
            ("SECTIONS", sections),
            ("ALIASES", {"assetclass": "assetCategory", "clientaccountid": "accountId"}),
            ("CLASS_ALIASES", {}),
        ]:
            p = patch.object(audit, name, value)
            p.start()
            self.addCleanup(p.stop)

    def run_audit(self, **changes: str | None):
        spec = {**SPEC, **changes}

        def fetch(page):
            if spec.get(page) is None:
                raise audit.SpecError(f"{page}: HTTP 404")
            return spec[page]

        return audit.audit(fetch)

    def test_gaps(self):
        self.assertEqual(self.run_audit(), (EXPECTED, []))

    def test_field_header_variant(self):
        gaps, errors = self.run_audit(**{"soft.htm": fields_page("Amount", header="Field Name")})
        self.assertEqual((gaps, errors), (EXPECTED, []))

    def test_layout_changes_are_errors_not_passes(self):
        for page, text in [
            ("cash transactions.htm", fields_page("Amount", header="Attribute")),
            ("codes.htm", "<p>Codes moved</p>"),
            ("index.htm", "<p>No links</p>"),
            ("soft.htm", None),  # fetch fails
        ]:
            with self.subTest(page=page):
                _, errors = self.run_audit(**{page: text})
                self.assertTrue(errors)

    def test_new_and_missing_pages(self):
        index = index_page(**{
            "Cash Transaction Details": "cash%20transactions.htm",  # renamed
            "Soft Dollar Activity": "soft.htm",
            "Codes": "codes.htm",
            "Corporate Actions": "corp.htm",
        })
        gaps, _ = self.run_audit(**{"index.htm": index})
        self.assertIn("page new: Cash Transaction Details", gaps)
        self.assertIn("page missing: Cash Transactions", gaps)

    def test_unused_alias(self):
        with patch.object(audit, "ALIASES", {**audit.ALIASES, "gone": "amount"}), \
                patch.object(audit, "CLASS_ALIASES", {"CashTransaction": {"frobnication": "amount"}}):
            gaps, _ = self.run_audit()
        self.assertIn("alias unused: ALIASES['gone']", gaps)
        self.assertNotIn("field CashTransaction: Frobnication", gaps)


class ConfigTestCase(unittest.TestCase):
    """audit_spec.py's tables must agree with ibflex, so renaming something in
    ibflex.Types fails here rather than in the audit."""

    def test_sections(self):
        statement = {f.name for f in dataclasses.fields(Types.FlexStatement)}
        for title, (container, *classes) in audit.SECTIONS.items():
            self.assertIn(container, statement, title)
            for cls in classes:
                self.assertTrue(dataclasses.is_dataclass(getattr(Types, cls, None)), cls)

    def test_aliases(self):
        all_fields = set().union(*(
            {f.name for f in dataclasses.fields(c)} for c in vars(Types).values()
            if isinstance(c, type) and dataclasses.is_dataclass(c)))
        tables = [(None, audit.ALIASES), *audit.CLASS_ALIASES.items()]
        for cls, aliases in tables:
            fields = audit.class_fields(cls) if cls else all_fields
            for key, attr in aliases.items():
                self.assertEqual(key, audit.norm(key))
                self.assertIn(attr, fields, f"{cls}: {key}")


if __name__ == "__main__":
    unittest.main()
