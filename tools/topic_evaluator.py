import json


def run_topic_tests(page, test_plan: list) -> str:
    """
    Run predefined, evidence-based feature tests on a website.

    Supported actions:
    - click
    - fill
    - expect_visible
    - expect_text
    - expect_url_contains
    """

    results = {
        "status": "success",
        "total_tests": len(test_plan),
        "passed": 0,
        "failed": 0,
        "tests": []
    }

    for test in test_plan:

        test_name = test.get("name", "Unnamed test")
        action = test.get("action")
        selector = test.get("selector")
        expected = test.get("expected")
        value = test.get("value")

        test_result = {
            "name": test_name,
            "action": action,
            "passed": False,
            "evidence": None
        }

        try:

            if action == "click":

                page.locator(selector).click(timeout=5000)

                test_result["evidence"] = "Element clicked successfully"

            elif action == "fill":

                page.locator(selector).fill(
                    value,
                    timeout=5000
                )

                test_result["evidence"] = (
                    "Input filled successfully"
                )

            elif action == "expect_visible":

                visible = page.locator(
                    selector
                ).is_visible()

                test_result["passed"] = visible
                test_result["evidence"] = {
                    "visible": visible
                }

            elif action == "expect_text":

                actual_text = page.locator(
                    selector
                ).inner_text(timeout=5000)

                passed = expected in actual_text

                test_result["passed"] = passed
                test_result["evidence"] = {
                    "expected": expected,
                    "actual": actual_text
                }

            elif action == "expect_url_contains":

                actual_url = page.url

                passed = expected in actual_url

                test_result["passed"] = passed
                test_result["evidence"] = {
                    "expected": expected,
                    "actual": actual_url
                }

            else:

                raise ValueError(
                    f"Unsupported test action: {action}"
                )

            # Successful actions count as passed.
            if action in ("click", "fill"):
                test_result["passed"] = True

        except Exception as error:

            test_result["error"] = str(error)

        if test_result["passed"]:
            results["passed"] += 1
        else:
            results["failed"] += 1

        results["tests"].append(test_result)

    return json.dumps(results, indent=2)


def load_topic_config(config_path: str) -> dict:
    """Load and validate a topic configuration."""

    from pathlib import Path

    path = Path(config_path)

    if not path.is_file():
        raise FileNotFoundError(
            f"Topic configuration not found: {config_path}"
        )

    with path.open("r", encoding="utf-8") as file:
        config = json.load(file)

    if not isinstance(config.get("features"), list):
        raise ValueError("Configuration must contain a features list.")

    if config.get("total_features") != len(config["features"]):
        raise ValueError("total_features does not match the features list.")

    for feature in config["features"]:
        if not feature.get("id") or not feature.get("name"):
            raise ValueError("Every feature needs an id and name.")

        if not isinstance(feature.get("tests"), list):
            raise ValueError(
                f"Feature {feature.get('id')} must contain a tests list."
            )

    return config


def evaluate_topic_features(page, config: dict, max_marks: int = 15) -> str:
    """
    Evaluate configured topic features and calculate the topic score.

    A feature is counted as found only when all its tests pass.
    """

    if max_marks not in (10, 15):
        raise ValueError("Maximum marks must be 10 or 15.")

    feature_results = []

    for feature in config["features"]:

        test_data = json.loads(
            run_topic_tests(page, feature["tests"])
        )

        feature_passed = (
            test_data["status"] == "success"
            and test_data["total_tests"] > 0
            and test_data["failed"] == 0
        )

        feature_results.append({
            "feature_id": feature["id"],
            "feature_name": feature["name"],
            "found": feature_passed,
            "tests_passed": test_data["passed"],
            "tests_failed": test_data["failed"],
            "evidence": test_data["tests"]
        })

    total_features = len(feature_results)

    features_found = sum(
        1 for feature in feature_results
        if feature["found"]
    )

    score = (
        max_marks * features_found / total_features
        if total_features else 0
    )

    return json.dumps({
        "status": "success",
        "topic": config["topic"],
        "maximum_marks": max_marks,
        "total_features": total_features,
        "features_found": features_found,
        "features_missing": total_features - features_found,
        "topic_score": round(score, 2),
        "feature_results": feature_results
    }, indent=2)
