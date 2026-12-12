import json
import pathlib
import urllib.parse

from . import ats_forms, form_browser, form_mapper, form_reader, phone_link

EXTENSION_NAME = "Job autoapply autofill"
EXTENSION_VERSION = '1.1'
DEFAULT_OUT_DIR = pathlib.Path('extension')
TEMPLATES_DIR = pathlib.Path(__file__).parent / 'extension_templates'
MANIFEST_NAME = 'manifest.json'
BACKGROUND_NAME = 'background.js'
CONTENT_NAME = 'content.js'


def _match_pattern(host: str) -> str:
    return f'https://{host}/*'


def _server_match_pattern(base_url: str) -> str:
    parsed = urllib.parse.urlsplit(base_url)
    return f'{parsed.scheme}://{parsed.hostname}/*'


def build_manifest(base_url: str) -> dict:
    """Run on supported career hosts and the owner's signed dashboard."""
    form_patterns = [_match_pattern(host=host) for host in ats_forms.AUTOFILL_HOSTS]
    form_patterns.extend(_match_pattern(host=f'*{suffix}') for suffix in ats_forms.AUTOFILL_SUFFIXES)
    server = _server_match_pattern(base_url)
    dashboard = server.removesuffix('/*') + urllib.parse.urlsplit(base_url).path.rstrip('/') + '/queue/*'
    return {
        'manifest_version': 3,
        'name': EXTENSION_NAME,
        'version': EXTENSION_VERSION,
        'description': "Fills a job application form with the answers prepared on the server. The person solves the captcha and presses Submit.",
        'host_permissions': [*form_patterns, server],
        'permissions': ['storage'],
        'content_scripts': [
            {'matches': form_patterns, 'js': [CONTENT_NAME], 'run_at': 'document_idle'},
            {'matches': [dashboard], 'js': [CONTENT_NAME], 'run_at': 'document_idle'},
        ],
        'background': {'service_worker': BACKGROUND_NAME},
    }


def _fill_template(template: str, values: dict[str, str]) -> str:
    for placeholder, value in values.items():
        template = template.replace(placeholder, value)
    return template


def build_content_script() -> str:
    """Build the page script from the template, the reader of the server and its confirmation patterns."""
    action_kinds = {str(action): [str(kind) for kind in kinds] for action, kinds in form_mapper.ACTION_KINDS.items()}
    return _fill_template(
        template=(TEMPLATES_DIR / 'content.template.js').read_text(encoding='utf-8'),
        values={
            '__READER_SCRIPT__': form_reader.READ_FORM_SCRIPT,
            '__FIELD_ID_ATTRIBUTE__': json.dumps(form_reader.FIELD_ID_ATTRIBUTE),
            '__SUCCESS_TEXT_PATTERN__': json.dumps(form_browser.SUCCESS_TEXT_PATTERN),
            '__SUCCESS_URL_PATTERN__': json.dumps(form_browser.SUCCESS_URL_PATTERN),
            '__SUBMIT_BUTTON_PATTERN__': json.dumps(form_browser.SUBMIT_BUTTON_NAME.pattern),
            '__ACTION_KINDS__': json.dumps(action_kinds),
            '__OPTION_SEPARATOR__': json.dumps(form_mapper.OPTION_SEPARATOR),
            '__FRAGMENT_KEY__': json.dumps(phone_link.AUTOFILL_FRAGMENT_KEY),
        },
    )


def build_background_script(base_url: str) -> str:
    return _fill_template(
        template=(TEMPLATES_DIR / 'background.template.js').read_text(encoding='utf-8'),
        values={'__SERVER_BASE__': json.dumps(base_url.rstrip('/'))},
    )


def build_extension(out_dir: pathlib.Path, base_url: str) -> None:
    """Write the three files of the extension into the folder; the person loads the folder in the browser."""
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / MANIFEST_NAME).write_text(json.dumps(build_manifest(base_url=base_url), indent=2) + '\n', encoding='utf-8')
    (out_dir / BACKGROUND_NAME).write_text(build_background_script(base_url=base_url), encoding='utf-8')
    (out_dir / CONTENT_NAME).write_text(build_content_script(), encoding='utf-8')
