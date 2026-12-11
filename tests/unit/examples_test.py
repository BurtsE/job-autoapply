import pathlib

import yaml

from job_autoapply import profile

EXAMPLES_DIR = pathlib.Path(__file__).resolve().parents[2] / 'examples'


def test_example_profile_loads_with_a_company_size_and_a_priority_location():
    """The example profile must stay readable by the profile loader."""
    # when
    loaded = profile.load_profile(path=EXAMPLES_DIR / 'profile.yaml')

    # then
    assert loaded.min_company_employees == 150
    assert [location.priority for location in loaded.locations].count(True) == 1


def test_example_form_answers_are_a_mapping_with_a_first_name():
    """The example form answers must parse into a dict with the basic keys."""
    # when
    answers = yaml.safe_load((EXAMPLES_DIR / 'form_answers.yaml').read_text(encoding='utf-8'))

    # then
    assert answers['first_name'] == 'Jane'


def test_example_cv_has_the_sections_the_tailor_expects():
    """The tailor and the PDF renderer need the title and these two sections."""
    # when
    lines = (EXAMPLES_DIR / 'cv.md').read_text(encoding='utf-8').splitlines()

    # then
    assert lines[0].startswith('# ')
    assert {'## Work experience', '## Skills'} <= set(lines)
