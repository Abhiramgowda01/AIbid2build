import json

from playwright.sync_api import sync_playwright

from tools.topic_evaluator import (
    load_topic_config,
    evaluate_topic_features
)


CONFIG_PATH = "topic_configs/lost_and_found.json"

# Load the topic configuration
config = load_topic_config(CONFIG_PATH)

with sync_playwright() as playwright:

    browser = playwright.chromium.launch(headless=True)

    page = browser.new_page()

    page.goto(
        "http://127.0.0.1:8000/index.html"
    )

    result = evaluate_topic_features(
        page,
        config,
        max_marks=15
    )

    print(result)

    browser.close()
