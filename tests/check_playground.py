"""Browser check against the running demo. Needs Google Chrome.

    docker compose up -d --build --wait
    python3 -m venv .venv && .venv/bin/pip install -q playwright
    .venv/bin/python tests/check_playground.py

Parts run three at a time, each in its own browser. `live` runs last and alone: it adds a file to the sample.
For a playground with other policies: check_playground.py --url http://localhost:4180 --token ... other
"""
import argparse
import json
import multiprocessing
import multiprocessing.connection
import os
import subprocess
import sys
from pathlib import Path

from playwright.sync_api import TimeoutError, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "sample"
args = argparse.ArgumentParser()
args.add_argument("--url", default="http://localhost:4180")
args.add_argument("--opa", default="http://localhost:4181")
args.add_argument("--token", default="local-only-token")
args.add_argument("--screenshots", help="folder for a picture of each step")
args.add_argument("parts", nargs="*")
args = args.parse_args()
SAME, TITLE = '#outTitle:text("same as saved")', '#cmpTitle:text("%s")'
failed = []


def check(name, ok, detail=""):
    print("ok  " if ok else "FAIL", name, "" if ok else str(detail)[:600], flush=True)
    if not ok:
        failed.append(name)


def run_curl(text):
    """Run a command shown on a page. Its first line sets a placeholder token, so skip it."""
    env = {**os.environ, "OPA_TOKEN": "none", "PLAYGROUND_TOKEN": args.token}
    out = subprocess.run(["bash", "-c", text.split("\n", 2)[2]], env=env, capture_output=True, text=True).stdout
    try:
        return json.loads(out)
    except ValueError:
        return {"error": out or "no answer"}


def upload(value):
    return {"name": "file.json", "mimeType": "application/json", "buffer": json.dumps(value).encode()}


def shot(page, name):
    if args.screenshots:
        page.screenshot(path=str(Path(args.screenshots, name + ".png")))


def until(page, test, timeout=15):
    """Waits for a Python function. page.wait_for_function needs eval, which the page's security policy blocks."""
    for _ in range(timeout * 10):
        if test():
            return True
        page.wait_for_timeout(100)
    raise TimeoutError("waited too long")


def result(page):
    return json.loads(page.evaluate("show(last.now)"))


def examples(page):
    """The Playground page: every example gives the same answer as the real OPA."""
    page.click("#tabApi")
    expects = {e["name"]: e["expect"] for e in json.loads((SAMPLE / "examples.json").read_text())}
    for value in page.eval_on_selector_all("#example option", "o => o.map(x => x.value)"):
        page.select_option("#example", value)
        name = page.eval_on_selector("#example", "s => s.selectedOptions[0].text")
        until(page, lambda: page.evaluate("last.now.result") == expects[name]
              and json.loads(page.locator("#api pre").nth(2).text_content()).get("result") == expects[name])
        answer = run_curl(page.locator("#api pre").nth(0).text_content())
        check("real OPA = playground: " + name, answer.get("result") == expects[name], answer)
    check("no real token on the page", args.token not in page.content())


