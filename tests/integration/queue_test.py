import http.server
import json
import threading

import pytest
from playwright import sync_api

from job_autoapply import (
    applications, ats_forms, autofill, extension_build, form_mapper, form_reader, models, phone_link,
    phone_server, settings, submit_command,
)


def _prepare(company):
    job = models.Job(
        company=company, title='Engineer', location='Berlin', description='', external_id='1',
        source=models.SourceKind.ASHBY, apply_url=f'https://jobs.ashbyhq.com/{company}/1',
    )
    db = phone_server.open_store()
    try:
        db.add([job])
        submit_command.hand_over_job(job, db, models.SubmitMode.AUTO)
    finally:
        db.close()
    directory = applications.files_dir(job.key)
    directory.mkdir(parents=True)
    (directory / applications.COVER_LETTER_NAME).write_text('letter')
    (directory / applications.CV_PDF_NAME).write_bytes(b'%PDF')
    applications.save_form_fields(directory, [
        form_reader.FormField(field_id='f0', label='Name', kind=form_reader.FieldKind.TEXT, required=True),
    ])
    applications.save_form_plan(directory, form_mapper.FormPlan(
        actions=[form_mapper.FormAction(field_id='f0', action=form_mapper.FieldAction.FILL, value='Jane')],
        unanswerable_required=[],
    ))


@pytest.mark.chromium
def test_installed_extension_advances_only_after_confirmation(tmp_path, monkeypatch, form_server):
    monkeypatch.setattr(settings, 'DATA_DIR', tmp_path)
    monkeypatch.setattr(settings, 'DB_PATH', tmp_path / 'state.db')
    monkeypatch.setattr(settings, 'PHONE_ASSIST_SECRET', 'test-only')
    notifications = []
    service = autofill.Autofill(
        open_store=phone_server.open_store, find_job=phone_server.find_assist_job, notify=notifications.append,
    )
    handler = phone_server.make_handler(service, '/apply')
    with http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler) as server:
        base = f'http://127.0.0.1:{server.server_port}/apply'
        monkeypatch.setattr(settings, 'PHONE_ASSIST_BASE_URL', base)
        _prepare('acme')
        _prepare('globex')
        extension = tmp_path / 'extension'
        extension_build.build_extension(extension, base)
        # Use a second local HTTP server even for the redirected navigation.
        monkeypatch.setattr(ats_forms, 'autofill_url', lambda job: form_server.url(f'queue.html?job={job.company}'))
        manifest_path = extension / 'manifest.json'
        manifest = json.loads(manifest_path.read_text())
        manifest['content_scripts'][0]['matches'] = ['http://127.0.0.1/queue.html*']
        manifest_path.write_text(json.dumps(manifest))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_api.sync_playwright() as playwright:
                context = playwright.chromium.launch_persistent_context(
                    tmp_path / 'profile', channel='chromium', headless=True,
                    args=[f'--disable-extensions-except={extension}', f'--load-extension={extension}'],
                )
                page = context.new_page()
                page.set_default_timeout(10000)
                page.goto(phone_link.queue_link())
                page.locator('#start-queue').click()
                for index, company in enumerate(['acme', 'globex']):
                    page.wait_for_url(lambda url: f'queue.html?job={company}#' in url)
                    sync_api.expect(page.locator('#autoapply-banner')).to_contain_text('Solve the captcha')
                    assert page.input_value('input') == 'Jane'
                    assert len(notifications) == index
                    page.get_by_role('button', name='Submit', exact=True).click()
                page.get_by_text('Pending applications (0)').wait_for()
                assert len(notifications) == 2
                context.close()
        finally:
            server.shutdown()
