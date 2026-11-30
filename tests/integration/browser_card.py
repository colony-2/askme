"""Exercise the packed card in a separate host against actual generated packets."""

import argparse
import functools
import json
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


ROOT = "How soon should alerts arrive?"
CHANNEL = "Where should immediate alerts appear?"
QUIET = "Should push alerts pause overnight?"
DIGEST = "When should the daily digest arrive?"
HISTORY = "How long should readers be able to find old alerts?"
CHOICES = ["Right away", "Daily digest", "End of week"]


def state(page, instance=0):
    return json.loads(page.locator('[data-interview]').nth(instance).text_content())


def selections(page, instance=0):
    return {answer["question_id"]: answer["option_id"] for answer in state(page, instance)["answers"]}


def question(page, text):
    heading = page.get_by_role("heading", name=text, exact=True)
    expect(heading).to_be_visible()
    return heading


def button(page, label):
    return page.get_by_role("button", name=label, exact=True)


def click(page, label):
    button(page, label).click()


def start(browser, base_url, query="", *, width=1280, mobile=False):
    page = browser.new_page(viewport={"width": width, "height": 800}, has_touch=mobile, is_mobile=mobile)
    requests, errors = [], []
    page.on("request", lambda request: requests.append(request.url))
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(base_url + query)
    expect(page.get_by_role("heading", name=ROOT, exact=True)).to_have_count(2 if "two" in query else 1)
    return page, requests, errors


def finish(page, requests, errors, *, packets=("audited",), css=True):
    base_url, _, _ = page.url.partition("?")
    assert not errors, errors
    assets = [base_url + "index.js", *(base_url + f"{name}.json" for name in packets)]
    if css:
        assets.append(base_url + "index.css")
    assert sorted(requests) == sorted([page.url, *assets]), requests
    page.close()


def minimal(browser, base_url, screenshots):
    for width, mobile, query, stack in [(1280, False, "", False), (320, True, "", True),
                                        (390, True, "", True), (1280, False, "?narrow", True)]:
        page, requests, errors = start(browser, base_url, query, width=width, mobile=mobile)
        assert page.locator('main').inner_text().split() == ' '.join([ROOT, *CHOICES]).split()
        expect(page.get_by_role("navigation")).to_have_count(0)
        expect(page.get_by_role("alert")).to_have_count(0)
        expect(page.get_by_role("button")).to_have_text(CHOICES)
        group = page.get_by_role("group", name=ROOT)
        expect(group).to_have_css("flex-direction", "column" if stack else "row")
        expect(group).to_have_css("flex-wrap", "wrap")
        expect(page.locator(".ask-interview")).to_have_css("background-color", "rgba(0, 0, 0, 0)")
        expect(page.locator(".ask-interview")).to_have_css("border-top-width", "0px")
        assert page.evaluate("document.activeElement === document.body && document.documentElement.scrollWidth === innerWidth")
        if screenshots and not query and width in (320, 1280):
            name = "phone" if mobile else "desktop"
            page.screenshot(path=screenshots / f"interview-{name}.png")
        if mobile:
            button(page, "Daily digest").tap()
            question(page, DIGEST)
            assert state(page)["answers"][0]["method"] == "tap"
        else:
            for label in CHOICES:
                page.keyboard.press("Tab")
                expect(button(page, label)).to_be_focused()
                expect(button(page, label)).to_have_css("outline-width", "2px")
            page.keyboard.press("Shift+Tab")
            page.keyboard.press("Shift+Tab")
            page.keyboard.press("Enter")
            expect(question(page, CHANNEL)).to_be_focused()
            page.keyboard.press("Tab")
            expect(button(page, "Push notification")).to_be_focused()
            page.keyboard.press("Space")
            question(page, QUIET)
            assert [answer["method"] for answer in state(page)["answers"]] == ["keyboard", "keyboard"]
        finish(page, requests, errors)

    page, requests, errors = start(browser, base_url, "?long", width=320, mobile=True)
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
    assert page.get_by_role("button").first.bounding_box()["height"] > 44
    finish(page, requests, errors)


def navigation(browser, base_url):
    page, requests, errors = start(browser, base_url, "?controls")
    expect(button(page, "Back")).to_be_disabled()
    expect(button(page, "Forward")).to_be_disabled()
    for label, current, following in [("Right away", ROOT, CHANNEL), ("Push notification", CHANNEL, QUIET),
                                      ("Pause overnight", QUIET, HISTORY)]:
        click(page, label)
        question(page, current)
        expect(button(page, label)).to_have_attribute("aria-pressed", "true")
        click(page, "Forward")
        expect(question(page, following)).to_be_focused()
        expect(button(page, "Forward")).to_be_disabled()
    click(page, "One month")
    answers = state(page)["answers"]
    click(page, "Forward")
    expect(page.get_by_role("heading")).to_have_count(0)
    expect(button(page, "Forward")).to_be_disabled()
    for current in (HISTORY, QUIET, CHANNEL, ROOT):
        click(page, "Back")
        question(page, current)
        assert state(page)["answers"] == answers
    expect(button(page, "Right away")).to_have_attribute("aria-pressed", "true")
    before = state(page)
    click(page, "Right away")
    expect(page.locator('[data-interview]')).not_to_have_text(json.dumps(before, separators=(",", ":")))
    assert state(page)["answers"] == answers
    for current in (CHANNEL, QUIET, HISTORY):
        click(page, "Forward")
        question(page, current)
        assert state(page)["answers"] == answers
    for current in (QUIET, CHANNEL, ROOT):
        click(page, "Back")
        question(page, current)
    click(page, "Daily digest")
    expect(button(page, "Daily digest")).to_have_attribute("aria-pressed", "true")
    assert selections(page) == {"frequency": "daily", "history": "month"}
    click(page, "Forward")
    question(page, DIGEST)
    expect(button(page, "Forward")).to_be_disabled()
    click(page, "Back")
    click(page, "Right away")
    click(page, "Forward")
    question(page, CHANNEL)
    expect(button(page, "Push notification")).to_have_attribute("aria-pressed", "false")
    expect(button(page, "Forward")).to_be_disabled()
    assert selections(page) == {"frequency": "immediate", "history": "month"}
    finish(page, requests, errors)


