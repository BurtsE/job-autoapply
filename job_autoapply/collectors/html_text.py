import html
import html.parser

BLOCK_TAGS = frozenset({'p', 'br', 'li', 'div', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'ul', 'ol'})


class _TextExtractor(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in BLOCK_TAGS:
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in BLOCK_TAGS:
            self.parts.append('\n')

    def handle_data(self, data):
        self.parts.append(data)


def html_to_text(escaped_html: str) -> str:
    """Turn HTML-escaped HTML into plain text with line breaks at block tags."""
    extractor = _TextExtractor()
    extractor.feed(html.unescape(escaped_html))
    extractor.close()
    lines = (line.strip() for line in ''.join(extractor.parts).splitlines())
    return '\n'.join(line for line in lines if line)
