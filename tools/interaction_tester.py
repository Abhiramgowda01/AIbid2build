import json
from urllib.parse import urljoin, urlparse


def inspect_interactions(page, website_url: str) -> str:
    """Inspect links, buttons and forms without triggering actions."""

    try:
        page_origin = urlparse(website_url).netloc

        links = page.locator("a").evaluate_all("""
            elements => elements.map(element => ({
                text: (
                    element.innerText ||
                    element.getAttribute("aria-label") ||
                    ""
                ).trim(),
                href: element.getAttribute("href"),
                target: element.getAttribute("target")
            }))
        """)

        buttons = page.locator(
            "button, input[type='button'], input[type='submit']"
        ).evaluate_all("""
            elements => elements.map(element => ({
                text: (
                    element.innerText ||
                    element.value ||
                    element.getAttribute("aria-label") ||
                    ""
                ).trim(),
                type: element.getAttribute("type") || "button",
                disabled: element.disabled,
                visible: !!(
                    element.getClientRects().length &&
                    getComputedStyle(element).visibility !== "hidden"
                )
            }))
        """)

        forms = page.locator("form").evaluate_all("""
            elements => elements.map(form => ({
                action: form.getAttribute("action") || "",
                method: (form.getAttribute("method") || "GET").toUpperCase(),
                fields: Array.from(form.elements).map(field => ({
                    name: field.name || "",
                    type: field.type || "",
                    required: field.required,
                    disabled: field.disabled
                })),
                valid: form.checkValidity()
            }))
        """)

        internal_links = []
        external_links = []

        for link in links:
            href = link.get("href")

            if not href:
                continue

            absolute_url = urljoin(website_url, href)
            parsed = urlparse(absolute_url)

            if parsed.scheme not in ("http", "https"):
                continue

            if parsed.netloc == page_origin:
                internal_links.append(absolute_url)
            else:
                external_links.append(absolute_url)

        usable_buttons = [
            button for button in buttons
            if button["visible"] and not button["disabled"]
        ]

        results = {
            "status": "success",
            "link_count": len(links),
            "internal_link_count": len(internal_links),
            "external_link_count": len(external_links),
            "button_count": len(buttons),
            "usable_button_count": len(usable_buttons),
            "form_count": len(forms),
            "valid_form_count": sum(
                1 for form in forms if form["valid"]
            ),
            "links": links[:50],
            "buttons": buttons[:50],
            "forms": forms[:20],
            "note": (
                "Readiness inspection only. "
                "No buttons clicked and no forms submitted."
            )
        }

        return json.dumps(results, indent=2)

    except Exception as error:
        return json.dumps({
            "status": "error",
            "message": str(error)
        }, indent=2)


def test_demo_interactions(page) -> str:
    """
    Test known interactions on our controlled demo website only.
    """

    from urllib.parse import urlparse

    parsed = urlparse(page.url)

    # Safety guard: only run on our local demo website.
    if (
        parsed.hostname not in ("127.0.0.1", "localhost")
        or "/test_website/" not in parsed.path
    ):
        return json.dumps({
            "status": "skipped",
            "reason": "Not the approved local demo website."
        }, indent=2)

    results = {
        "status": "success",
        "working_button": {},
        "broken_button": {},
        "registration_form": {},
        "disabled_button": {}
    }

    javascript_errors = []

    page.on(
        "pageerror",
        lambda error: javascript_errors.append(str(error))
    )

    try:
        # TEST 1: Working button
        page.locator("#working-button").click()

        status_text = page.locator("#status-text").inner_text()

        results["working_button"] = {
            "passed": status_text == "Button clicked successfully!",
            "message": status_text
        }

        # TEST 2: Broken button
        errors_before = len(javascript_errors)

        page.locator("#broken-button").click()

        new_errors = javascript_errors[errors_before:]

        results["broken_button"] = {
            "error_detected": any(
                "Deliberate test failure" in error
                for error in new_errors
            ),
            "errors": new_errors
        }

        # TEST 3: Registration form
        page.locator("#name").fill("Test Participant")
        page.locator("#email").fill("test@example.com")

        page.locator("#registration-form button[type='submit']").click()

        # Wait until the success message actually appears
        page.wait_for_function(
            """
            () => {
                const message = document.querySelector("#success-message");
                return message &&
                    message.innerText.trim() === "Registration successful!";
            }
            """,
            timeout=5000
        )

        confirmation = page.locator("#success-message").inner_text()

        results["registration_form"] = {
            "submitted": True,
            "confirmation": confirmation,
            "passed": confirmation == "Registration successful!"
        }

        # TEST 4: Disabled button
        disabled_button = page.locator("#disabled-button")

        results["disabled_button"] = {
            "detected": disabled_button.is_disabled(),
            "passed": disabled_button.is_disabled()
        }

    except Exception as error:
        results["status"] = "partial"
        results["error"] = str(error)

    results["javascript_errors"] = javascript_errors

    return json.dumps(results, indent=2)

