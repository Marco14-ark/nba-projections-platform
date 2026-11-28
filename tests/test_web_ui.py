"""Static checks of the published page (web/index.html): required sections, time zone, honesty rules."""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML = open(os.path.join(ROOT, "web", "index.html"), encoding="utf-8").read()


def test_required_sections_present():
    for s in ("Player Props", "Game Markets", "Market Opportunities", "Results", "Advanced Analysis", "Marcador esperado",
              "Nuestra proyección", "Línea de la casa", "NO MARKET DATA", "STALE DATA", "DATA UNAVAILABLE", "NO BET · investigación"):
        assert s in HTML, s


def test_times_are_mexico_city():
    assert 'const tz = "America/Mexico_City"' in HTML
    assert "toLocaleString(\"es-MX\", { timeZone: tz" in HTML and "toLocaleDateString(\"en-CA\", { timeZone: tz })" in HTML


def test_mobile_viewport_and_responsive_rules():
    assert re.search(r'<meta name="viewport" content="width=device-width', HTML)
    assert "@media (max-width: 520px)" in HTML and "[data-pane], [data-pane] .card > * { min-width: 0; }" in HTML


def test_no_hardcoded_odds_or_lines():
    # every price shown comes from data/*.json; the page itself carries no sample sportsbook numbers
    assert not re.search(r'price"?\s*:\s*-?\d{3}', HTML)
    assert "SYNTHETIC" not in HTML


def test_over_under_cards_always_show_their_line():
    assert '${s === "over" ? "Over" : "Under"} ${x.line}' in HTML        # Over/Under % never shown without the line