def editing(page):
    page.click("#tabApi")
    page.evaluate("ed.data.setValue(ed.data.getValue().replace('\"scope\": \"own_classes\"', '\"scope\": \"all\"'))")
    page.wait_for_selector('#outTitle:text("differs")')
    check("a changed scope changes the result", len(result(page)["result"]["classes"]) == 12)
    page.wait_for_selector("#api p.none")
    own = run_curl(page.locator("#api pre").last.text_content())
    check("playground API call includes the edits", own.get("result") == result(page), own)
    page.click("#tabResult")
    shot(page, "3-changed-scope")
    page.click("#reset")
    page.wait_for_selector(SAME)

    page.evaluate("ed.policy.replaceRange('oops ', {line: 8, ch: 0})")
    page.wait_for_selector("#policy .badText")
    check("policy error is marked on its line", "✖" in page.inner_text("#policyFile option:checked"))
    shot(page, "2-error-on-its-line")
    page.click("#reset")
    page.wait_for_selector(SAME)
    check("reset removes the marks", page.locator(".bad").count() == 0)
    page.evaluate("ed.data.setValue('{')")
    page.wait_for_selector("#data .badText")
    check("data error is marked", True)
    page.click("#reset")
    page.wait_for_selector(SAME)
    page.evaluate("ed.input.setValue('{}')")
    page.wait_for_selector('#outTitle:text("differs")')
    check("an edited input differs from the saved version", True)
    page.click("#reset")
    page.wait_for_selector(SAME)

    page.evaluate("ed.policy.setValue(ed.policy.getValue().replace('default allow := false', 'default allow   :=   false'))")
    page.click("#format")
    until(page, lambda: page.evaluate("ed.policy.getValue() === repo.policies[$('policyFile').value]"))
    check("format", True)
    page.evaluate("ed.policy.setValue(ed.policy.getValue() + '\\nimport data.unused\\n')")
    page.wait_for_selector("#lint:has-text('unused')")
    check("strict check warns", True)
    page.click("#reset")
    page.check("#cov")
    page.wait_for_selector(".covered")
    check("coverage", page.locator(".missed").count() > 0)
    page.uncheck("#cov")

    page.click("#tabUses")
    page.wait_for_selector("#uses table")
    text = page.inner_text("#uses")
    check("used data lists input, data files and values", all(t in text for t in ("input.user.job", "input.user.contract_end", "2027-06-30", "gradebook/data.json", "district/data.json")), text)
    shot(page, "4-used-data")
    page.select_option("#policyFile", "maple/main.rego")
    page.wait_for_selector("#uses h2:text('Other policies')")
    check("used data lists other policies", "data.maple.gradebook" in page.inner_text("#uses"))
    page.click("#tabCode")

    page.evaluate("ed.policy.setValue('package maple\\n\\nx := opa.runtime()\\n')")
    page.wait_for_selector("#policy .badText:has-text('undefined function opa.runtime')")
    check("a blocked builtin is refused", True)
    page.click("#reset")

    columns = "[...document.querySelectorAll('main .col')].map(c => c.querySelectorAll('.pane').length).join()"
    page.evaluate("movePane('output', 'policy', 'bottom')")
    check("a pane can move to another column", page.evaluate(columns) == "3,2", page.evaluate(columns))
    page.click("#resetLayout")
    check("layout reset", page.evaluate(columns) == "2,3", page.evaluate(columns))
    split, before = page.locator("main > .split").bounding_box(), page.locator("[data-pane=policy]").bounding_box()["width"]
    page.mouse.move(split["x"] + 3, 400)
    page.mouse.down()
    page.mouse.move(split["x"] + 203, 400)
    page.mouse.up()
    check("a pane can be resized", page.locator("[data-pane=policy]").bounding_box()["width"] > before + 150)


def open_compare(page):
    page.click("#menuButton")
    page.click('#menuItems a:text("Compare")')
    page.wait_for_selector(TITLE % "the same")
    return page.locator(".side").nth


def compare(page):
    side = open_compare(page)
    side(0).locator("select").nth(1).select_option(label="All Gradebook examples (11)")
    page.wait_for_selector(TITLE % "0 of 11")
    page.click("[data-tab=Input]")
    page.evaluate("sides.B.input.setValue(sides.B.input.getValue().replace('lakeview', 'riverside'))")
    page.wait_for_selector(TITLE % "1 of 11")
    check("Input tab lists the changed input", page.locator("#cmpOut h2").all_inner_texts() == ["Principal: sees every class at their school"], page.inner_text("#cmpOut")[:200])

    person = lambda i, **more: {"user": {"id": f"n-{i}", "job": "district_analyst", "contract_end": "2027-01-01", **more}, "resource": {"app": "gradebook"}, "today": "2026-01-15"}
    side(0).locator("input[type=file]").nth(1).set_input_files(upload([person(i) for i in range(2500)]))
    side(1).locator("input[type=file]").nth(1).set_input_files(upload([person(i, **({"job": "gone"} if i == 7 else {})) for i in reversed(range(2500))]))
    page.wait_for_selector(TITLE % "of 2500", timeout=60000)
    check("2,500 inputs in batches, matched by CASE_ID_PATHS", "1 of 2500" in page.inner_text("#cmpTitle"), page.inner_text("#cmpTitle"))
    page.click("[data-tab=Result]")
    check("a case is named by its id paths", "n-7 · gradebook" in page.inner_text("#cmpOut"), page.inner_text("#cmpOut")[:200])

    # Changed rules, same policy.
    page.click("text=Reset both")
    page.wait_for_selector(TITLE % "the same")
    side(0).locator("select").nth(1).select_option(label="All Gradebook examples (11)")
    page.wait_for_selector(TITLE % "0 of 11")
    side(1).locator("select").nth(0).select_option("data/gradebook/data.json")
    side(1).locator("input[type=file]").nth(0).set_input_files(SAMPLE / "compare/gradebook_data_v2.json")
    page.wait_for_selector(TITLE % "1 of 11")
    page.click("[data-tab=Result]")
    check("v2 rules change one example", "Counselor" in page.inner_text("#cmpOut tr.differs"))


