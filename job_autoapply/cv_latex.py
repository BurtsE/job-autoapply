import collections.abc
import logging
import pathlib
import re
import shlex
import shutil
import subprocess
import tempfile

import attr
import pypdf

from . import pdf

log = logging.getLogger(__name__)

TEMPLATE_NAME = 'main.tex'
BODY_START = r'\begin{rSection}'
DOCUMENT_END = r'\end{document}'
ROLE_SEPARATOR = ' \u2014 '
DETAIL_SEPARATOR = ' \u00b7 '
SECTION_PREFIX = '## '
SUBSECTION_PREFIX = '### '
BULLET_PREFIX = '- '

LATEX_ESCAPES = {
    '\\': r'\textbackslash{}',
    '&': r'\&',
    '%': r'\%',
    '$': r'\$',
    '#': r'\#',
    '_': r'\_',
    '{': r'\{',
    '}': r'\}',
    '~': r'\textasciitilde{}',
    '^': r'\textasciicircum{}',
    '\u2013': '--',
    '\u2014': '---',
}
LATEX_ESCAPE_TABLE = str.maketrans(LATEX_ESCAPES)
URL_ESCAPE_TABLE = str.maketrans({'%': r'\%', '#': r'\#', '&': r'\&'})

TEMPLATE_LINK_PATTERN = re.compile(r'\\href\{([^{}]*)\}\{(?:\\underline\{([^{}]*)\}|([^{}]*))\}')
INLINE_PATTERN = re.compile(r'\*\*(.+?)\*\*|\[([^\]]+)\]\(([^)\s]+)\)')
SKILL_PATTERN = re.compile(r'\*\*([^*]+?):\*\*\s*(.*)')

# Sections go in this order whatever order the tailored CV has; another section goes before the skills
SECTION_RANKS = (('summary', 0), ('experience', 1), ('education', 2), ('skill', 4))
OTHER_SECTION_RANK = 3
IMPACT_PREFIX = '**Impact:**'

EMPTY_ITEM = r'\item[]\vspace{-\baselineskip}\vspace{-\parskip}'
SKILLS_TABLE_START = '\\begin{tabular}{ @{} >{\\bfseries}l @{\\hspace{4ex}} l }'
SKILLS_ROW_END = ' \\smallskip \\\\'


class LatexError(Exception):
    pass


@attr.s(kw_only=True, auto_attribs=True)
class Link:
    url: str
    underlined: bool


@attr.s(kw_only=True, auto_attribs=True)
class Subsection:
    heading: str
    detail: str = ''
    bullets: list[str] = attr.Factory(list)
    paragraphs: list[str] = attr.Factory(list)


@attr.s(kw_only=True, auto_attribs=True)
class Section:
    title: str
    bullets: list[str] = attr.Factory(list)
    paragraphs: list[str] = attr.Factory(list)
    subsections: list[Subsection] = attr.Factory(list)


