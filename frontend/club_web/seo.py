from club_web import features
from club_web.formatting import address, date, media, program_start, safe_url

SITE_NAME = "Клуб выпускников факультета права НИУ ВШЭ"
PODCAST_NAME = "подкасты клуба и факультета"
PROGRAM_SUFFIX = "программа клуба выпускников факультета права НИУ ВШЭ"
MERCH_SUFFIX = "мерч клуба выпускников факультета права НИУ ВШЭ"
SEPARATOR = " - "
DESCRIPTION_LIMIT = 160
INDEX = "index,follow"
HIDDEN = "noindex,nofollow"
JOIN_PATH = "/join"
EMPTY_LIST = "noindex,follow"
SHARE_IMAGE = {"path": "/og-card.png", "width": 1200, "height": 630}
FACULTY_ORIGIN = "faculty"
HIDDEN_PREFIXES = (
    "/lk",
    "/admin",
    "/cart",
    "/reset",
    "/confirm",
    "/forgot",
    "/saved",
    "/search",
    "/pay/",
    "/support/consent",
    "/give/thanks",
    "/tg",
)
LIST_PATHS = ("/portfolio", "/news", "/merch", "/events", "/podcasts")
PAGES = {
    "/": (
        SITE_NAME,
        "Сообщество выпускников факультета права НИУ ВШЭ. Встречи, образовательные интенсивы, подкасты и новости факультета.",
    ),
    "/portfolio": (
        "Образовательные интенсивы для юристов" + SEPARATOR + SITE_NAME,
        "Образовательные интенсивы для юристов от клуба выпускников факультета права НИУ ВШЭ. "
        "Даты потоков, стоимость и заявка на участие.",
    ),
    "/events": (
        "События клуба" + SEPARATOR + SITE_NAME,
        "Встречи и лекции клуба выпускников факультета права НИУ ВШЭ. "
        "Афиша, запись на события и добавление в календарь.",
    ),
    "/news": ("Новости" + SEPARATOR + SITE_NAME, "Новости клуба выпускников и факультета права НИУ ВШЭ."),
    "/podcasts": (
        "Подкасты клуба и факультета" + SEPARATOR + SITE_NAME,
        "Подкасты клуба выпускников и факультета права НИУ ВШЭ.",
    ),
    "/merch": (
        "Мерч клуба" + SEPARATOR + SITE_NAME,
        "Одежда и аксессуары с символикой клуба выпускников факультета права НИУ ВШЭ. Каталог и оформление заявки.",
    ),
    "/give": (
        "Внести вклад в развитие факультета" + SEPARATOR + SITE_NAME,
        "Добровольные пожертвования на проекты факультета права НИУ ВШЭ - "
        "встречи выпускников, наставничество для студентов и образовательные программы.",
    ),
    "/join": (
        "Вступить в клуб выпускников факультета права НИУ ВШЭ",
        "Заявка на вступление в клуб, проверка статуса выпускника и доступ в личный кабинет.",
    ),
    "/support": (
        "Поддержка и частые вопросы" + SEPARATOR + SITE_NAME,
        "Ответы на частые вопросы о клубе выпускников факультета права НИУ ВШЭ и форма обращения в поддержку.",
    ),
    "/documents": (
        "Документы" + SEPARATOR + SITE_NAME,
        "Политика обработки персональных данных, согласия, оферта о пожертвовании и договор об образовании.",
    ),
    "/requisites": (
        "Реквизиты" + SEPARATOR + SITE_NAME,
        "ОГРН, ИНН, КПП и адрес АНО «Клуб выпускников факультета Права НИУ ВШЭ».",
    ),
    "/terms": (
        "Пользовательское соглашение" + SEPARATOR + SITE_NAME,
        "Условия использования сайта и сервисов клуба выпускников факультета права НИУ ВШЭ.",
    ),
    "/consent": (
        "Согласие на обработку персональных данных" + SEPARATOR + SITE_NAME,
        "Условия согласия на обработку персональных данных участников клуба выпускников факультета права НИУ ВШЭ.",
    ),
}


def heading(title):
    return (title or "").rstrip(" .")