def tour(page):
    """The Compare step of the README, with the files loaded by hand."""
    side = open_compare(page)
    for n in (0, 1):
        side(n).locator("input[type=file]").nth(1).set_input_files(SAMPLE / "examples.json")
    page.wait_for_selector(TITLE % "0 of 17")
    side(1).locator("input[type=file]").nth(0).set_input_files(SAMPLE / "compare/gradebook_policy_v2.rego")
    page.wait_for_selector(TITLE % "2 of 17")
    page.click("[data-tab=Summary]")
    page.select_option("#groupBy", "input:user.job")
    first = page.locator("#cmpOut tr.pick").first.inner_text().split()
    check("grouped by job, only substitutes differ", first == ["substitute_teacher", "3", "1", "2"], first)
    shot(page, "5-group-by-job")
    page.locator("#cmpOut tr.pick").first.click()
    names = page.locator("#cmpOut tr.differs td:first-child").all_inner_texts()
    check("the mistake is in the list", names == ["Substitute teacher: contract is valid", "Substitute teacher: contract is over"], names)
    page.click("#cmpOut tr.differs:has-text('contract is over')")
    check("its details show the class", "algebra-9a" in page.inner_text("#cmpOut .diff"))
    shot(page, "5-the-mistake")
    page.click('[data-tab="API call"]')
    page.wait_for_selector('#cmpOut pre:has-text("changed_fields")')
    answer = run_curl(page.locator("#cmpOut pre").first.text_content())
    check("compare API = Compare page", answer.get("different") == 2 and answer == json.loads(page.locator("#cmpOut pre").last.text_content()), answer)


def docs(page):
    page.goto(args.url + "/#docs")
    page.wait_for_selector("#docs pre")
    for title, code in zip(page.locator("#docs h2").all_inner_texts(), page.locator("#docs pre").all_text_contents()):
        answer = run_curl(code)
        check("API page: " + title, "error" not in answer, answer)


def other(page):
    """A folder that looks nothing like the sample: tests/other_layout, without data and examples."""
    notes = page.inner_text("#notes")
    check("missing data and examples are said", "No data files" in notes and "No examples" in notes, notes)
    check("query comes from the policies", page.input_value("#query") == "data.httpapi.authz", page.input_value("#query"))
    check("queries are suggested", page.locator("#queries option").count() == 4)
    page.evaluate("""ed.input.setValue('{"method": "GET", "path": ["public"]}')""")
    until(page, lambda: page.evaluate("last.now.result?.allow === true"))
    check("query works", True)
    page.click("#tabUses")
    page.wait_for_selector("#uses table")
    check("used data works", "input.token.role" in page.inner_text("#uses") and "reads no data files" in page.inner_text("#uses"), page.inner_text("#uses"))
    page.click("#tabCode")
    page.click("#tabApi")
    page.wait_for_selector("#api pre")
    check("API call has the OPA address", "/v1/data/httpapi/authz" in page.inner_text("#api"))
    own = run_curl(page.locator("#api pre").last.text_content())
    check("playground API answers", own.get("result", {}).get("allow") is True, own)
    page.fill("#query", "data.kubernetes.admission.deny")
    page.evaluate("""ed.input.setValue('{"request": {"object": {"spec": {"containers": [{"image": "evil"}]}}}}')""")
    until(page, lambda: page.evaluate("last.now.result?.length === 1"))
    check("the second package answers", True)
    shot(page, "other-layout")
    side = open_compare(page)
    page.fill("#cmpQuery", "data.httpapi.authz.allow")
    for n in (0, 1):
        side(n).locator("input[type=file]").nth(1).set_input_files(upload([{"method": m, "path": ["public"]} for m in ("GET", "PUT", "HEAD")]))
    page.wait_for_selector(TITLE % "0 of 3")
    page.evaluate("sides.B.code.setValue(sides.B.code.getValue().replace('\"GET\"', '\"PUT\"'))")
    page.wait_for_selector(TITLE % "2 of 3")
    check("compare works", True)
    docs(page)