class CvLatexConverter:
    """Turn the Markdown CV into the LaTeX document of the template, with the same environments."""

    def __init__(self, template: str) -> None:
        if BODY_START not in template:
            raise ValueError('the template has no section')
        self._head = template[: template.index(BODY_START)]
        self._links = self._find_links(template=template)

    def convert(
        self,
        cv_markdown: str,
        dropped_impacts: int = 0,
        dropped_bullets: int = 0,
    ) -> str:
        """Build the document; the oldest roles can lose lines so that the CV fits on one page."""
        sections = sorted(self._parse(cv_markdown=cv_markdown), key=self._section_rank)
        self._drop_impacts(sections=sections, count=dropped_impacts)
        self._drop_bullets(sections=sections, count=dropped_bullets)
        body = '\n\n'.join(self._render_section(section=section) for section in sections)
        return self._head + body + f'\n\n{DOCUMENT_END}\n'

    @staticmethod
    def _section_rank(section: Section) -> int:
        title = section.title.lower()
        return next((rank for word, rank in SECTION_RANKS if word in title), OTHER_SECTION_RANK)

    def count_impacts(self, cv_markdown: str) -> int:
        """Count the roles that have an impact line."""
        return len(self._impact_roles(sections=self._parse(cv_markdown=cv_markdown)))

    def count_removable_bullets(self, cv_markdown: str) -> int:
        """Count the bullets that can go: every role keeps one."""
        roles = self._work_roles(sections=self._parse(cv_markdown=cv_markdown))
        return sum(max(len(role.bullets) - 1, 0) for role in roles)

    @staticmethod
    def _work_roles(sections: list[Section]) -> list[Subsection]:
        """Return the jobs (not the schools), newest first as in the CV."""
        return [
            subsection
            for section in sections
            for subsection in section.subsections
            if ROLE_SEPARATOR in subsection.heading
        ]

    @staticmethod
    def _drop_bullets(sections: list[Section], count: int) -> None:
        """Remove `count` bullets, each time the last one of the role with the most; a role keeps at least one."""
        roles = CvLatexConverter._work_roles(sections=sections)
        for _ in range(count):
            # On a tie the newer role loses first: it is the one that usually has the long list
            longest = max(roles, key=lambda role: len(role.bullets))
            if len(longest.bullets) <= 1:
                return
            longest.bullets.pop()

    @staticmethod
    def _impact_roles(sections: list[Section]) -> list[Subsection]:
        """Return the roles with an impact line, newest first as in the CV."""
        return [
            subsection
            for section in sections
            for subsection in section.subsections
            if ROLE_SEPARATOR in subsection.heading
            and any(paragraph.startswith(IMPACT_PREFIX) for paragraph in subsection.paragraphs)
        ]

    def _drop_impacts(self, sections: list[Section], count: int) -> None:
        """Remove the impact line of the `count` oldest roles."""
        roles = self._impact_roles(sections=sections)
        for subsection in roles[max(len(roles) - count, 0) :]:
            subsection.paragraphs = [item for item in subsection.paragraphs if not item.startswith(IMPACT_PREFIX)]

    @staticmethod
    def _find_links(template: str) -> dict[str, Link]:
        """Collect the links of the template by their text, so a company keeps its link."""
        links: dict[str, Link] = {}
        for url, underlined_text, plain_text in TEMPLATE_LINK_PATTERN.findall(template):
            name = underlined_text or plain_text
            if name and '\\' not in name and '\\' not in url:
                links[name.lower()] = Link(url=url, underlined=bool(underlined_text))
        return links

    @staticmethod
    def _parse(cv_markdown: str) -> list[Section]:
        sections: list[Section] = []
        subsection: Subsection | None = None
        for raw_line in cv_markdown.splitlines():
            line = raw_line.strip()
            if line.startswith(SECTION_PREFIX):
                sections.append(Section(title=line[len(SECTION_PREFIX) :]))
                subsection = None
            elif not sections or not line:
                continue
            elif line.startswith(SUBSECTION_PREFIX):
                subsection = Subsection(heading=line[len(SUBSECTION_PREFIX) :])
                sections[-1].subsections.append(subsection)
            else:
                target = subsection if subsection is not None else sections[-1]
                if line.startswith(BULLET_PREFIX):
                    target.bullets.append(line[len(BULLET_PREFIX) :])
                elif isinstance(target, Subsection) and not target.detail and not target.bullets:
                    target.detail = line
                else:
                    target.paragraphs.append(line)
        return sections

    @staticmethod
    def _escape(text: str) -> str:
        return text.translate(LATEX_ESCAPE_TABLE)

    def _inline(self, text: str) -> str:
        """Write text with bold parts and links; everything else is escaped."""
        parts: list[str] = []
        position = 0
        for match in INLINE_PATTERN.finditer(text):
            parts.append(self._escape(text=text[position : match.start()]))
            bold, link_text, link_url = match.groups()
            if bold is not None:
                parts.append(self._bold(text=bold))
            else:
                url = link_url.translate(URL_ESCAPE_TABLE)
                parts.append(rf'\href{{{url}}}{{\underline{{{self._escape(text=link_text)}}}}}')
            position = match.end()
        parts.append(self._escape(text=text[position:]))
        return ''.join(parts)

    def _bold(self, text: str) -> str:
        """Put a trailing colon outside the bold part, as the template does."""
        if text.endswith(':'):
            return rf'\textbf{{{self._escape(text=text[:-1])}}}:'
        return rf'\textbf{{{self._escape(text=text)}}}'

    def _linked(self, text: str) -> str:
        """Write text as the template link of that name; an unknown name has no link."""
        link = self._links.get(text.lower())
        if link is None:
            return self._escape(text=text)
        return self._href(link=link, text=self._escape(text=text))

    @staticmethod
    def _href(link: Link, text: str) -> str:
        shown = rf'\underline{{{text}}}' if link.underlined else text
        return rf'\href{{{link.url}}}{{{shown}}}'

    def _link_known_names(self, text: str) -> str:
        """Write text with the template links of the names it mentions."""
        names = sorted(self._links, key=len, reverse=True)
        if not names:
            return self._inline(text=text)
        pattern = re.compile('(' + '|'.join(re.escape(name) for name in names) + ')', re.IGNORECASE)
        return ''.join(
            self._linked(text=part) if index % 2 else self._inline(text=part)
            for index, part in enumerate(pattern.split(text))
        )

    def _render_section(self, section: Section) -> str:
        lines = [rf'\begin{{rSection}}{{{self._escape(text=section.title)}}}', '']
        if section.subsections:
            lines += ['\n\n'.join(self._render_subsection(subsection=item) for item in section.subsections)]
        lines += [self._inline(text=paragraph) for paragraph in section.paragraphs]
        if section.bullets:
            lines += self._render_bullets(bullets=section.bullets)
        lines += ['', r'\end{rSection}']
        return '\n'.join(lines)

    def _render_bullets(self, bullets: list[str]) -> list[str]:
        skills = [SKILL_PATTERN.fullmatch(bullet) for bullet in bullets]
        if all(skills):
            return self._render_skills(skills=[match.groups() for match in skills])
        return [r'\begin{itemize}', *(rf'\item {self._inline(text=bullet)}' for bullet in bullets), r'\end{itemize}']

    def _render_skills(self, skills: list[tuple[str, str]]) -> list[str]:
        rows = [f'{self._escape(text=name)} & {self._inline(text=value)}' for name, value in skills]
        body = [row + SKILLS_ROW_END for row in rows[:-1]] + rows[-1:]
        return ['', SKILLS_TABLE_START, *body, r'\end{tabular}']

    def _render_subsection(self, subsection: Subsection) -> str:
        name, separator, role = subsection.heading.partition(ROLE_SEPARATOR)
        dates, _, extra = subsection.detail.partition(DETAIL_SEPARATOR)
        if separator:
            arguments = [self._linked(text=name), self._inline(text=dates), self._inline(text=role), self._inline(text=extra)]
            content = self._render_work_content(subsection=subsection)
        else:
            arguments = [self._linked(text=name), self._inline(text=dates), self._linked(text=extra), self._education_note(subsection=subsection)]
            content = self._render_bullet_items(bullets=subsection.bullets)
        lines = [r'\begin{rSubsection}' + ''.join(f'{{{argument}}}' for argument in arguments), *content]
        return '\n'.join([*lines, r'\end{rSubsection}'])

    def _render_bullet_items(self, bullets: list[str]) -> list[str]:
        """An empty list is a LaTeX error, so no bullets give one item that takes no space."""
        if not bullets:
            return [EMPTY_ITEM]
        return [rf'\item {self._inline(text=bullet)}' for bullet in bullets]

    def _render_work_content(self, subsection: Subsection) -> list[str]:
        if not subsection.bullets and subsection.paragraphs:
            return [r'\item[]', *(self._inline(text=paragraph) for paragraph in subsection.paragraphs)]
        lines = self._render_bullet_items(bullets=subsection.bullets)
        if subsection.paragraphs:
            lines.append('')
        lines += [self._inline(text=paragraph) for paragraph in subsection.paragraphs]
        return lines

    def _education_note(self, subsection: Subsection) -> str:
        if not subsection.paragraphs:
            return ''
        text = ' '.join(self._link_known_names(text=paragraph) for paragraph in subsection.paragraphs)
        return f'\n\\\\{text}\n'


