"""Design v5 «Calm glass» (v0.35.0): the contract behind the user's review — calm colours,
flat content, compact controls, light-aware glass only on the navigation layer, CSP-safe."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent.parent
CSS = (ROOT / "vacuum/static/style.css").read_text(encoding="utf-8")
V5 = CSS.split('v5 "Calm glass"', 1)[1]
HTML = (ROOT / "vacuum/static/index.html").read_text(encoding="utf-8")
SW = (ROOT / "vacuum/static/sw.js").read_text(encoding="utf-8")


def test_no_pointer_light_v036():
    """v0.36: the highlight that followed the pointer was removed (user feedback)."""
    assert not (ROOT / "vacuum/static/light.js").exists()
    assert "light.js" not in HTML and "light.js" not in SW
    assert "--mx" not in CSS and "glint" not in CSS


def test_compact_controls_and_touch_targets():
    assert "--h:32px" in V5
    assert "@media (pointer:coarse){:root{--h:44px}}" in V5


def test_no_gradients_or_glow_on_buttons_and_content():
    assert "--grad:linear-gradient(var(--accent-fill),var(--accent-fill))" in V5
    assert "--glow:none" in V5 and "--sheen:none" in V5
    assert ".panel::before,.panel::after{content:none}" in V5


def test_glass_only_on_chrome_with_light():
    rule = re.search(r"\naside,\.mobile,\.bottom-nav,dialog\{([^}]*)\}", V5).group(1)
    assert "backdrop-filter" in rule and "var(--spec-top)" in rule
    content = re.search(r"\n\.panel,\.status-strip \.stat,[^{]*\{([^}]*)\}", V5).group(1)
    assert "backdrop-filter:none" in content


def test_accessibility_preferences():
    for needle in ("prefers-reduced-transparency:reduce", "prefers-contrast:more",
                   "forced-colors:active",
                   "@supports not ((backdrop-filter:blur(1px))"):
        assert needle in V5, needle


def test_typography_and_raw_text():
    assert "text-wrap:balance" in V5 and "text-wrap:pretty" in V5
    assert "hyphens:auto" not in V5 and '<html lang="ru">' in HTML
    assert "::file-selector-button" in V5
    assert ".panel>dl:not(.ob-map){display:grid" in V5
