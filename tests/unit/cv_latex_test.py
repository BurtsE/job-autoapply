import logging
import pathlib

import pypdf
import pytest

from job_autoapply import cv_latex

LATEX_DIR = pathlib.Path(__file__).parent.parent / 'data' / 'latex'


@pytest.fixture
def converted() -> str:
    template = (LATEX_DIR / 'main.tex').read_text(encoding='utf-8')
    cv_markdown = (LATEX_DIR / 'cv.md').read_text(encoding='utf-8')
    return cv_latex.CvLatexConverter(template=template).convert(cv_markdown=cv_markdown)


class FakeFallback:
    def __init__(self) -> None:
        self.calls: list[pathlib.Path] = []

    def render(self, cv_markdown: str, output_path: pathlib.Path) -> None:
        self.calls.append(output_path)
        output_path.write_bytes(b'fallback')


@pytest.fixture
def fallback() -> FakeFallback:
    return FakeFallback()


@pytest.fixture
def make_renderer(fallback):
    def _make_renderer(
        command: str, template_dir: pathlib.Path = LATEX_DIR, timeout_seconds: float = 10
    ) -> cv_latex.LatexCvRenderer:
        return cv_latex.LatexCvRenderer(
            template_dir=template_dir, command=command, timeout_seconds=timeout_seconds, fallback=fallback
        )

    return _make_renderer


def test_preamble_and_header_come_from_the_template_and_old_body_is_dropped(converted):
    """Checks that the name, the address lines and the packages stay, and the old sections do not."""
    # then
    assert converted.startswith('\\documentclass{resume}')
    assert '\\name{Jane Doe}' in converted
    assert '\\address{\\href{mailto:jane@example.com}{\\underline{jane@example.com}}' in converted
    assert 'Old summary' not in converted
    assert converted.endswith('\\end{document}\n')


def test_sections_use_the_section_environment_and_the_summary_is_a_paragraph(converted):
    """Checks the section titles and that plain text sits directly in the section."""
    # then
    assert '\\begin{rSection}{Summary}\n\nEngineer with 5+ years of experience in R\\&D, 100\\% remote.\n' in converted
    assert '\\begin{rSection}{Work experience}' in converted
    assert converted.count('\\begin{rSection}') == converted.count('\\end{rSection}') == 4


def test_role_has_four_arguments_with_company_link_dates_and_stack(converted):
    """Checks the work layout: linked company, dates with a double dash, role, stack."""
    # then
    assert (
        '\\begin{rSubsection}{\\href{https://acme.example/careers}{\\underline{Acme}}}'
        '{01/2020 -- Present}{Senior Engineer}{Python, C++}'
    ) in converted


def test_company_without_a_link_in_the_template_is_plain_text(converted):
    """Checks that an unknown company gets no link and still compiles."""
    # then
    assert '\\begin{rSubsection}{Unknown Corp}{2018 -- 2019}{Engineer}{Go}' in converted


def test_bullets_are_items_and_inline_markup_is_converted(converted):
    """Checks items, bold text and links, with special characters escaped."""
    # then
    assert '\\item Built a service for 50\\% of users (A\\_B tests, \\$5 budget).' in converted
    assert '\\item Wrote the \\textbf{fast} parser, see \\href{https://docs.example/a_b\\#x}{\\underline{docs}}.' in converted


def test_impact_paragraph_follows_the_items_with_the_colon_outside_the_bold_text(converted):
    """Checks the impact line as the template writes it."""
    # then
    assert '\n\n\\textbf{Impact}: Cut costs by 30\\% \\& improved speed.\n\\end{rSubsection}' in converted


def test_role_without_bullets_gets_an_empty_item_so_the_list_is_valid(converted):
    """Checks that an empty list, which is a LaTeX error, is avoided."""
    # then
    assert f'{{Perl}}\n{cv_latex.EMPTY_ITEM}\n\\end{{rSubsection}}' in converted


