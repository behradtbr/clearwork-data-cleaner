"""Real Chromium workflows against an isolated local server, no client data."""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright


@pytest.fixture(scope='module')
def server(tmp_path_factory):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    env = {**os.environ, 'DATA_DIR': str(tmp_path_factory.mktemp('browser-data')), 'API_TOKEN': '', 'QWEN_BASE_URL': ''}
    process = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'app.main:create_app', '--factory', '--host', '127.0.0.1', '--port', str(port)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    base = f'http://127.0.0.1:{port}'
    try:
        for _ in range(100):
            if process.poll() is not None:
                raise RuntimeError(process.stderr.read().decode())
            try:
                if httpx.get(base + '/api/health', timeout=1).status_code == 200: break
            except httpx.HTTPError: pass
            time.sleep(0.05)
        else: raise RuntimeError('Server not ready')
        yield base
    finally:
        process.terminate(); process.wait(timeout=10); process.stderr.close()


@pytest.mark.parametrize('width', [1440, 390])
def test_browser_cleaning_and_automations(server, width):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': width, 'height': 1000})
        errors = []; page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(server)
        expect(page.get_by_role('heading', name='Data cleaner')).to_be_visible()
        token = page.get_by_role('button', name='Set API token')
        token.focus()
        page.keyboard.press('Enter')
        expect(page.get_by_role('dialog', name='Workspace API token')).to_be_visible()
        expect(page.locator('#api-token')).to_be_focused()
        page.keyboard.press('Escape')
        expect(token).to_be_focused()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.get_by_role('button', name='Try example data').click()
        expect(page.locator('#run')).to_be_enabled()
        for name in ['name', 'email', 'balance']:
            rule = page.locator(f'details[data-column="{name}"]')
            rule.locator('summary').click()
            rule.locator('[data-field="enabled"]').check()
            if name == 'name': rule.locator('[data-field="collapse_spaces"]').check()
            elif name == 'email': rule.locator('[data-field="case"]').select_option('lower')
            else: rule.locator('[data-field="kind"]').select_option('number')
        page.locator('#deduplicate').check(); page.locator('#drop-empty').check()
        page.get_by_role('button', name='Run cleaning').click()
        expect(page.get_by_role('heading', name='Your cleaned data is ready.')).to_be_visible()
        expect(page.locator('#result-stats')).to_contain_text('4')
        expect(page.locator('#preview')).to_contain_text('1250.50')
        expect(page.locator('#preview')).to_contain_text('00120')
        with page.expect_download() as download:
            page.get_by_role('button', name='Download CSV', exact=False).click()
        assert 'Alice Morgan,alice@example.com,1250.50,00120' in Path(download.value.path()).read_text()
        page.get_by_role('button', name='Show original').click()
        expect(page.locator('#preview-badge')).to_have_text('Original')
        page.get_by_role('button', name='Show cleaned').click()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        Path('docs/screenshots').mkdir(parents=True, exist_ok=True)
        page.evaluate('window.scrollTo(0, 0)')
        viewport_name = 'desktop' if width == 1440 else 'mobile'
        page.screenshot(path=f'docs/screenshots/workbench-{viewport_name}.png', full_page=True)
        # Native form, template evaluation and saved draft.
        page.locator('.nav[data-tab="automation"]').click()
        page.get_by_role('button', name='Prepare draft').click()
        expect(page.locator('#draft-output')).to_have_value('Hello Mira,\n\nThank you for contacting us about your account. We’ll review your request and follow up shortly.')
        page.locator('#event-title').fill('Data review')
        page.locator('#event-start').fill('2026-11-15T10:00')
        page.locator('#event-end').fill('2026-11-15T11:00')
        with page.expect_download() as download:
            page.get_by_role('button', name='Create calendar file').click()
        assert 'SUMMARY:Data review' in Path(download.value.path()).read_text()
        page.get_by_role('button', name='Import records').click()
        expect(page.locator('#notice')).to_contain_text('Records imported')
        expect(page.locator('#preview')).to_contain_text('MIRA@example.com')
        # Invalid file produces visible recovery feedback; existing dataset survives.
        page.locator('#file').set_input_files({'name': 'bad.csv', 'mimeType': 'text/csv', 'buffer': b'a,a\n1,2'})
        expect(page.locator('#notice')).to_contain_text('unique')
        expect(page.locator('#run')).to_be_enabled()
        page.locator('.nav[data-tab="activity"]').click()
        expect(page.locator('#run-history')).to_contain_text('completed')
        expect(page.locator('#action-history')).to_contain_text('Data review')
        expect(page.locator('#action-history')).to_contain_text('email draft')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        assert errors == []
        browser.close()
