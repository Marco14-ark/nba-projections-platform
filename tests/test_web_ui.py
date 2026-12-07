"""Static checks of the published page (web/index.html): required sections, time zone, honesty rules."""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML = open(os.path.join(ROOT, "web", "index.html"), encoding="utf-8").read()


def test_required_sections_present():
    for s in ("Player Props", "Game Markets", "Market Opportunities", "Results", "Model Performance", "Advanced Analysis", "Proyección", "Línea",
              "Over", "Under", "Marcador<br>esperado", "Moneyline", "Spread", "Team Totals", "NO MARKET DATA", "STALE DATA", "DATA UNAVAILABLE",
              "Plantilla incierta", "Desactualizado", "Over %", "Under %", "Dif."):
        assert s in HTML, s


def test_times_are_mexico_city():
    assert 'const tz = "America/Mexico_City"' in HTML
    assert "toLocaleString(\"es-MX\", { timeZone: tz" in HTML and "toLocaleDateString(\"en-CA\", { timeZone: tz })" in HTML


def test_mobile_viewport_and_responsive_rules():
    assert re.search(r'<meta name="viewport" content="width=device-width', HTML)
    assert re.search(r"@media \(max-width: \d+px\)", HTML) and "[data-pane], [data-pane] .card > * { min-width: 0; }" in HTML
    assert "main > *, .dash > *, .dash-side > * { min-width: 0; }" in HTML        # wide tables never widen the page


def test_no_hardcoded_odds_or_lines():
    # every price shown comes from data/*.json; the page itself carries no sample sportsbook numbers
    assert not re.search(r'price"?\s*:\s*-?\d{3}', HTML)
    assert "SYNTHETIC" not in HTML


def test_over_under_shown_only_with_a_real_line():
    # model-only cards show no Over/Under % at all (no line -> no probability), real ones show the book line
    assert "const po = x.model_only ? null : o?.p_model, pu = x.model_only ? null : u?.p_model;" in HTML
    assert '<div class="k">Línea</div><div class="v">${line ?? "—"}</div>' in HTML


def test_images_are_licensed_only():
    assert "cdn.nba.com/headshots" not in HTML and "cdn.nba.com/logos" not in HTML and "espncdn" not in HTML
    assert 'getJSON("data/media/photos.json")' in HTML and "photoCredit(" in HTML and 'loading="lazy"' in HTML