def test_education_uses_the_degree_link_and_a_note_with_known_links(converted):
    """Checks the education layout: the degree link comes from the template, the note links known names."""
    # then
    assert (
        '\\begin{rSubsection}{Old University (Master\'s Degree)}{2015 -- 2019}'
        '{\\href{https://dept.example/}{\\underline{CS, Computer Science}}}'
        '{\n\\\\Completed \\href{https://school.example/}{Example School} courses: Go, C\\#\n}'
    ) in converted
    assert '{2011 -- 2015}{Design}{}' in converted


def test_skills_are_a_two_column_table_with_escaped_text(converted):
    """Checks the skills layout and the escaping of every special character."""
    # then
    assert (
        '\\begin{tabular}{ @{} >{\\bfseries}l @{\\hspace{4ex}} l }\n'
        'Languages & Python, C++ \\smallskip \\\\\n'
        'Tools \\& Frameworks & Docker, a\\_b \\{x\\} \\textasciitilde{} \\textasciicircum{} \\textbackslash{} \\#\n'
        '\\end{tabular}'
    ) in converted


def test_sections_follow_summary_experience_education_and_skills_whatever_the_order_of_the_cv():
    """Checks the fixed order, because the tailored CV sometimes puts the skills before the education."""
    # given
    template = (LATEX_DIR / 'main.tex').read_text(encoding='utf-8')
    cv_markdown = (
        "## Skills\n\n- **Languages:** Python\n\n## Projects\n\nA project.\n\n## Education\n\n"
        "### Old University (Master's Degree)\n\n2019 – 2021\n\n## Work experience\n\n"
        "### Acme — Engineer\n\n2021 – Present · Python\n\n- Did things.\n\n## Summary\n\nShort summary.\n"
    )

    # when
    document = cv_latex.CvLatexConverter(template=template).convert(cv_markdown=cv_markdown)

    # then
    positions = [document.index(text) for text in ('Short summary', 'Acme', 'Old University', 'A project', 'Languages')]
    assert positions == sorted(positions)


def test_template_without_a_section_is_rejected():
    """Checks that a broken template fails clearly, so the renderer can fall back."""
    # when / then
    with pytest.raises(ValueError):
        cv_latex.CvLatexConverter(template='\\documentclass{resume}')


def test_pdf_made_by_the_command_is_copied_to_the_output(make_renderer, fallback, tmp_path):
    """Checks the happy path with a fake compiler that writes the pdf next to the source."""
    # given
    renderer = make_renderer(command="sh -c 'cat main.tex > main.pdf'")

    # when
    renderer.render(cv_markdown='## Summary\n\nHello', output_path=tmp_path / 'cv.pdf')

    # then
    assert fallback.calls == []
    assert '\\begin{rSection}{Summary}' in (tmp_path / 'cv.pdf').read_text(encoding='utf-8')


def test_copy_of_the_class_file_is_next_to_the_source(make_renderer, fallback, tmp_path):
    """Checks that the compiler finds the class file in its working folder."""
    # given
    renderer = make_renderer(command="sh -c 'cp resume.cls main.pdf'")

    # when
    renderer.render(cv_markdown='## Summary\n\nHello', output_path=tmp_path / 'cv.pdf')

    # then
    assert fallback.calls == []
    assert (tmp_path / 'cv.pdf').read_text(encoding='utf-8').startswith('\\ProvidesClass{resume}')


@pytest.mark.parametrize(
    'command',
    ['no-such-latex-command', 'false', "sh -c 'exit 0'", "sh -c 'sleep 5'"],
    ids=['missing command', 'compile error', 'no pdf made', 'timeout'],
)
def test_fallback_renders_when_latex_fails(make_renderer, fallback, tmp_path, command, caplog):
    """Checks that any LaTeX failure gives a browser PDF, and the warning holds only the error class."""
    # given
    renderer = make_renderer(command=command, timeout_seconds=0.3)

    # when
    with caplog.at_level(logging.WARNING):
        renderer.render(cv_markdown='## Summary\n\nHello', output_path=tmp_path / 'cv.pdf')

    # then
    assert fallback.calls == [tmp_path / 'cv.pdf']
    assert (tmp_path / 'cv.pdf').read_bytes() == b'fallback'
    assert [record.levelno for record in caplog.records] == [logging.WARNING]
    assert command not in caplog.text


