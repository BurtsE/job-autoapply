import base64

import pytest
from playwright import sync_api

from job_autoapply import extension_build

pytestmark = pytest.mark.chromium

FILL_URL = 'https://autofill.example.org/apply/token/signature/fill.json'
BANNER = '#autoapply-banner'
BANNER_TIMEOUT_MS = 15_000
CV_BYTES = b'%PDF cv bytes'
# Several checks of the page by the content script
CONFIRMATION_WAIT_MS = 1_000
CHROME_STUB = """
window.chrome = {runtime: {sendMessage: (message) => window.recordMessage(message)}};
"""


def _action(field_id: str, label: str, action: str, value: str = '') -> dict:
    return {'field_id': field_id, 'label': label, 'action': action, 'value': value}


def _payload(actions: list[dict]) -> dict:
    return {'actions': actions, 'files': {'cv': {'name': 'cv.pdf', 'base64': base64.b64encode(CV_BYTES).decode('ascii')}}}


class Extension:
    """Run the generated content script in a page, with a stub for the messages that the background script answers."""

    def __init__(self, page: sync_api.Page, payload: dict) -> None:
        self.page = page
        self.messages: list[dict] = []
        self._payload = payload
        self._content_script = extension_build.build_content_script()
        page.expose_function('recordMessage', self._answer)
        page.add_init_script(CHROME_STUB)

    def _answer(self, message: dict) -> dict:
        self.messages.append(message)
        return {'ok': True, 'data': self._payload} if message['type'] == 'fetch-fill' else {'ok': True}

    def open(self, url: str, with_fragment: bool = True) -> None:
        self._payload.setdefault('form_url', url)
        self.page.goto(f'{url}#autoapply={FILL_URL}' if with_fragment else url)
        self.inject()

    def inject(self) -> None:
        """Add the script the way the browser adds a content script after the page has loaded."""
        self.page.add_script_tag(content=self._content_script)

    def wait_for_banner_text(self, text: str) -> str:
        self.page.wait_for_function(
            '([selector, text]) => (document.querySelector(selector)?.innerText || "").includes(text)',
            arg=[BANNER, text],
            timeout=BANNER_TIMEOUT_MS,
        )
        return self.page.inner_text(BANNER)

    def message_types(self) -> list[str]:
        return [message['type'] for message in self.messages]


@pytest.fixture
def page():
    with sync_api.sync_playwright() as playwright:
        chromium = playwright.chromium.launch()
        yield chromium.new_page(viewport={'width': 1280, 'height': 1024})
        chromium.close()


def _make_extension(page: sync_api.Page, actions: list[dict]) -> Extension:
    return Extension(page=page, payload=_payload(actions=actions))


def test_signed_link_cannot_fill_a_different_job_in_the_same_tab(page, form_server):
    extension = _make_extension(page, [_action('f0', 'First Name', 'fill', 'Jane')])
    extension._payload['form_url'] = form_server.url('greenhouse_like.html?token=1')
    extension.open(form_server.url('greenhouse_like.html'))
    extension.wait_for_banner_text('different form')
    assert page.input_value('#first_name') == ''


def test_greenhouse_like_form_is_filled_and_the_banner_lists_the_required_field_left_for_the_person(page, form_server):
    """Checks every field type, labels with and without the star, the upload, and that nothing is sent."""
    # given
    extension = _make_extension(
        page,
        [
            _action('f0', 'First Name', 'fill', 'Jane'),
            _action('f2', 'email *', 'fill', 'jane@example.com'),
            _action('f4', 'Resume/CV *', 'upload_cv'),
            _action('f5', 'Cover  Letter', 'fill', 'Dear team'),
            _action('f6', 'Country', 'select', 'France'),
            _action('f7', 'Are you legally authorized to work here? *', 'select', 'No'),
            _action('f8', 'I agree to the privacy notice', 'check'),
        ],
    )

    # when
    extension.open(form_server.url('greenhouse_like.html'))
    banner = extension.wait_for_banner_text('Solve the captcha')

    # then
    values = page.evaluate(
        """() => ({
            first: document.querySelector('#first_name').value,
            last: document.querySelector('#last_name').value,
            email: document.querySelector('#email').value,
            letter: document.querySelector('#cover_letter_text').value,
            country: document.querySelector('#country').value,
            authorized: document.querySelector('input[name=authorized]:checked')?.value,
            gdpr: document.querySelector('input[name=gdpr]').checked,
            file: document.querySelector('#resume').files[0]?.name,
            fileSize: document.querySelector('#resume').files[0]?.size,
            lastOutline: document.querySelector('#last_name').style.outline,
        })"""
    )
    assert values == {
        'first': 'Jane',
        'last': '',
        'email': 'jane@example.com',
        'letter': 'Dear team',
        'country': 'fr',
        'authorized': 'no',
        'gdpr': True,
        'file': 'cv.pdf',
        'fileSize': len(CV_BYTES),
        'lastOutline': '3px solid rgb(217, 48, 37)',
    }
    assert banner.startswith('Autofill: 7 fields filled.')
    assert 'Still needed from you: Last Name *.' in banner
    assert 'Solve the captcha and press Submit.' in banner
    assert form_server.posts == []
    assert extension.message_types() == ['fetch-fill']


