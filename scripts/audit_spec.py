#!/usr/bin/env python
"""Audit ibflex against the Flex Query reference published by Interactive Brokers.

Fetches IB's Activity and Trade Confirmation Flex Query reference pages and
prints one line per gap, sorted:

- ``field``: a column IB documents that the section's ibflex.Types class lacks
- ``enum``: a code IB documents that is missing from ibflex.enums
- ``section``: a section IB documents that ibflex doesn't model
- ``page``: a page IB added (``new``) or stopped linking (``missing``);
  update SECTIONS or NON_SECTION_PAGES below
- ``alias``: an alias no spec label uses any more; remove it

scripts/audit_baseline.txt holds the known gaps; ``make audit`` diffs against
it, and ``make audit-baseline`` re-records it.

If the spec can't be fetched, or a page no longer has the layout this script
expects, the problems go to stderr and the exit status is 2: such a run would
otherwise read as "no gaps".

``--cache DIR`` saves the fetched pages; add ``--offline`` to re-run on them.

IB documents display labels ("Unrealized P/L"), not XML attribute names.
Labels match attributes by normalized name, or through ALIASES (CLASS_ALIASES
when a mapping only holds for one class).  When a ``field`` gap is really an
existing attribute under another name, add an alias.
"""

from __future__ import annotations

import argparse
import dataclasses
import html.parser
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ibflex import Types, enums  # noqa: E402

BASE_URL = "https://www.ibkrguides.com/reportingreference/reportguide/"
INDEX_PAGES = (
    "activity flex query reference.htm",
    "trade confirmation flex query reference.htm",
)

#  Spec page title, as linked from IB's index ->
#  (FlexStatement field, ibflex.Types classes for its rows; none if unmodelled)
SECTIONS: dict[str, tuple[str, ...]] = {
    "Account Information": ("AccountInformation", "AccountInformation"),
    "Borrow Fee Details": ("HardToBorrowDetails", "HardToBorrowDetail"),
    "Borrow Fee Markup Details": ("HardToBorrowMarkupDetails",),
    "Cash Report": ("CashReport", "CashReportCurrency"),
    "Cash Transactions": ("CashTransactions", "CashTransaction"),
    "Change in Dividend Accruals": ("ChangeInDividendAccruals", "ChangeInDividendAccrual"),
    "Change in NAV": ("ChangeInNAV", "ChangeInNAV"),
    "Change in Position Value Summary": ("ChangeInPositionValues", "ChangeInPositionValue"),
    "Client Fee Expense Details": ("ClientFeesDetail", "ClientFeesDetail"),
    "Client Fees": ("ClientFees", "ClientFee"),
    "Commission Details": ("UnbundledCommissionDetails", "UnbundledCommissionDetail"),
    "Complex Position Summary": ("ComplexPositions",),
    "Corporate Actions": ("CorporateActions", "CorporateAction"),
    "Currency Conversion Rate": ("ConversionRates", "ConversionRate"),
    "Debit Card Activity": ("DebitCardActivities", "DebitCardActivity"),
    "Financial Instrument Information": ("SecuritiesInfo", "SecurityInfo"),
    "Forex Balances": ("FxPositions", "FxLot"),
    "Forex P/L Details": ("FxTransactions", "FxTransaction", "FxClosedLot"),
    "Incoming/Outgoing Trade Transfers": ("TradeTransfers", "TradeTransfer"),
    "Interest Accruals": ("InterestAccruals", "InterestAccrualsCurrency"),
    "Interest Details (Tiers)": ("TierInterestDetails", "TierInterestDetail"),
    "Mark-to-Market Performance Summary in Base": ("MTMPerformanceSummaryInBase", "MTMPerformanceSummaryUnderlying"),
    "Month and Year to Date Performance Summary in Base": ("MTDYTDPerformanceSummary", "MTDYTDPerformanceSummaryUnderlying"),
    "Net Asset Value (NAV) Summary in Base": ("EquitySummaryInBase", "EquitySummaryByReportDateInBase"),
    "Net Stock Position Summary": ("NetStockPositionSummary", "NetStockPosition"),
    "Open Dividend Accruals": ("OpenDividendAccruals", "OpenDividendAccrual"),
    "Open Positions": ("OpenPositions", "OpenPosition"),
    "Options, Exercises, Assignments and Expirations": ("OptionEAE", "OptionEAE"),
    "Pending Exercises": ("PendingExcercises",),
    "Prior Period Positions": ("PriorPeriodPositions", "PriorPeriodPosition"),
    "Realized and Unrealized Performance Summary in Base": ("FIFOPerformanceSummaryInBase", "FIFOPerformanceSummaryUnderlying"),
    "Routing Commissions": ("RoutingCommissions",),
    "Securities Borrowed/Lent": ("SLBOpenContracts", "SLBOpenContract"),
    "Securities Borrowed/Lent Activity": ("SLBActivities", "SLBActivity"),
    "Securities Borrowed/Lent Fee Details": ("SLBFees", "SLBFee"),
    "Soft Dollar Activity": ("SoftDollars",),
    "Statement of Funds": ("StmtFunds", "StatementOfFundsLine"),
    "Trades": ("Trades", "Trade", "Lot", "Order"),
    "Transaction Fees": ("TransactionTaxes", "TransactionTax"),
    "Transfers (ACATS, Internal)": ("Transfers", "Transfer"),
    "Unbooked Trades": ("UnbookedTrades",),
    "Unsettled Transfers": ("UnsettledTransfers", "UnsettledTransfer"),
    "Trade Confirmations Configuration": ("TradeConfirms", "TradeConfirm"),
}

