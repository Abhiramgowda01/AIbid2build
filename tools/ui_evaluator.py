import json


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _safe_evaluate(page, script: str, fallback):
    """Run a JS snippet on the page and return the result or fallback."""
    try:
        return page.evaluate(script)
    except Exception:
        return fallback


# ---------------------------------------------------------------------------
# 1. Typography & Readability
# ---------------------------------------------------------------------------

def _check_typography(page) -> dict:
    """
    Collect body font size, line-height, font family and heading hierarchy.
    """

    data = _safe_evaluate(page, """
        () => {
            const body = document.body;
            const style = window.getComputedStyle(body);

            const headings = ["h1","h2","h3","h4","h5","h6"];
            const found = headings.filter(tag =>
                document.querySelector(tag) !== null
            );

            const fontSizePx = parseFloat(style.fontSize) || 0;

            return {
                font_family: style.fontFamily,
                font_size_px: fontSizePx,
                line_height: style.lineHeight,
                heading_tags_present: found
            };
        }
    """, {})

    font_size_px = data.get("font_size_px", 0)
    headings = data.get("heading_tags_present", [])

    readable = font_size_px >= 14
    has_hierarchy = len(headings) >= 2

    return {
        "font_family": data.get("font_family", "unknown"),
        "font_size_px": font_size_px,
        "line_height": data.get("line_height", "unknown"),
        "heading_tags_present": headings,
        "readable_font_size": readable,
        "heading_hierarchy": has_hierarchy,
        "passed": readable and has_hierarchy
    }


# ---------------------------------------------------------------------------
# 2. Color Contrast (heuristic — computed background vs text)
# ---------------------------------------------------------------------------

def _parse_rgb(css_color: str):
    """Parse rgb(r, g, b) string into a tuple of ints, or None."""
    try:
        inner = css_color.strip()
        if inner.startswith("rgb"):
            nums = inner.split("(")[1].rstrip(")").split(",")
            return tuple(int(float(n.strip())) for n in nums[:3])
    except Exception:
        pass
    return None


def _relative_luminance(r, g, b) -> float:
    """WCAG 2.1 relative luminance."""
    def channel(c):
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def _contrast_ratio(fg, bg) -> float:
    """WCAG contrast ratio between two RGB tuples."""
    l1 = _relative_luminance(*fg)
    l2 = _relative_luminance(*bg)
    lighter = max(l1, l2)
    darker  = min(l1, l2)
    return round((lighter + 0.05) / (darker + 0.05), 2)


def _check_color_contrast(page) -> dict:
    """
    Sample the body background and text color and calculate WCAG contrast.
    Falls back to 'unknown' when colors are non-RGB (gradients, images, etc.).
    """

    colors = _safe_evaluate(page, """
        () => {
            const style = window.getComputedStyle(document.body);
            return {
                background: style.backgroundColor,
                color: style.color
            };
        }
    """, {})

    bg_raw  = colors.get("background", "")
    fg_raw  = colors.get("color", "")

    bg = _parse_rgb(bg_raw)
    fg = _parse_rgb(fg_raw)

    if bg and fg:
        ratio = _contrast_ratio(fg, bg)
        # WCAG AA normal text minimum is 4.5:1
        passed = ratio >= 4.5
        note   = "WCAG AA compliant" if passed else "Below WCAG AA threshold"
    else:
        ratio  = None
        passed = None
        note   = "Could not compute (non-solid background or color)"

    return {
        "background_color": bg_raw,
        "text_color": fg_raw,
        "contrast_ratio": ratio,
        "wcag_aa_passed": passed,
        "note": note,
        "passed": passed is True
    }


# ---------------------------------------------------------------------------
# 3. Responsive Design
# ---------------------------------------------------------------------------

def _check_responsive(page) -> dict:
    """
    Check viewport meta tag, horizontal overflow, and CSS media-query usage.
    """

    data = _safe_evaluate(page, """
        () => {
            const viewport = document.querySelector(
                'meta[name="viewport"]'
            );
            const viewportContent = viewport
                ? viewport.getAttribute("content")
                : null;

            const overflow = document.documentElement.scrollWidth
                > window.innerWidth;

            const sheets = Array.from(document.styleSheets);
            let hasMediaQuery = false;

            for (const sheet of sheets) {
                try {
                    const rules = Array.from(sheet.cssRules || []);
                    if (rules.some(r => r.type === CSSRule.MEDIA_RULE)) {
                        hasMediaQuery = true;
                        break;
                    }
                } catch (_) {}
            }

            return {
                viewport_meta: viewportContent,
                horizontal_overflow: overflow,
                has_media_queries: hasMediaQuery
            };
        }
    """, {})

    has_viewport = bool(data.get("viewport_meta"))
    no_overflow  = not data.get("horizontal_overflow", True)
    has_mq       = data.get("has_media_queries", False)

    return {
        "viewport_meta": data.get("viewport_meta"),
        "horizontal_overflow": data.get("horizontal_overflow"),
        "has_media_queries": has_mq,
        "passed": has_viewport and no_overflow
    }