def test_ashby_like_form_is_filled_from_wrapping_labels_aria_labels_and_a_hidden_file_input(page, form_server):
    """Checks the other label styles and a file input that is not visible."""
    # given
    extension = _make_extension(
        page,
        [
            _action('f0', 'Full name', 'fill', 'Jane Doe'),
            _action('f1', 'Email', 'fill', 'jane@example.com'),
            _action('f2', 'Why do you want to work here?', 'fill', 'Good team'),
            _action('f3', 'Resume', 'upload_cv'),
        ],
    )

    # when
    extension.open(form_server.url('ashby_like.html'))
    banner = extension.wait_for_banner_text('Solve the captcha')

    # then
    values = page.evaluate(
        """() => ({
            name: document.querySelector('input[name=name]').value,
            email: document.querySelector('input[name=email]').value,
            why: document.querySelector('textarea[name=why]').value,
            file: document.querySelector('input[name=resume]').files[0]?.name,
        })"""
    )
    assert values == {'name': 'Jane Doe', 'email': 'jane@example.com', 'why': 'Good team', 'file': 'cv.pdf'}
    assert banner.startswith('Autofill: 4 fields filled.')
    assert 'Still needed' not in banner


def test_workable_like_form_is_filled_including_a_hidden_radio_and_a_checkbox(page, form_server):
    """Checks labels with a leading star, a radio that the page hides, and the star-less match of the same reader."""
    # given
    extension = _make_extension(
        page,
        [
            _action('f0', '*First name', 'fill', 'Jane'),
            _action('f1', '*Last name', 'fill', 'Doe'),
            _action('f2', '*Email', 'fill', 'jane@example.com'),
            _action('f4', 'Resume Choose file', 'upload_cv'),
            _action('f5', '*Github profile', 'fill', 'github.com/jane'),
            _action('f10', 'Are you eligible to work in the country you are applying?', 'select', 'YES'),
            _action('f17', 'I have read, understand and accept the content of the Privacy Notice and consent to the processing of my data as part of this application.', 'check'),
        ],
    )

    # when
    extension.open(form_server.url('workable_apply.html'))
    banner = extension.wait_for_banner_text('Solve the captcha')

    # then
    values = page.evaluate(
        """() => ({
            first: document.querySelector('#firstname').value,
            email: document.querySelector('#email').value,
            github: document.querySelector('#CA_47143').value,
            file: document.querySelector('input[type=file]').files[0]?.name,
            eligible: document.querySelector('input[name=CA_10628]:checked')?.value,
            gdpr: document.querySelector('input[name=gdpr]').checked,
        })"""
    )
    assert values == {
        'first': 'Jane',
        'email': 'jane@example.com',
        'github': 'github.com/jane',
        'file': 'cv.pdf',
        'eligible': 'true',
        'gdpr': True,
    }
    assert banner.startswith('Autofill: 7 fields filled.')
    assert form_server.posts == []


def test_location_combobox_is_typed_into_and_the_matching_option_is_clicked(page, form_server):
    """Checks a search box: the city is typed, the options come later, and the one with the country is chosen."""
    # given
    extension = _make_extension(
        page,
        [
            _action('f0', 'Name', 'fill', 'Jane Doe'),
            _action('f3', 'Location', 'fill', 'Berlin, Germany'),
        ],
    )

    # when
    extension.open(form_server.url('ashby_location_combobox.html'))
    banner = extension.wait_for_banner_text('Solve the captcha')

    # then
    location = page.evaluate("() => document.querySelector('input[role=combobox]').value")
    assert location == 'Berlin, Germany'
    assert banner.startswith('Autofill: 2 fields filled.')


