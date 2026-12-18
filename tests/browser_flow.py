from playwright.sync_api import sync_playwright, expect

with sync_playwright() as api:
    browser = api.chromium.launch()
    page = browser.new_page()
    page.goto("http://127.0.0.1:5173")
    page.click("#create")
    expect(page.locator("#status")).to_have_text("Needs review", timeout=20000)
    page.fill("#draft", "Reviewed locally")
    page.click("#approve")
    expect(page.locator("#status")).to_have_text("Approved")
    expect(page.locator("#draft")).to_have_value("Reviewed locally")
    page.click("#create")
    page.click("#reject")
    expect(page.locator("#status")).to_have_text("Rejected")
    page.select_option("#scenario", label="Technical")
    page.click("#create")
    expect(page.locator("#detail")).to_contain_text("Password Reset")
    browser.close()
