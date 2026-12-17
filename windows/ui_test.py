"""Test the installed service from Edge with synthetic data, no API credentials."""
from playwright.sync_api import sync_playwright, expect
import pymupdf

with pymupdf.open() as pdf:
    page = pdf.new_page()
    page.insert_text((60, 120), "See Fig. 2 for details. " * 4)
    page = pdf.new_page()
    page.draw_line((80, 320), (330, 215), color=(0, 0.4, 0.4), width=3)
    page.insert_text((60, 360), "Fig. 2. Raman spectrum of the sample after annealing.")
    page.insert_text((60, 400), "This is a test document with a chart and some additional text for indexing.")
    sample = pdf.tobytes()

with sync_playwright() as pw:
    browser = pw.chromium.launch(channel="msedge")
    ui = browser.new_page()
    ui.set_default_timeout(10000)
    errors = []
    ui.on("pageerror", lambda e: errors.append(str(e)))
    root = "http://127.0.0.1:18761"
    api = ui.request
    nid = api.post(root + "/api/notebooks", data={"name":"Figure sample"}).json()["id"]
    path = root + f"/api/notebooks/{nid}"
    assert api.post(path + "/sources", multipart={"file":{"name":"spectra.pdf","mimeType":"application/pdf","buffer":sample}}).ok
    results = api.post(path + "/figures", data={"phrase":"raman"}).json()["hits"]
    assert len(results) == 1 and results[0]["page"] == 2, results
    assert not api.post(path + "/figures", data={"phrase":"", "source_ids":[-1]}).json()["hits"]
    ui.goto(root)
    ui.locator("#notebooks button").filter(has_text="Figure sample").first.click()
    ui.click("#openSettings")
    ui.select_option(".c-provider","openrouter")
    expect(ui.locator(".freeOnly")).to_be_checked()
    expect(ui.locator(".mlist input:checked")).to_have_value("openrouter/free")
    expect(ui.locator("#importModel")).to_have_value("")
    expect(ui.locator("#backupModel")).to_have_value("")
    ui.click('[data-panel="about"]')
    expect(ui.locator("#about")).to_contain_text("API key")
    ui.click('[data-panel="appearance"]')
    ui.select_option("#themeChoice","dark")
    ui.select_option("#textSize","130")
    ui.click("#saveLook")
    expect(ui.locator("#setDlg")).to_be_hidden()
    ui.reload()
    expect(ui.locator("html")).to_have_attribute("data-theme","dark")
    ui.wait_for_function("document.documentElement.style.getPropertyValue('--readingScale') === '1.3'")
    ui.locator("#notebooks button").filter(has_text="Figure sample").first.click()
    ui.click("#findPassage")
    ui.click("#figureMode")
    ui.fill("#phrase","Raman")
    ui.press("#phrase","Enter")
    ui.locator("#matches .result").first.click()
    expect(ui.locator("#pageNumber")).to_have_text("2 / 2")
    ui.wait_for_function("document.querySelector('#vBody img')?.naturalWidth > 0")
    ui.click("#vClose")
    ui.click("#chatTab")
    # Render a saved response shape, without a provider request.
    ui.evaluate("""hit => drawBot({text:'See the spectrum [1].', cites:[
      {...hit, n:1, figures:[hit.phrase]}]}) && true""", results[0])
    ui.click(".figureLink")
    expect(ui.locator("#pageNumber")).to_have_text("2 / 2")
    ui.click("#vClose")
    ui.click("#scope")
    ui.fill("#scopeFilter", "spectra")
    ui.locator("#scopeList input").first.check()
    ui.click("#scopeApply")
    expect(ui.locator("#scope")).to_contain_text("spectra")
    # Simulate the transport only. No account or saved settings are modified.
    ui.evaluate("""() => {
      cfg.models = [{id:'test',provider:'custom',label:'test'}];
      fillModels();
      const original = window.fetch;
      window.fetch = (url, opts) => {
        if (!String(url).endsWith('/chat/stream')) return original(url, opts);
        return new Response(new ReadableStream({start(controller) {
          controller.enqueue(new TextEncoder().encode(JSON.stringify({delta:'Working draft'}) + String.fromCharCode(10)));
          opts.signal.addEventListener('abort', () => controller.error(new DOMException('Stopped', 'AbortError')));
        }}));
      };
    }""")
    ui.fill("#q","What does the graph show?")
    ui.click("#send")
    expect(ui.locator(".streamText")).to_contain_text("Working draft")
    ui.click("#stopTask")
    expect(ui.locator("#send")).to_be_visible()
    expect(ui.locator("#thread")).to_contain_text("Incomplete")
    ui.once("dialog", lambda dialog: dialog.accept())
    with ui.expect_response(lambda r: r.url.endswith("/history") and r.request.method == "PUT"):
        ui.click("#clear")
    ui.wait_for_function("async () => !(await (await fetch('/api/notebooks/' + nb + '/history')).json())")
    assert not errors, errors
    browser.close()