def test_fallback_renders_when_the_template_is_missing(make_renderer, fallback, tmp_path):
    """Checks that a missing template folder does not fail the run."""
    # given
    renderer = make_renderer(command='false', template_dir=tmp_path / 'missing')

    # when
    renderer.render(cv_markdown='## Summary\n\nHello', output_path=tmp_path / 'cv.pdf')

    # then
    assert fallback.calls == [tmp_path / 'cv.pdf']


TWO_IMPACTS_CV = """## Work experience

### Newer Co — Engineer
2022 – Present · Go

- Did new things.

**Impact:** Newer impact.

### Older Co — Engineer
2018 – 2021 · Go

- Did old things.

**Impact:** Older impact.
"""


@pytest.fixture
def make_page_renderer(fallback):
    """Build a renderer whose fake compiler copies the source, and whose page counter reads that source."""

    def _make_page_renderer(count_pages) -> cv_latex.LatexCvRenderer:
        return cv_latex.LatexCvRenderer(
            template_dir=LATEX_DIR,
            command="sh -c 'cp main.tex main.pdf'",
            timeout_seconds=10,
            fallback=fallback,
            page_counter=lambda path: count_pages(path.read_text(encoding='utf-8')),
        )

    return _make_page_renderer


def test_cv_that_fits_on_one_page_is_compiled_once_with_the_template_stretch(make_page_renderer, tmp_path):
    """Checks that a short CV is left as it is."""
    # given
    compiled_sources = []

    def count_pages(source: str) -> int:
        compiled_sources.append(source)
        return 1

    # when
    make_page_renderer(count_pages).render(cv_markdown=TWO_IMPACTS_CV, output_path=tmp_path / 'cv.pdf')

    # then
    assert len(compiled_sources) == 1
    assert '\\setstretch{0.88}' in compiled_sources[0]


def test_cv_of_two_pages_keeps_the_line_spacing_of_the_template(make_page_renderer, tmp_path):
    """Checks that the lines are never packed tighter, because such a page is hard to read."""
    # given
    compiled_sources = []

    def count_pages(source: str) -> int:
        compiled_sources.append(source)
        return 2

    # when
    make_page_renderer(count_pages).render(cv_markdown=TWO_IMPACTS_CV, output_path=tmp_path / 'cv.pdf')

    # then
    assert len(compiled_sources) > 1
    assert all('\\setstretch{0.88}' in source for source in compiled_sources)


def test_oldest_impact_lines_are_dropped_one_by_one_when_no_bullet_can_go(make_page_renderer, tmp_path):
    """Checks that the oldest role loses its impact line first, and the roles themselves stay."""
    # given
    def count_pages(source: str) -> int:
        return 1 if 'Older impact' not in source else 2

    # when
    make_page_renderer(count_pages).render(cv_markdown=TWO_IMPACTS_CV, output_path=tmp_path / 'cv.pdf')

    # then
    output = (tmp_path / 'cv.pdf').read_text(encoding='utf-8')
    assert 'Newer impact' in output
    assert 'Older impact' not in output
    assert 'Older Co' in output and 'Did old things' in output


def test_cv_that_never_fits_keeps_all_roles_and_is_not_a_failure(make_page_renderer, fallback, tmp_path):
    """Checks that the last attempt is kept, without any role dropped, and the browser fallback is not used."""
    # when
    make_page_renderer(lambda source: 2).render(cv_markdown=TWO_IMPACTS_CV, output_path=tmp_path / 'cv.pdf')

    # then
    output = (tmp_path / 'cv.pdf').read_text(encoding='utf-8')
    assert fallback.calls == []
    assert 'Impact' not in output
    assert 'Newer Co' in output and 'Older Co' in output


def test_cv_with_an_unknown_page_count_is_compiled_once(make_page_renderer, tmp_path):
    """Checks that a missing page counter does not trigger useless recompiles."""
    # given
    calls = []

    def count_pages(source: str) -> None:
        calls.append(source)

    # when
    make_page_renderer(count_pages).render(cv_markdown=TWO_IMPACTS_CV, output_path=tmp_path / 'cv.pdf')

    # then
    assert len(calls) == 1


