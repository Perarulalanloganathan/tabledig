"""Behaviours found by the December 2026 audit: unit scale on non-amounts, dashes, close matches."""
import pytest

from tabledig import Extractor, extract
from tabledig.normalize import is_dash, non_monetary_reason

reportlab = pytest.importorskip("reportlab")

from reportlab.lib import colors  # noqa: E402
from reportlab.lib.pagesizes import A4  # noqa: E402
from reportlab.lib.styles import getSampleStyleSheet  # noqa: E402
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle  # noqa: E402


def make_pdf(path, title, rows):
    doc = SimpleDocTemplate(str(path), pagesize=A4)
    table = Table(rows, colWidths=[230, 90, 90])
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)]))
    doc.build([Paragraph(title, getSampleStyleSheet()["Normal"]), Spacer(1, 12), table])
    return path


@pytest.fixture(scope="module")
def mixed_pdf(tmp_path_factory):
    return make_pdf(
        tmp_path_factory.mktemp("audit") / "mixed.pdf",
        "Consolidated results (Rs. in crores)",
        [
            ["Particulars", "FY 2025", "FY 2024"],
            ["Revenue from operations", "100", "90"],
            ["Operating margin (%)", "15%", "14%"],
            ["Basic earnings per share (Rs.)", "12", "10"],
            ["Debt equity ratio", "0.4", "0.5"],
            ["Number of employees", "1,200", "1,100"],
        ],
    )


@pytest.fixture(scope="module")
def dash_pdf(tmp_path_factory):
    return make_pdf(
        tmp_path_factory.mktemp("audit") / "dash.pdf",
        "Statement (Rs. in lakhs)",
        [
            ["Particulars", "FY 2025", "FY 2024"],
            ["Revenue", "500", "400"],
            ["Exceptional items", "—", "(25)"],
            ["Interest income", "-", "3"],
        ],
    )


@pytest.fixture(scope="module")
def ambiguous_pdf(tmp_path_factory):
    return make_pdf(
        tmp_path_factory.mktemp("audit") / "amb.pdf",
        "Results (Rs. in lakhs)",
        [
            ["Particulars", "FY 2025", "FY 2024"],
            ["Revenue from operations", "100,000", "90,000"],
            ["Other income", "5,000", "4,000"],
            ["Total income", "105,000", "94,000"],
            ["Segment revenue", "40,000", "35,000"],
        ],
    )


# ---- unit scale only applies to amounts -------------------------------------------------------
ATTRS = ["Revenue from operations", "Operating margin", "Basic earnings per share", "Debt equity ratio",
         "Number of employees"]


def by_attr(records):
    return {(r.attribute, r.column): r for r in records if r.status == "found"}


def test_scale_applies_to_amounts_only(mixed_pdf):
    got = by_attr(extract(mixed_pdf, ATTRS, normalize_units=True))
    assert got[("Revenue from operations", "FY 2025")].value == 100 * 1e7
    assert got[("Operating margin", "FY 2025")].value == 15.0
    assert got[("Basic earnings per share", "FY 2025")].value == 12.0
    assert got[("Debt equity ratio", "FY 2025")].value == 0.4
    assert got[("Number of employees", "FY 2025")].value == 1200.0


def test_unscaled_rows_say_why_and_carry_no_unit(mixed_pdf):
    got = by_attr(extract(mixed_pdf, ATTRS, normalize_units=True))
    margin = got[("Operating margin", "FY 2025")]
    assert margin.unit is None and "not an amount" in margin.note
    assert got[("Revenue from operations", "FY 2025")].unit == "base"


def test_unit_label_not_attached_to_ratios_even_without_normalising(mixed_pdf):
    got = by_attr(extract(mixed_pdf, ATTRS))
    assert got[("Revenue from operations", "FY 2025")].unit == "crores"
    assert got[("Operating margin", "FY 2025")].unit is None
    assert got[("Basic earnings per share", "FY 2025")].unit is None


@pytest.mark.parametrize(
    "label,raw,expected",
    [
        ("Operating margin (%)", "15%", True),
        ("EBITDA margin", "22", True),
        ("Basic earnings per share (Rs.)", "12", True),
        ("Debt equity ratio", "0.4", True),
        ("Number of employees", "1,200", True),
        ("Return on equity", "9.5%", True),
        ("Revenue from operations", "100", False),
        ("Total assets", "5,000", False),
        ("Number of shares (in thousands)", "5,000", False),  # shares follow the page unit
        ("Corporate tax", "40", False),  # 'rate' inside a word must not trigger
    ],
)
def test_non_monetary_detection(label, raw, expected):
    assert bool(non_monetary_reason(label, raw)) is expected


# ---- dashes ---------------------------------------------------------------------------------
def test_dash_is_zero_by_default_but_flagged(dash_pdf):
    got = by_attr(extract(dash_pdf, ["Exceptional items", "Interest income"]))
    cell = got[("Exceptional items", "FY 2025")]
    assert cell.value == 0.0 and cell.raw_value == "—"
    assert "dash" in cell.note.lower()
    assert got[("Exceptional items", "FY 2024")].note is None  # real numbers carry no dash note


def test_dash_as_missing_keeps_the_cell_without_inventing_a_number(dash_pdf):
    got = by_attr(extract(dash_pdf, ["Exceptional items", "Interest income"], dash_as="missing"))
    cell = got[("Exceptional items", "FY 2025")]
    assert cell.value is None and cell.raw_value == "—" and "dash" in cell.note.lower()
    assert got[("Interest income", "FY 2025")].value is None
    assert got[("Interest income", "FY 2024")].value == 3.0


def test_dash_as_validated():
    with pytest.raises(ValueError):
        Extractor(["x"], dash_as="nonsense")


@pytest.mark.parametrize(
    "text,expected",
    [("-", True), ("—", True), ("nil", True), ("0", False), ("(1)", False), ("", False)],
)
def test_is_dash(text, expected):
    assert is_dash(text) is expected


# ---- close matches ----------------------------------------------------------------------------
def test_close_match_is_flagged(ambiguous_pdf):
    rec = [r for r in extract(ambiguous_pdf, ["Revenue"]) if r.status == "found"][0]
    assert rec.matched_label == "Segment revenue"  # ranking unchanged
    assert "Revenue from operations" in rec.note and "close" in rec.note.lower()


def test_clear_winner_has_no_note(ambiguous_pdf):
    rec = [r for r in extract(ambiguous_pdf, ["Total income"]) if r.status == "found"][0]
    assert rec.matched_label == "Total income" and rec.note is None


def test_margin_can_be_switched_off(ambiguous_pdf):
    rec = [r for r in extract(ambiguous_pdf, ["Revenue"], ambiguity_margin=0) if r.status == "found"][0]
    assert rec.note is None


def test_same_label_with_different_values_is_flagged(tmp_path):
    """Standalone and consolidated statements often repeat a label with different numbers."""
    pytest.importorskip("reportlab")
    from reportlab.platypus import PageBreak

    doc = SimpleDocTemplate(str(tmp_path / "two.pdf"), pagesize=A4)
    styles = getSampleStyleSheet()["Normal"]

    def block(title, value):
        t = Table([["Particulars", "FY 2025"], ["Revenue from operations", value]], colWidths=[230, 90])
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)]))
        return [Paragraph(title, styles), Spacer(1, 8), t]

    doc.build(block("Standalone results", "100") + [PageBreak()] + block("Consolidated results", "140"))
    rec = [r for r in extract(tmp_path / "two.pdf", ["Revenue from operations"]) if r.status == "found"][0]
    assert rec.note and "page" in rec.note.lower()