def live(page):
    """A file saved on disk shows up in the open page and in OPA; edits in the page stay."""
    folder = SAMPLE / "policies/maple/zz_live_check"
    policy, name = folder / "policy.rego", "maple/zz_live_check/policy.rego"
    answer = lambda: json.loads(subprocess.run(["curl", "-s", args.opa + "/v1/data/maple/zz_live_check/x"], capture_output=True, text=True).stdout or "{}").get("result")
    option = f'#policyFile option[value="{name}"]'
    folder.mkdir()
    try:
        policy.write_text("package maple.zz_live_check\n\nx := 1\n")
        page.wait_for_selector(option, state="attached", timeout=10000)
        page.select_option("#policyFile", name)
        page.evaluate("ed.data.setValue(ed.data.getValue() + ' ')")
        policy.write_text("package maple.zz_live_check\n\nx := 2\n")
        until(page, lambda: page.evaluate("ed.policy.getValue().includes('x := 2')"))
        check("a saved policy shows up in the open page", True)
        check("edits in the page are kept", page.evaluate("ed.data.getValue().endsWith(' ')"))
        for _ in range(50):
            if answer() == 2:
                break
            page.wait_for_timeout(200)
        check("OPA uses the saved policy", answer() == 2, answer())
    finally:
        policy.unlink(missing_ok=True)
        folder.rmdir()
    page.wait_for_selector(option, state="detached", timeout=10000)
    check("a deleted policy disappears", True)


PARTS = {f.__name__: f for f in (examples, editing, compare, tour, docs, live, other)}


def start_chrome(p):
    """Chrome sometimes hangs while starting on a busy computer: give up early and try once more."""
    try:
        return p.chromium.launch(channel="chrome", timeout=20000)
    except TimeoutError:
        return p.chromium.launch(channel="chrome", timeout=20000)


def run(part):
    with sync_playwright() as p:
        browser = start_chrome(p)
        page = browser.new_page(viewport={"width": 1500, "height": 950})
        page.set_default_timeout(15000)
        problems = []
        page.on("pageerror", lambda e: problems.append(str(e)))
        page.on("console", lambda m: problems.append(m.text) if m.type == "error" and "favicon" not in m.location.get("url", "") else None)
        try:
            page.goto(args.url)
            page.fill("#token", args.token)
            page.click("button")
            page.wait_for_selector(SAME)
            if part == "examples":
                shot(page, "1-first-example")
            PARTS[part](page)
        except Exception as e:
            shot(page, "failed-" + part)
            check(f"{part}: finished", False, e)
        check(f"{part}: no script errors", not problems, problems)
        browser.close()
    sys.exit(1 if failed else 0)


def run_all(parts, at_once=3):
    """True if a part failed. Each part has its own process, and only a few browsers are open at a time."""
    waiting, running, bad = list(parts), [], False
    while waiting or running:
        while waiting and len(running) < at_once:
            running.append(multiprocessing.get_context("spawn").Process(target=run, args=(waiting.pop(0),)))
            running[-1].start()
        multiprocessing.connection.wait([p.sentinel for p in running])
        for p in [p for p in running if not p.is_alive()]:
            running.remove(p)
            bad |= p.exitcode != 0
    return bad


if __name__ == "__main__":
    wanted = args.parts or [p for p in PARTS if p != "other"]
    bad = run_all([p for p in wanted if p != "live"]) | ("live" in wanted and run_all(["live"]))
    print("\nSome checks failed" if bad else "\nAll checks passed")
    sys.exit(bad)