def write_compressed_pdf(path: pathlib.Path, pages: int) -> None:
    writer = pypdf.PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=200)
    writer.compress_identical_objects()
    with path.open('wb') as file:
        writer.write(file)


def test_pages_of_a_pdf_with_compressed_objects_are_counted(tmp_path):
    """Checks the page counter on a compressed PDF like tectonic writes, where a raw scan finds nothing."""
    # given
    path = tmp_path / 'two.pdf'
    write_compressed_pdf(path=path, pages=2)

    # when / then
    assert cv_latex.count_pdf_pages(path=path) == 2


def test_broken_pdf_has_an_unknown_page_count_and_a_warning(tmp_path, caplog):
    """Checks that an unreadable file is accepted, not a crash, and that the error class is logged."""
    # given
    path = tmp_path / 'broken.pdf'
    path.write_bytes(b'not a pdf at all')

    # when
    with caplog.at_level(logging.WARNING):
        pages = cv_latex.count_pdf_pages(path=path)

    # then
    assert pages is None
    assert 'cannot count pdf pages' in caplog.text


THREE_ROLES_CV = """## Work experience

### Newest Co — Engineer
2022 – Present · Go

- New one.
- New two.

**Impact:** New impact.

### Middle Co — Engineer
2020 – 2022 · Go

- Mid one.
- Mid two.
- Mid three.

**Impact:** Mid impact.

### Oldest Co — Engineer
2018 – 2020 · Go

- Old one.
- Old two.
- Old three.

**Impact:** Old impact.

## Education

### Some University
2010 – 2014 · BSc

- Edu one.
- Edu two.
"""


def test_bullets_of_the_longest_role_are_removed_first_and_the_newer_role_loses_first_on_a_tie(make_page_renderer, tmp_path):
    """Checks that the long list loses its last bullets before any impact line, and education is never cut."""
    # given
    sources = []

    def count_pages(source: str) -> int:
        sources.append(source)
        return 1 if 'Old three.' not in source else 2

    # when
    make_page_renderer(count_pages).render(cv_markdown=THREE_ROLES_CV, output_path=tmp_path / 'cv.pdf')

    # then
    output = (tmp_path / 'cv.pdf').read_text(encoding='utf-8')
    assert 'Mid three.' not in output and 'Old three.' not in output
    assert 'New two.' in output and 'Mid two.' in output and 'Old two.' in output
    assert 'New impact' in output and 'Mid impact' in output and 'Old impact' in output
    assert 'Edu one.' in output and 'Edu two.' in output
    first_bullet_cut = next(source for source in sources if 'Mid three.' not in source)
    assert 'Old three.' in first_bullet_cut


def test_impact_lines_go_only_after_every_role_is_down_to_one_bullet(make_page_renderer, tmp_path):
    """Checks that the impact lines of older roles are kept while a role still has bullets to lose."""
    # given
    sources = []

    def count_pages(source: str) -> int:
        sources.append(source)
        return 1 if 'Old impact' not in source else 2

    # when
    make_page_renderer(count_pages).render(cv_markdown=THREE_ROLES_CV, output_path=tmp_path / 'cv.pdf')

    # then
    first_impact_cut = next(source for source in sources if 'Old impact' not in source)
    assert 'New two.' not in first_impact_cut and 'Mid two.' not in first_impact_cut and 'Old two.' not in first_impact_cut
    assert 'Mid impact' in first_impact_cut


def test_cv_that_never_fits_keeps_one_bullet_per_role_and_warns(make_page_renderer, tmp_path, caplog):
    """Checks that the removal stops at one bullet per role and that the failure to fit is only a warning."""
    # when
    with caplog.at_level(logging.WARNING):
        make_page_renderer(lambda source: 2).render(cv_markdown=THREE_ROLES_CV, output_path=tmp_path / 'cv.pdf')

    # then
    output = (tmp_path / 'cv.pdf').read_text(encoding='utf-8')
    for kept in ('New one.', 'Mid one.', 'Old one.', 'Edu two.'):
        assert kept in output
    assert 'New two.' not in output and 'Mid two.' not in output
    assert 'does not fit on one page' in caplog.text