def count_pdf_pages(path: pathlib.Path) -> int | None:
    """Count the pages of a PDF; None (accept) if the file cannot be read."""
    try:
        return len(pypdf.PdfReader(path).pages)
    except (pypdf.errors.PyPdfError, OSError) as error:
        log.warning("cannot count pdf pages error=%s", type(error).__name__)
        return None


class LatexCvRenderer:
    """Print CVs with LaTeX in the layout of the user's template; on any failure use the fallback renderer."""

    def __init__(
        self,
        template_dir: pathlib.Path,
        command: str,
        timeout_seconds: float,
        fallback: pdf.CvRenderer,
        page_counter: collections.abc.Callable[[pathlib.Path], int | None] = count_pdf_pages,
    ) -> None:
        self._template_dir = template_dir
        self._command = shlex.split(command)
        self._timeout_seconds = timeout_seconds
        self._fallback = fallback
        self._page_counter = page_counter

    def render(self, cv_markdown: str, output_path: pathlib.Path) -> None:
        try:
            self._render_with_latex(cv_markdown=cv_markdown, output_path=output_path)
        except (OSError, ValueError, subprocess.SubprocessError, LatexError) as error:
            log.warning("latex render failed, using the browser error=%s", type(error).__name__)
            self._fallback.render(cv_markdown=cv_markdown, output_path=output_path)

    def _render_with_latex(self, cv_markdown: str, output_path: pathlib.Path) -> None:
        """Compile the CV; if it is longer than one page, drop bullets of the longest role, then impact lines.

        The line spacing of the template stays as it is: tighter lines make the page hard to read.
        """
        template = (self._template_dir / TEMPLATE_NAME).read_text(encoding='utf-8')
        converter = CvLatexConverter(template=template)
        impact_count = converter.count_impacts(cv_markdown=cv_markdown)
        bullet_count = converter.count_removable_bullets(cv_markdown=cv_markdown)
        attempts = [(0, dropped) for dropped in range(bullet_count + 1)]
        attempts += [(dropped, bullet_count) for dropped in range(1, impact_count + 1)]
        for dropped_impacts, dropped_bullets in attempts:
            document = converter.convert(
                cv_markdown=cv_markdown, dropped_impacts=dropped_impacts, dropped_bullets=dropped_bullets
            )
            self._compile(document=document, output_path=output_path)
            pages = self._page_counter(output_path)
            if pages is None or pages <= 1:
                return
            log.info(
                "cv is longer than one page pages=%s dropped_impacts=%s dropped_bullets=%s",
                pages,
                dropped_impacts,
                dropped_bullets,
            )
        log.warning("cv does not fit on one page after all steps")

    def _compile(self, document: str, output_path: pathlib.Path) -> None:
        with tempfile.TemporaryDirectory() as work_name:
            work_dir = pathlib.Path(work_name)
            for path in self._template_dir.iterdir():
                if path.is_file() and path.name != TEMPLATE_NAME:
                    shutil.copy(path, work_dir / path.name)
            (work_dir / TEMPLATE_NAME).write_text(document, encoding='utf-8')
            subprocess.run(
                [*self._command, TEMPLATE_NAME],
                cwd=work_dir,
                check=True,
                timeout=self._timeout_seconds,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            compiled = work_dir / pathlib.Path(TEMPLATE_NAME).with_suffix('.pdf')
            if not compiled.is_file():
                raise LatexError('no pdf')
            shutil.copy(compiled, output_path)
