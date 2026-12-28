import html
import re

import nh3
from markdown_it import MarkdownIt
from markupsafe import Markup

from club_web.formatting import media

TAGS = {"p", "br", "strong", "em", "a", "ul", "ol", "li", "h2", "h3", "h4", "blockquote", "hr", "img"}
ATTRIBUTES = {"a": {"href"}, "img": {"src", "alt"}}
URL_SCHEMES = {"http", "https", "mailto"}
FIRST_HEADING, LAST_HEADING = 2, 4
MEDIA_PATH = re.compile(r"^/api/media/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
PARSER = MarkdownIt("commonmark", {"breaks": True, "html": False}).disable(
    ["code", "fence", "html_block", "backticks", "html_inline"]
)


def heading_tag(tag):
    return "h" + str(min(max(int(tag[1]), FIRST_HEADING), LAST_HEADING))


def own_image(token):
    source = media(token.attrGet("src") or "")
    if not MEDIA_PATH.fullmatch(source):
        return False
    token.attrSet("src", source)
    return True


def adjust(tokens):
    for token in tokens:
        if token.type in ("heading_open", "heading_close"):
            token.tag = heading_tag(token.tag)
        if token.children:
            token.children = [child for child in token.children if child.type != "image" or own_image(child)]
    return tokens


def rendered(value):
    return PARSER.renderer.render(adjust(PARSER.parse(value)), PARSER.options, {})


def plain_text(value):
    return html.unescape(" ".join(nh3.clean(rendered(value), tags=set()).split())) if value else ""


def rich_text(value):
    if not value:
        return Markup("")
    return Markup(nh3.clean(rendered(value), tags=TAGS, attributes=ATTRIBUTES, url_schemes=URL_SCHEMES))