# ---------------------------------------------------------------------------
# 4. Navigation & Usability
# ---------------------------------------------------------------------------

def _check_navigation(page) -> dict:
    """
    Check for semantic nav, labeled images, and button accessibility.
    """

    data = _safe_evaluate(page, """
        () => {
            const navCount = document.querySelectorAll("nav").length;

            const images   = Array.from(document.querySelectorAll("img"));
            const totalImages  = images.length;
            const imagesWithAlt = images.filter(
                img => img.getAttribute("alt") !== null
            ).length;

            const buttons = Array.from(
                document.querySelectorAll("button, a, input[type='submit']")
            );
            const unlabeled = buttons.filter(el => {
                const text  = (el.innerText || el.value || "").trim();
                const label = el.getAttribute("aria-label") || "";
                return !text && !label;
            }).length;

            const hasSkipLink = !!document.querySelector(
                'a[href="#main"], a[href="#content"], a[href="#skip"]'
            );

            return {
                nav_elements: navCount,
                total_images: totalImages,
                images_with_alt: imagesWithAlt,
                unlabeled_interactive: unlabeled,
                has_skip_link: hasSkipLink
            };
        }
    """, {})

    has_nav     = data.get("nav_elements", 0) > 0
    total_imgs  = data.get("total_images", 0)
    alt_imgs    = data.get("images_with_alt", 0)
    unlabeled   = data.get("unlabeled_interactive", 0)
    alt_ok      = (total_imgs == 0) or (alt_imgs == total_imgs)

    return {
        "nav_elements": data.get("nav_elements", 0),
        "total_images": total_imgs,
        "images_with_alt": alt_imgs,
        "unlabeled_interactive_elements": unlabeled,
        "has_skip_link": data.get("has_skip_link", False),
        "all_images_have_alt": alt_ok,
        "passed": has_nav and alt_ok and unlabeled == 0
    }


# ---------------------------------------------------------------------------
# 5. Visual Consistency
# ---------------------------------------------------------------------------

def _check_visual_consistency(page) -> dict:
    """
    Detect CSS framework usage and count distinct font families.
    """

    data = _safe_evaluate(page, """
        () => {
            const links = Array.from(
                document.querySelectorAll("link[rel='stylesheet'], style")
            );
            const hrefs = links.map(l =>
                l.href || l.innerText || ""
            ).join(" ").toLowerCase();

            const bootstrap  = hrefs.includes("bootstrap");
            const tailwind   = hrefs.includes("tailwind");
            const bulma      = hrefs.includes("bulma");
            const foundation = hrefs.includes("foundation");

            const elements = Array.from(
                document.querySelectorAll("body *")
            ).slice(0, 50);

            const families = new Set(
                elements.map(el =>
                    window.getComputedStyle(el).fontFamily
                )
            );

            return {
                uses_bootstrap:  bootstrap,
                uses_tailwind:   tailwind,
                uses_bulma:      bulma,
                uses_foundation: foundation,
                distinct_font_families: families.size
            };
        }
    """, {})

    uses_framework = any([
        data.get("uses_bootstrap"),
        data.get("uses_tailwind"),
        data.get("uses_bulma"),
        data.get("uses_foundation")
    ])

    distinct_fonts = data.get("distinct_font_families", 0)
    # More than 4 distinct computed families often signals inconsistency
    consistent_fonts = distinct_fonts <= 4

    return {
        "uses_bootstrap":          data.get("uses_bootstrap", False),
        "uses_tailwind":           data.get("uses_tailwind", False),
        "uses_bulma":              data.get("uses_bulma", False),
        "uses_foundation":         data.get("uses_foundation", False),
        "uses_css_framework":      uses_framework,
        "distinct_font_families":  distinct_fonts,
        "consistent_typography":   consistent_fonts,
        "passed": consistent_fonts
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def evaluate_ui(page) -> str:
    """
    Evaluate a web page across five UI dimensions and return a JSON report.

    Dimensions:
    - typography:    Font size, line-height, heading hierarchy.
    - color_contrast: WCAG AA contrast ratio for body text.
    - responsive:    Viewport meta, overflow, media queries.
    - navigation:    Semantic nav, alt text, labeled buttons.
    - consistency:   CSS framework usage, font-family count.

    Each dimension exposes a boolean 'passed' flag for scoring.
    """

    checks = {
        "typography":    _check_typography(page),
        "color_contrast": _check_color_contrast(page),
        "responsive":    _check_responsive(page),
        "navigation":    _check_navigation(page),
        "consistency":   _check_visual_consistency(page)
    }

    dimensions_passed = sum(
        1 for c in checks.values() if c.get("passed") is True
    )
    total_dimensions  = len(checks)

    return json.dumps({
        "status":            "success",
        "dimensions_passed": dimensions_passed,
        "total_dimensions":  total_dimensions,
        "checks":            checks
    }, indent=2)
