import json
import time
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

from tools.interaction_tester import (
    inspect_interactions,
    test_demo_interactions
)


SCREENSHOT_DIR = Path("reports/screenshots")
PAGE_TIMEOUT = 30000


def validate_website_url(url: str) -> bool:
    """Allow only HTTP/HTTPS website URLs."""

    try:
        parsed = urlparse(url)

        return (
            parsed.scheme in ("http", "https")
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
        )

    except ValueError:
        return False


def evaluate_website(url: str) -> str:
    """Evaluate a website on desktop and mobile viewports."""

    if not validate_website_url(url):
        return json.dumps({
            "status": "error",
            "message": "Invalid website URL."
        }, indent=2)

    results = {
        "status": "success",
        "url": url,
        "desktop": {},
        "mobile": {},
        "javascript_errors": [],
        "screenshots": {}
    }

    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)

            try:
                # DESKTOP TEST
                desktop_context = browser.new_context(
                    viewport={"width": 1366, "height": 768}
                )
                desktop_page = desktop_context.new_page()

                desktop_page.on(
                    "pageerror",
                    lambda error: results["javascript_errors"].append(
                        str(error)
                    )
                )

                start_time = time.time()

                try:
                    response = desktop_page.goto(
                        url,
                        wait_until="domcontentloaded",
                        timeout=PAGE_TIMEOUT
                    )

                    content = desktop_page.locator("body").inner_text(
                        timeout=10000
                    )

                    interaction_data = inspect_interactions(
                        desktop_page,
                        url
                    )
                    results["interactions"] = json.loads(interaction_data)

                    results["desktop"] = {
                        "page_loaded": bool(
                            response and response.status < 400
                        ),
                        "http_response": (
                            response.status if response else None
                        ),
                        "page_title": desktop_page.title(),
                        "content_length": len(content.strip()),
                        "load_time_ms": round(
                            (time.time() - start_time) * 1000
                        )
                    }

                    desktop_path = (
                        SCREENSHOT_DIR / "desktop.png"
                    ).resolve()

                    desktop_page.screenshot(
                        path=str(desktop_path),
                        full_page=True
                    )

                    results["screenshots"]["desktop"] = str(
                        desktop_path
                    )

                    # Run controlled interaction tests on our local demo only
                    demo_test_data = test_demo_interactions(desktop_page)
                    results["interaction_tests"] = json.loads(demo_test_data)

                except PlaywrightTimeoutError:
                    results["desktop"]["error"] = "Desktop loading timed out."

                finally:
                    desktop_context.close()

                # MOBILE TEST
                mobile_context = browser.new_context(
                    viewport={"width": 390, "height": 844},
                    device_scale_factor=1,
                    is_mobile=True,
                    has_touch=True
                )

                mobile_page = mobile_context.new_page()

                mobile_page.on(
                    "pageerror",
                    lambda error: results["javascript_errors"].append(
                        str(error)
                    )
                )

                mobile_start_time = time.time()

                try:
                    mobile_response = mobile_page.goto(
                        url,
                        wait_until="domcontentloaded",
                        timeout=PAGE_TIMEOUT
                    )

                    mobile_content = mobile_page.locator(
                        "body"
                    ).inner_text(timeout=10000)

                    overflow = mobile_page.evaluate(
                        """
                        () => ({
                            documentWidth: document.documentElement.scrollWidth,
                            viewportWidth: window.innerWidth,
                            hasHorizontalOverflow:
                                document.documentElement.scrollWidth >
                                window.innerWidth
                        })
                        """
                    )

                    results["mobile"] = {
                        "page_loaded": bool(
                            mobile_response
                            and mobile_response.status < 400
                        ),
                        "http_response": (
                            mobile_response.status
                            if mobile_response else None
                        ),
                        "load_time_ms": round(
                            (time.time() - mobile_start_time) * 1000
                        ),
                        "content_length": len(
                            mobile_content.strip()
                        ),
                        "horizontal_overflow": overflow[
                            "hasHorizontalOverflow"
                        ],
                        "document_width": overflow["documentWidth"],
                        "viewport_width": overflow["viewportWidth"]
                    }

                    mobile_path = (
                        SCREENSHOT_DIR / "mobile.png"
                    ).resolve()

                    mobile_page.screenshot(
                        path=str(mobile_path),
                        full_page=True
                    )

                    results["screenshots"]["mobile"] = str(
                        mobile_path
                    )

                except PlaywrightTimeoutError:
                    results["mobile"]["error"] = "Mobile loading timed out."

                finally:
                    mobile_context.close()

                results["tests"] = {
                    "desktop_loaded": results["desktop"].get(
                        "page_loaded", False
                    ),
                    "mobile_loaded": results["mobile"].get(
                        "page_loaded", False
                    ),
                    "mobile_horizontal_overflow": results["mobile"].get(
                        "horizontal_overflow", None
                    ),
                    "javascript_error_count": len(
                        results["javascript_errors"]
                    )
                }

            finally:
                browser.close()

    except Exception as error:
        results["status"] = "error"
        results["message"] = str(error)

    return json.dumps(results, indent=2)