#  Linked pages that don't describe a statement section.
NON_SECTION_PAGES = {
    "Codes",
    "Delivery Configuration and General Configuration",
    "Models",
    "Trade Allocations Configuration",
}

#  (enum, spec page title, key): the values are in the page's code table whose
#  first header cell is `key`, or else in the "ABBR - Description" lines of the
#  field table's `key` row.
ENUM_SOURCES = (
    (enums.Code, "Codes", "Code"),
    (enums.Reorg, "Corporate Actions", "ID"),
    (enums.OrderType, "Trade Confirmations Configuration", "OrderType"),
)

#  Normalized spec label -> attribute, where wording differs.
ALIASES: dict[str, str] = {
    "accountalias": "acctAlias",
    "assetclass": "assetCategory",
    "clientaccountid": "accountId",
    "currencyprimary": "currency",
    "principaladjustmentfactor": "principalAdjustFactor",
    "costbasis": "cost",
    "realizedpnl": "fifoPnlRealized",
    "realizedpl": "fifoPnlRealized",
    "fifounrealizedpnl": "fifoPnlUnrealized",
    "mtmpl": "mtmPnl",
    "ibexecutionid": "ibExecID",
    "externalexecutionid": "extExecID",
    "exchangeorderid": "exchOrderId",
    "notescodes": "notes",
    "notesclose": "notes",  # sic, IB's typo for Notes/Codes
    "expiration": "expiry",
    "commodity": "commodityType",
    "delivery": "deliveryType",
    "originaltradeprice": "origTradePrice",
    "originaltradedate": "origTradeDate",
    "originaltradeid": "origTradeID",
    "originalorderid": "origOrderID",
    "holdingperioddatetimewashsales": "holdingPeriodDateTime",
    "whenrealizedwashsales": "whenRealized",
    "whenreopenedwashsales": "whenReopened",
    "871mwithholding": "withholding871m",
    "marktomarket": "mtm",
    "netforextrading": "netFxTrading",
    "forextranslation": "fxTranslation",
    "marktomarketmtd": "mtmMTD",
    "marktomarketytd": "mtmYTD",
    "realizedstmtd": "realSTMTD",
    "reazliedstytd": "realSTYTD",  # sic, IB's typo
    "realizedltmtd": "realLTMTD",
    "realizedltytd": "realLTYTD",
    "realizedshorttermprofit": "realizedSTProfit",
    "realizedshorttermloss": "realizedSTLoss",
    "realizedlongtermprofit": "realizedLTProfit",
    "realizedlongtermloss": "realizedLTLoss",
    "unrealizedshorttermprofit": "unrealizedSTProfit",
    "unrealizedshorttermloss": "unrealizedSTLoss",
    "unrealizedlongtermprofit": "unrealizedLTProfit",
    "unrealizedlongtermloss": "unrealizedLTLoss",
    "mtmpnlpriorperiodpositions": "mtmPriorPeriodPositions",
    "mtmpnltransactions": "mtmTransactions",
    "accountstransfers": "accountTransfers",
    "interestaccrual": "interestAccrued",
    "commtax": "commisionsAndTax",  # sic, ibflex's spelling
    "marketbasedrate": "marketFeeRate",
    "plamount": "pnlAmount",
    "plamountinbase": "pnlAmountInBase",
    "revenue": "totalRevenue",
    "net": "totalNet",
    "netbase": "totalNetInBase",
    "accruedinterest": "accruedInt",
    "streetmailingaddress": "street",
    "street2mailingaddress": "street2",
    "citymailingaddress": "city",
    "statemailingaddress": "state",
    "countrymailingaddress": "country",
    "postalcodemailingaddress": "postalCode",
    "depositswithdrawals": "depositWithdrawals",
    "billpayactivity": "billPay",
    "brokerinterestpaidandreceived": "brokerInterest",
    "bondinterestpaidandreceived": "bondInterest",
    "feesreceivablessecurities": "feesReceivablesSec",
    "feesreceivablescommodities": "feesReceivablesCom",
    "feesreceivable": "feesReceivables",
    "commissionsreceivable": "commissionReceivables",
    "previousclosequantity": "prevCloseQuantity",
    "previouscloseprice": "prevClosePrice",
    "transactionmtmprofitandloss": "transactionMtm",
    "prioropenmtmprofitandloss": "priorOpenMtm",
    "transfercompany": "company",
    "transferaccount": "account",
    "transferaccountname": "accountName",
}