def brief(*parts):
    text = " ".join(" ".join(str(part).split()) for part in parts if part)
    if len(text) <= DESCRIPTION_LIMIT:
        return text
    return text[: DESCRIPTION_LIMIT + 1].rsplit(" ", 1)[0].rstrip(".,;:")


def sentence(text):
    text = " ".join(str(text or "").split())
    return text if not text or text.endswith((".", "!", "?")) else text + "."


def news_texts(item):
    return heading(item["title"]) + SEPARATOR + SITE_NAME, brief(item.get("excerpt"))


def event_texts(item):
    day = date(item.get("starts_at"))
    title = ", ".join(part for part in (heading(item["title"]), day) if part)
    place = "Место: " + item["location"] if item.get("location") else ""
    return title + SEPARATOR + SITE_NAME, brief(sentence(item.get("description")), sentence(day), sentence(place))


def program_texts(item):
    start = date(program_start(item))
    return heading(item["title"]) + SEPARATOR + PROGRAM_SUFFIX, brief(
        sentence(item.get("description")), sentence("Старт " + start if start else "")
    )


def episode_texts(item):
    return heading(item["title"]) + SEPARATOR + PODCAST_NAME, brief(item.get("description"))


def product_texts(item):
    return heading(item["title"]) + SEPARATOR + MERCH_SUFFIX, brief(item.get("description"))


def campaign_texts(item):
    return heading(item["title"]) + SEPARATOR + SITE_NAME, brief(
        sentence(item.get("subtitle")), sentence(item.get("lede"))
    )


ITEM_TEXTS = {
    "article.html": news_texts,
    "events.html": event_texts,
    "portfolio-program.html": program_texts,
    "episode.html": episode_texts,
    "product.html": product_texts,
    "campaign.html": campaign_texts,
}


def texts(data):
    item = data.get("item")
    if item and item.get("title") and data["template"] in ITEM_TEXTS:
        title, description = ITEM_TEXTS[data["template"]](item)
    elif data.get("about") and data["status"] == 200:
        title, description = data["about"]["meta_title"], data["about"]["meta_description"]
    elif data["path"] in PAGES and data["status"] == 200:
        title, description = PAGES[data["path"]]
    else:
        title, description = data["title"] + SEPARATOR + SITE_NAME, ""
    return title, description or sentence(data["title"]) + " " + SITE_NAME + "."


def robots(data):
    path = data["path"]
    if data["status"] != 200 or path.startswith(HIDDEN_PREFIXES) or not features.section_enabled(path):
        return HIDDEN
    if path == "/events" and not data.get("item") and (data.get("query") or {}).get("month"):
        return EMPTY_LIST
    if path in LIST_PATHS and not data.get("items") and not data.get("item"):
        return EMPTY_LIST
    if path == JOIN_PATH and not data.get("registration_open"):
        return EMPTY_LIST
    return INDEX


def page_path(data):
    item = data.get("item")
    if data["template"] == "events.html" and item:
        return "/events/" + address(item)
    return data["path"]


def original(data):
    item = data.get("item") or {}
    if data["template"] == "article.html" and item.get("origin") == FACULTY_ORIGIN:
        return safe_url(item.get("source_url"))
    return ""


def cover(data):
    item = data.get("item") or {}
    images = item.get("images") if isinstance(item.get("images"), list) else []
    return media(item.get("cover")) or next((media(image) for image in images if media(image)), "")


def absolute(site_url, address):
    return address if address.startswith("https://") else site_url + address


def image(data, site_url):
    address = cover(data)
    if address:
        return {"url": absolute(site_url, address)}
    return {"url": site_url + SHARE_IMAGE["path"], "width": SHARE_IMAGE["width"], "height": SHARE_IMAGE["height"]}


def page_meta(data, site_url):
    title, description = texts(data)
    indexing = robots(data)
    url = site_url + page_path(data)
    return {
        "title": title,
        "description": description,
        "robots": indexing,
        "url": url,
        "canonical": "" if indexing == HIDDEN else original(data) or url,
        "type": "article" if data["template"] == "article.html" else "website",
        "site_name": SITE_NAME,
        "image": image(data, site_url),
    }