def test_combobox_with_no_matching_option_is_left_alone_and_not_counted(page, form_server):
    """Checks that a field that cannot be filled stays empty and the form goes on."""
    # given
    extension = _make_extension(
        page,
        [
            _action('f0', 'Name', 'fill', 'Jane Doe'),
            _action('f3', 'Location', 'fill', 'Atlantis'),
        ],
    )

    # when
    extension.open(form_server.url('ashby_location_combobox.html'))
    banner = extension.wait_for_banner_text('Solve the captcha')

    # then
    assert page.evaluate("() => document.querySelector('input[role=combobox]').value") == 'atlantis'
    assert banner.startswith('Autofill: 1 fields filled.')


def test_action_with_a_kind_the_field_does_not_allow_is_left_alone(page, form_server):
    """Checks that a select action never goes into a text field, even when the label matches."""
    # given
    extension = _make_extension(page, [_action('f3', 'Phone', 'select', '123')])

    # when
    extension.open(form_server.url('greenhouse_like.html'))
    banner = extension.wait_for_banner_text('Solve the captcha')

    # then
    assert page.evaluate("() => document.querySelector('#phone').value") == ''
    assert banner.startswith('Autofill: 0 fields filled.')


def test_changed_label_still_matches_by_the_same_field_id_but_not_by_another_id(page, form_server):
    """Checks the fallback: a loosely equal label with the same field id matches, an unrelated one does not."""
    # given
    extension = _make_extension(
        page,
        [
            _action('f2', 'Email address', 'fill', 'jane@example.com'),
            _action('f1', 'Email address', 'fill', 'wrong@example.com'),
        ],
    )

    # when
    extension.open(form_server.url('greenhouse_like.html'))
    extension.wait_for_banner_text('Solve the captcha')

    # then
    values = page.evaluate("() => [document.querySelector('#email').value, document.querySelector('#last_name').value]")
    assert values == ['jane@example.com', '']


def test_two_fields_with_the_same_label_get_the_file_in_the_one_with_the_planned_field_id(page, form_server):
    """Checks that the CV goes to the planned upload and not to the first field with the same label."""
    # given
    extension = _make_extension(page, [_action('f1', 'Choose file', 'upload_cv')])

    # when
    extension.open(form_server.url('two_file_fields_same_label.html'))
    extension.wait_for_banner_text('Solve the captcha')

    # then
    names = page.evaluate("() => [...document.querySelectorAll('input[type=file]')].map((input) => input.files[0]?.name || '')")
    assert names == ['', 'cv.pdf']


def test_nothing_happens_without_the_fragment(page, form_server):
    """Checks that the script does nothing on a page that was not opened from an autofill link."""
    # given
    extension = _make_extension(page, [_action('f0', 'First Name', 'fill', 'Jane')])

    # when
    extension.open(form_server.url('greenhouse_like.html'), with_fragment=False)

    # then
    assert page.locator(BANNER).count() == 0
    assert extension.messages == []
    assert page.evaluate("() => document.querySelector('#first_name').value") == ''


def test_confirmation_after_the_person_presses_submit_sends_one_sent_message(page, form_server):
    """Checks the success text of the server: the message goes out once, after the click, and the banner changes."""
    # given
    extension = _make_extension(
        page,
        [
            _action('f0', 'Email', 'fill', 'jane@example.com'),
            _action('f1', 'Resume', 'upload_cv'),
        ],
    )
    extension.open(form_server.url('workable_success_in_page.html'))
    extension.wait_for_banner_text('Solve the captcha')
    assert extension.message_types() == ['fetch-fill']

    # when
    page.get_by_role('button', name='Submit application').click()
    banner = extension.wait_for_banner_text('Recorded as sent')

    # then
    assert banner == 'Recorded as sent'
    assert extension.messages[1:] == [{'type': 'sent', 'url': FILL_URL}]
    assert page.locator(BANNER).get_by_role('button').is_visible() is False


