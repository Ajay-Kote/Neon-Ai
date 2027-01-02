"""Extract bounded plain text without rendering or executing a web document."""
from html.parser import HTMLParser

from .contracts import MAX_EXCERPT, MAX_EXCERPTS, MAX_TITLE, ResearchError, clean_text

_BLOCK = frozenset("address article aside blockquote br dd div dl dt figcaption figure footer h1 h2 h3 h4 h5 h6 header hr li main nav p pre section table td th tr ul ol".split())
_SKIP = frozenset("script style noscript template iframe svg math canvas form select textarea button object audio video".split())
_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())


class Document(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.parts = []
        self.title_parts = []
        self.excerpts = []
        self.truncated = False

    def flush(self):
        value = clean_text("".join(self.parts))
        self.parts.clear()
        if not value:
            return
        if len(self.excerpts) >= MAX_EXCERPTS:
            self.truncated = True
            return
        if len(value) > MAX_EXCERPT:
            self.truncated = True
        self.excerpts.append(value[:MAX_EXCERPT].rstrip())

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        style = "".join((values.get("style") or "").lower().split())
        hidden = (tag in _SKIP or "hidden" in values or
                  (values.get("aria-hidden") or "").lower() == "true" or
                  "display:none" in style or "visibility:hidden" in style)
        if tag in _BLOCK:
            self.flush()
        if tag not in _VOID:
            if len(self.stack) >= 256:
                raise ResearchError("limit")
            self.stack.append((tag, hidden))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in _BLOCK:
            self.flush()
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if any(hidden for _, hidden in self.stack):
            return
        tags = [tag for tag, _ in self.stack]
        if "title" in tags:
            self.title_parts.append(data)
        elif "head" not in tags:
            self.parts.append(data)


def extract(content: str, html: bool):
    parser = Document()
    if html:
        parser.feed(content)
        parser.close()
        parser.flush()
    else:
        for line in content.splitlines():
            parser.parts.append(line)
            parser.flush()
    title = clean_text(" ".join(parser.title_parts))
    return title[:MAX_TITLE].rstrip(), tuple(parser.excerpts), parser.truncated or len(title) > MAX_TITLE