#  Class -> {normalized label: attribute}, overriding ALIASES for that class.
CLASS_ALIASES: dict[str, dict[str, str]] = {
    "ConversionRate": {"datetime": "reportDate"},
    "ClientFee": {"netrevenue": "net"},
    "ClientFeesDetail": {"datetime": "date"},
    "OpenPosition": {"quantity": "position"},
    "OptionEAE": {"closeprice": "markPrice", "basis": "costBasis", "realizedpl": "realizedPnl"},
}


class SpecError(Exception):
    """The spec couldn't be fetched, or doesn't look the way we expect."""


def make_fetch(cache: Path | None, offline: bool) -> Callable[[str], str]:
    """Return a function fetching a spec page by file name."""
    if cache:
        cache.mkdir(parents=True, exist_ok=True)

    def fetch(page: str) -> str:
        path = cache / re.sub(r"[^\w.()-]", "_", page) if cache else None
        if offline:
            if path is None or not path.exists():
                raise SpecError(f"{page!r} not in cache; re-run without --offline")
            return path.read_text(encoding="utf-8")
        url = BASE_URL + urllib.parse.quote(page)
        req = urllib.request.Request(url, headers={"User-Agent": "ibflex-spec-audit"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                text = resp.read().decode("utf-8", errors="replace")
        except OSError as exc:  # URLError, HTTPError and timeouts
            raise SpecError(f"{url}: {exc}") from exc
        if path:
            path.write_text(text, encoding="utf-8")
        return text

    return fetch


###############################################################################
#  PARSING
###############################################################################
class Page(html.parser.HTMLParser):
    """A spec page's tables (nested ones separately) as rows of cell text, and
    its links as (href, text)."""

    def __init__(self, text: str):
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self.links: list[tuple[str, str]] = []
        self._open: list[list[list[str]]] = []
        self._link: list[str] | None = None
        self.feed(text)
        self.close()
        self.tables = [[[clean(c) for c in row] for row in t if row] for t in self.tables]
        self.tables = [t for t in self.tables if t]

    def handle_starttag(self, tag, attrs):
        if tag == "a" and dict(attrs).get("href"):
            self._link = [dict(attrs)["href"], ""]
        elif tag == "table":
            self.tables.append([])
            self._open.append(self.tables[-1])
        elif not self._open:
            pass
        elif tag == "tr":
            self._open[-1].append([])
        elif tag in ("td", "th"):
            if not self._open[-1]:
                self._open[-1].append([])
            self._open[-1][-1].append("")
        elif tag in ("br", "p", "li", "div"):
            self._text("\n")

    def handle_endtag(self, tag):
        if tag == "table" and self._open:
            self._open.pop()
        elif tag == "a" and self._link:
            self.links.append((self._link[0], " ".join(self._link[1].split())))
            self._link = None

    def handle_data(self, data):
        if self._link:
            self._link[1] += data
        self._text(data)

    def _text(self, text):
        if self._open and self._open[-1] and self._open[-1][-1]:
            self._open[-1][-1][-1] += text

    def table(self, header: str) -> list[list[str]]:
        """Rows, after the header, of the first table whose first header cell
        is `header` (normalized)."""
        for t in self.tables:
            if t[0] and norm(t[0][0]) == norm(header):
                return t[1:]
        return []

    def field_table(self) -> list[list[str]]:
        """Rows of the table of documented columns: its header is "Field" or
        "Column" (or e.g. "Field Name"), then "Description"."""
        for t in self.tables:
            head = [norm(c) for c in t[0]]
            if len(head) > 1 and head[0].startswith(("field", "column")) and head[1].startswith("description"):
                return t[1:]
        return []


def clean(text: str) -> str:
    lines = (re.sub(r"[ \t\r\xa0]+", " ", ln).strip() for ln in text.split("\n"))
    return "\n".join(ln for ln in lines if ln)


def norm(label: str) -> str:
    return re.sub(r"[^a-z0-9]", "", label.lower())


def index_links(page: Page) -> dict[str, str]:
    """Title -> file name, for links to sibling pages."""
    out: dict[str, str] = {}
    for href, title in page.links:
        href = urllib.parse.unquote(href.split("#")[0])
        if title and href.endswith(".htm") and "/" not in href and ":" not in href:
            out.setdefault(title, href)
    return out


def field_labels(page: Page) -> list[str]:
    labels = (" ".join(row[0].split()) for row in page.field_table() if row[0])
    return list(dict.fromkeys(lb for lb in labels if norm(lb)))


def spec_codes(page: Page, key: str) -> dict[str, str]:
    """Code -> description; see ENUM_SOURCES."""
    rows = page.table(key)
    if rows:
        return {r[0].split()[0]: r[1] if len(r) > 1 else "" for r in rows if r[0]}
    codes = {}
    for row in page.field_table():
        if norm(row[0]) == norm(key) and len(row) > 1:
            for line in row[1].split("\n"):
                m = re.match(r"([A-Z0-9]+(?:\s*,\s*[A-Z0-9]+)*)\s+[-–—]\s*(.+)$", line)
                if m:
                    for abbr in m.group(1).split(","):
                        codes[abbr.strip()] = m.group(2)
    return codes


###############################################################################
#  AUDIT
###############################################################################
def class_fields(name: str) -> set[str]:
    return {f.name for f in dataclasses.fields(getattr(Types, name))}


def audit(fetch: Callable[[str], str]) -> tuple[list[str], list[str]]:
    """Return (gaps, errors).  Errors mean the gaps can't be trusted."""
    gaps: list[str] = []
    errors: list[str] = []

    def read(name: str) -> Page | None:
        try:
            return Page(fetch(name))
        except SpecError as exc:
            errors.append(str(exc))
            return None

    links: dict[str, str] = {}
    for index in INDEX_PAGES:
        page = read(index)
        found = index_links(page) if page else {}
        if page and not found:
            errors.append(f"index {index!r}: no page links; layout changed?")
        links = {**found, **links}
    known = SECTIONS.keys() & links.keys()
    if links and len(known) < len(SECTIONS) / 2:
        errors.append(f"only {len(known)}/{len(SECTIONS)} known pages on the index; layout changed?")
    gaps += [f"page new: {t}" for t in links if t not in SECTIONS and t not in NON_SECTION_PAGES]
    gaps += [f"page missing: {t}" for t in SECTIONS if t not in links]

    pages: dict[str, Page] = {}
    for title in sorted(links.keys() & (SECTIONS.keys() | {t for _, t, _ in ENUM_SOURCES})):
        if page := read(links[title]):
            pages[title] = page

    used = set()  # (class or None, alias key)
    for title, (container, *classes) in SECTIONS.items():
        if title not in pages:
            continue
        labels = field_labels(pages[title])
        if not labels:
            errors.append(f"{title!r}: no field table; layout changed?")
        elif not classes:
            gaps.append(f"section unmodelled: {container} ({title})")
        else:
            fields = set().union(*(class_fields(c) for c in classes))
            normed = {norm(f) for f in fields}
            for label in labels:
                key = norm(label)
                if key in normed:
                    continue
                #  A class-specific alias wins over the general one.
                alias = next(((c, key) for c in classes if key in CLASS_ALIASES.get(c, {})),
                             (None, key) if key in ALIASES else None)
                if alias:
                    used.add(alias)
                    cls, _ = alias
                    attr = CLASS_ALIASES[cls][key] if cls else ALIASES[key]
                    if attr in fields:
                        continue
                gaps.append(f"field {'/'.join(classes)}: {label}")

    for Enum, title, key in ENUM_SOURCES:
        if title not in pages:
            continue
        codes = spec_codes(pages[title], key)
        if not codes:
            errors.append(f"{title!r}: no {key!r} codes for enums.{Enum.__name__}; layout changed?")
        values = {m.value for m in Enum}
        gaps += [f"enum {Enum.__name__}: missing {c!r} ({d})" for c, d in codes.items() if c not in values]

    #  Only judge aliases unused when every page was read.
    if not errors and not any(g.startswith("page missing") for g in gaps):
        gaps += [f"alias unused: ALIASES[{k!r}]" for k in ALIASES if (None, k) not in used]
        gaps += [f"alias unused: CLASS_ALIASES[{c!r}][{k!r}]"
                 for c, a in CLASS_ALIASES.items() for k in a if (c, k) not in used]

    return sorted(set(gaps)), errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Audit ibflex against IB's Flex Query reference.")
    ap.add_argument("--cache", type=Path, help="directory to save fetched pages in")
    ap.add_argument("--offline", action="store_true", help="read pages from --cache, don't fetch")
    args = ap.parse_args(argv)
    if args.offline and not args.cache:
        ap.error("--offline requires --cache")

    gaps, errors = audit(make_fetch(args.cache, args.offline))
    print("\n".join(gaps))
    for e in errors:
        print(f"ERROR: {e}", file=sys.stderr)
    return 2 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