def test_confirmation_in_a_new_page_after_a_full_load_sends_one_sent_message(page, form_server):
    """Checks a form that sends with a page load: the new page is a confirmation of the click made before it."""
    # given
    extension = _make_extension(page, [_action('f0', 'First Name', 'fill', 'Jane')])
    extension.open(form_server.url('greenhouse_like.html'))
    extension.wait_for_banner_text('Solve the captcha')
    page.evaluate("() => document.querySelectorAll('[required]').forEach((element) => element.removeAttribute('required'))")

    # when
    with page.expect_navigation():
        page.get_by_role('button', name='Submit Application').click()
    extension.inject()
    extension.wait_for_banner_text('Recorded as sent')

    # then
    assert len(form_server.posts) == 1
    assert extension.messages[1:] == [{'type': 'sent', 'url': FILL_URL}]


def test_click_on_an_answer_button_with_no_type_does_not_count_as_submit(page, form_server):
    """Checks that a Yes button, a submit button by HTML default, does not make later thank-you text a confirmation."""
    # given
    extension = _make_extension(page, [_action('f0', 'Name', 'fill', 'Jane')])
    extension.open(form_server.url('ashby_yes_no_buttons.html'))
    extension.wait_for_banner_text('Solve the captcha')

    # when
    page.get_by_role('button', name='Yes').first.click()
    page.evaluate("() => document.body.insertAdjacentText('beforeend', 'Thank you for your interest')")
    page.wait_for_timeout(CONFIRMATION_WAIT_MS)

    # then
    assert extension.message_types() == ['fetch-fill']


def test_same_page_loaded_again_after_a_submit_click_is_not_a_confirmation(page, form_server):
    """Checks that a reload of the form after a refused send fills the form again and records nothing."""
    # given
    extension = _make_extension(page, [_action('f0', 'First Name', 'fill', 'Jane')])
    extension.open(form_server.url('greenhouse_like.html'))
    extension.wait_for_banner_text('Solve the captcha')
    page.get_by_role('button', name='Submit Application').click()

    # when
    page.reload()
    page.evaluate("() => document.body.insertAdjacentText('beforeend', 'Thank you for your interest')")
    extension.inject()
    extension.wait_for_banner_text('Solve the captcha')

    # then
    assert form_server.posts == []
    assert extension.message_types() == ['fetch-fill', 'fetch-fill']


def test_i_sent_it_button_records_once_even_when_pressed_twice(page, form_server):
    """Checks the manual way: the button reports the sent form, and a second press adds nothing."""
    # given
    extension = _make_extension(page, [_action('f0', 'First Name', 'fill', 'Jane')])
    extension.open(form_server.url('greenhouse_like.html'))
    extension.wait_for_banner_text('Solve the captcha')

    # when
    page.locator(BANNER).get_by_role('button', name='I sent it').dblclick()
    extension.wait_for_banner_text('Recorded as sent')

    # then
    assert extension.messages[1:] == [{'type': 'sent', 'url': FILL_URL}]
    assert form_server.posts == []


def test_background_script_fetches_and_posts_only_for_the_configured_host(page):
    """Checks the host check, the fetch of the answers and that a sent report is posted to the matching sent address."""
    # given
    server_url = 'https://autofill.example.org/apply'
    page.goto('about:blank')
    page.evaluate(
        """() => {
            window.calls = [];
            window.chrome = {runtime: {onMessage: {addListener: (listener) => { window.listener = listener; }}}};
            window.fetch = async (url, options) => {
                window.calls.push([url, options.method || 'GET']);
                return {ok: true, status: 200, json: async () => ({company: 'Globex'})};
            };
        }"""
    )
    page.add_script_tag(content=extension_build.build_background_script(base_url=server_url))
    ask = '(message) => new Promise((resolve) => window.listener(message, {}, resolve))'

    # when
    fetched = page.evaluate(ask, {'type': 'fetch-fill', 'url': f'{server_url}/t/s/fill.json'})
    sent = page.evaluate(ask, {'type': 'sent', 'url': f'{server_url}/t/s/fill.json'})
    foreign = page.evaluate(ask, {'type': 'fetch-fill', 'url': 'https://other.example.com/apply/t/s/fill.json'})
    wrong_path = page.evaluate(ask, {'type': 'fetch-fill', 'url': f'{server_url}/t/s/other'})

    # then
    assert fetched == {'ok': True, 'data': {'company': 'Globex'}}
    assert sent == {'ok': True, 'error': ''}
    assert (foreign['ok'], wrong_path['ok']) == (False, False)
    assert page.evaluate('() => window.calls') == [
        [f'{server_url}/t/s/fill.json', 'GET'],
        [f'{server_url}/t/s/sent', 'POST'],
    ]