def styling_and_retry(browser, base_url):
    for query in ("?controls&style&two", "?controls&host-css&two"):
        page, requests, errors = start(browser, base_url, query)
        first, second = page.locator(".ask-interview").first, page.locator(".ask-interview").last
        expect(first.get_by_role("heading")).to_have_css("color", "rgb(100, 52, 120)")
        expect(second.get_by_role("heading")).not_to_have_css("color", "rgb(100, 52, 120)")
        assert first.get_by_role("button", name="End of week").get_attribute("class") == "ask-interview-answer"
        page.keyboard.press("Tab")
        first_button = first.get_by_role("button", name="Right away")
        expect(first_button).to_be_focused()
        expect(first_button).to_have_css("outline-width", "3px")
        expect(first_button).to_have_css("background-color", "rgb(244, 234, 255)")
        expect(second.get_by_role("button", name="Right away")).not_to_have_css("background-color", "rgb(244, 234, 255)")
        page.keyboard.press("Enter")
        expect(first_button).to_have_attribute("aria-pressed", "true")
        assert selections(page, 0) == {"frequency": "immediate"}
        daily = first.get_by_role("button", name="Daily digest")
        expect(daily).to_have_css("background-color", "rgb(26, 83, 68)")
        daily.click()
        expect(daily).to_have_attribute("aria-pressed", "true")
        assert selections(page, 0) == {"frequency": "daily"} and not selections(page, 1)
        finish(page, requests, errors, css="host-css" not in query)

    page, requests, errors = start(browser, base_url, "?controls&fail&reject")
    click(page, "Right away")
    expect(page.get_by_role("alert")).to_have_text("Could not save your answer. Try again.")
    expect(button(page, "Right away")).to_be_focused()
    expect(button(page, "Right away")).to_have_attribute("aria-pressed", "false")
    assert not selections(page)
    click(page, "Right away")
    expect(button(page, "Right away")).to_have_attribute("aria-pressed", "true")
    click(page, "None fit")
    click(page, "Cancel")
    assert selections(page) == {"frequency": "immediate"}
    click(page, "None fit")
    page.get_by_role("textbox").fill("  I’d like to see an example.  ")
    click(page, "Save response")
    click(page, "Forward")
    question(page, "Would a sample alert help you decide?")
    answer = state(page)["answers"][0]
    assert (answer["option_id"], answer["rejection_reason"], answer["response_text"]) == (
        "none_fit", "not_sure", "I’d like to see an example.")
    finish(page, requests, errors)


def races(browser, base_url):
    for scenario in ("navigate", "return", "replace"):
        page, requests, errors = start(browser, base_url, "?race")
        click(page, "Right away")
        click(page, "Forward")
        question(page, CHANNEL)
        click(page, "Defer next save")
        button(page, "Push notification").evaluate("node => { node.click(); node.click(); }")
        expect(page.get_by_role("group")).to_have_attribute("aria-busy", "true")
        expect(button(page, "Push notification")).to_be_disabled()
        expect(button(page, "Back")).to_be_disabled()
        expect(button(page, "Forward")).to_be_disabled()
        assert state(page)["settled"] == 1 and selections(page) == {"frequency": "immediate"}
        if scenario == "replace":
            old_packet = state(page)["packetId"]
            click(page, "Replace packet")
            question(page, ROOT)
            assert state(page)["packetId"] != old_packet
            click(page, "Daily digest")
            expect(button(page, "Daily digest")).to_have_attribute("aria-pressed", "true")
            click(page, "Forward")
            current = "Do you want notifications?"
        else:
            click(page, "External back")
            question(page, ROOT)
            if scenario == "return":
                click(page, "External forward")
            current = CHANNEL if scenario == "return" else ROOT
        question(page, current)
        before = state(page)
        click(page, "Finish pending save")
        page.wait_for_function("count => JSON.parse(document.querySelector('[data-interview]').textContent).settled === count",
                               arg=before["settled"] + 1)
        question(page, current)
        assert state(page) == {**before, "settled": before["settled"] + 1}
        click(page, "Finish pending save")
        assert state(page)["settled"] == before["settled"] + 1
        finish(page, requests, errors, packets=("audited", "budget"))


def budget(browser, base_url):
    page, requests, errors = start(browser, base_url, "?budget&controls")
    click(page, "Daily digest")
    click(page, "Forward")
    question(page, "Do you want notifications?")
    click(page, "No")
    click(page, "Forward")
    expect(page.get_by_role("heading")).to_have_count(0)
    click(page, "Back")
    click(page, "Back")
    click(page, "Right away")
    click(page, "Forward")
    click(page, "Forward")
    question(page, CHANNEL)
    assert selections(page) == {"frequency": "immediate", "redundant": "no"}
    finish(page, requests, errors, packets=("budget",))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("public_dir", type=Path)
    parser.add_argument("--chromium", type=Path)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)
    with ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(SimpleHTTPRequestHandler,
                                                                directory=args.public_dir)) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=args.chromium)
                url = f"http://127.0.0.1:{server.server_port}/"
                minimal(browser, url, args.screenshots)
                for check in (navigation, styling_and_retry, races, budget):
                    check(browser, url)
                browser.close()
        finally:
            server.shutdown()
    print("Packed-card Chromium checks passed")
