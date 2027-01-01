"""Тесты сборщика выпуска "ЖЖ ИИ": digest/render.py.

    python3 -m unittest discover -s tests -p 'test_*.py'
"""

from __future__ import annotations

import copy
import html
import importlib.util
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


render = load("digest_render", ROOT / "digest" / "render.py")
gateway = load("digest_gateway_for_render", ROOT / "deploy" / "digest_gateway.py")
chromium = load("chromium_probe_for_digest", ROOT / "tests" / "chromium.py")
EXAMPLE = json.loads((ROOT / "digest" / "example-issue.json").read_text(encoding="utf-8"))
URL = "https://nowater.tech/digest/7"
UNSUBSCRIBE = "https://nowater.tech/digest/otpiska"
# Заголовки замеряются на каждой ширине телефона и на нескольких экранах шире.
HEAD_WIDTHS = [*range(320, 431), 480, 600, 639, 640, 768, 959, 960, 1024, 1180, 1440]
CARD_KEYS = ("service", "plan", "short", "title", "what", "where", "how", "prompt", "limit", "source_kind")


def visible(markup: str) -> str:
    """Текст, который видит читатель: без тегов, с раскрытыми сущностями, пробелы схлопнуты."""
    inline = re.sub(r"</?(?:a|strong|span)\b[^>]*>", "", markup)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", inline)))


def raw_fields(issue: dict) -> list[str]:
    """Все тексты выпуска, как они записаны в файле."""
    main = issue["main"]
    texts = [issue["subject"], issue["summary"], *main["steps"], *issue.get("brief", []), *issue.get("developers", [])]
    for card in [main, *issue.get("cards", []), *issue.get("russian", [])]:
        texts += [card[key] for key in CARD_KEYS if card.get(key)]
    figure = main.get("figure") or {}
    texts += [figure[key] for key in ("value", "caption", "note") if figure.get(key)]
    texts += [value for item in issue.get("active", []) for value in (item["service"], item["text"])]
    return texts + [source["title"] for source in issue["sources"]]


def fields(issue: dict) -> list[str]:
    """Те же тексты по абзацам, как их видит читатель страницы."""
    return [part.strip() for text in raw_fields(issue) for part in render.R._visible(text).split("\n") if part.strip()]


def broken(change) -> str:
    issue = copy.deepcopy(EXAMPLE)
    change(issue)
    try:
        render.check(issue)
    except render.IssueError as error:
        return str(error)
    return ""


class DigestRenderTest(unittest.TestCase):
    def test_example_gives_number_address_and_saturday_noon(self):
        issue = render.check(EXAMPLE)
        self.assertEqual((issue["url"], issue["period_text"], issue["edition"]), (URL, "2-8 января 2027", "Выпуск 7"))
        # Время отправки не названо: следующий день после конца периода, 12:00 по Москве. Это суббота.
        self.assertEqual(issue["send_at"], "2027-01-09T12:00:00+03:00")
        letter = render.mail(issue)
        self.assertEqual(letter["subject"], "ЖЖ ИИ: Пример темы выпуска о главной возможности")
        self.assertEqual((letter["number"], letter["url"], letter["send_at"]), (7, URL, issue["send_at"]))

    def test_gateway_accepts_the_letter_as_it_is(self):
        raw = json.dumps(render.mail(render.check(EXAMPLE)), ensure_ascii=False).encode()
        data, _, send_at = gateway.letter(raw, "7")
        self.assertEqual(send_at, 1799485200.0)
        self.assertEqual(data["html"].count(UNSUBSCRIBE), 1)
        self.assertEqual(data["text"].count(UNSUBSCRIBE), 1)

    def test_page_carries_the_issue_word_for_word(self):
        markup = render.page(render.check(EXAMPLE))
        shown = visible(markup)
        for part in fields(EXAMPLE):
            self.assertIn(re.sub(r"\s+", " ", part), shown)
        for address in ("main", "steps", "second", "third", "active", "russian", "brief", "developers"):
            self.assertIn(f'href="https://example.com/{address}"', markup)
        # Запрос стоит в прямых кавычках, даты - как в выпуске PDF, акция названа со сроком.
        self.assertIn('"Сверь договор с приложениями и покажи расхождения таблицей"', shown)
        self.assertIn("02 · Второй сервис · 04.01.2027", shown)
        self.assertIn("Пример сервиса до 31 января.", shown)
        for anchor in ("main", "card-2", "card-3", "card-4", "more", "active", "russian", "brief", "developers", "sources"):
            self.assertIn(f'id="{anchor}"', markup)

    def test_page_is_escaped_hidden_from_search_and_branded(self):
        issue = copy.deepcopy(EXAMPLE)
        issue["main"]["title"] = "Заголовок <script>alert(1)</script> & знак"
        markup = render.page(render.check(issue))
        self.assertNotIn("<script>alert", markup)
        # Кусок без пробелов из 25 знаков шире строки телефона: в заголовке он стоит блоком, экранирование то же.
        self.assertIn('<span class="hold syl">&lt;script&gt;alert(1)&lt;/script&gt;</span> &amp; знак</h2>', markup)
        self.assertIn("Заголовок <script>alert(1)</script> & знак", visible(markup))
        self.assertIn('<meta name="robots" content="noindex, nofollow">', markup)
        self.assertIn('href="https://nowater.tech/digest"', markup)
        branded = render.R.brand(markup, URL)
        self.assertIn("NOWATER:BRAND:BEGIN", branded)
        self.assertIn(f'<meta property="og:url" content="{URL}">', branded)

    def test_long_piece_of_a_heading_sets_its_font_size(self):
        # Стили заголовков страница берет у страницы AI-радара. Решение Виктории от 01.01.2027 для той страницы
        # действует и здесь: тема выпуска и заголовок главной возможности на телефоне набраны кеглем, при котором
        # самое длинное слово и самая длинная связка входят в строку целиком. Правило - radar/render.py, _heading.
        issue = copy.deepcopy(EXAMPLE)
        issue["subject"] = "Мультиплощадочные продавцы переходят на ИИ-консультантов"
        issue["main"]["title"] = "Клиентоориентированность сервисов растет с ИИ-консультантами"
        markup = render.page(render.check(issue))
        self.assertIn('<h1 style="--w:10.60"><span class="hold syl">Мультиплощадочные</span> продавцы переходят '
                      '<span class="hold">на ИИ-консультантов</span></h1>', markup)
        self.assertIn('<h2 style="--w:14.07"><span class="hold syl">Клиентоориентированность</span> сервисов растет '
                      '<span class="hold">с ИИ-консультантами</span></h2>', markup)
        for text in (issue["subject"], issue["main"]["title"]):
            self.assertIn(text, visible(markup).replace("\u00a0", " "))
        css = markup[markup.index("<style>"):markup.index("</style>")]
        self.assertIn("font-size:min(clamp(36px,5.6vw,68px),max(26px,calc((100vw - 40px)/var(--w,1))))", css)
        self.assertIn("font-size:min(clamp(28px,3.4vw,40px),max(22px,calc((100vw - 40px)/var(--w,1))))", css)
        self.assertIn(".hold{display:inline-block;max-width:100%}", css)
        # Заголовок без длинных слов и связок собран как раньше.
        example = render.page(render.check(EXAMPLE))
        self.assertIn("<h1>Пример темы выпуска о&nbsp;главной возможности</h1>", example)
        self.assertIn("<h2>Пример заголовка-действия главной возможности</h2>", example)
        # В письме этих блоков нет: макет письма не меняется.
        for body in (example[example.index("<body"):], render.mail(render.check(issue))["html"]):
            self.assertNotIn("--w", body)
            self.assertNotIn('class="hold', body)

    def test_headings_fit_the_phone_screen_in_chromium(self):
        # Замер готовой страницы на каждой ширине экрана от 320 до 430 px и на нескольких экранах шире: страница
        # не шире экрана, строка заголовка не выходит за колонку, кегль равен расчету. До правки страница с этими
        # темами была шире экрана 320 px: с темой из постановки от 01.01.2027 - на 81 px.
        def issue(subject: str, title: str) -> dict:
            out = copy.deepcopy(EXAMPLE)
            out["subject"], out["main"]["title"] = subject, title
            return out

        cases = {
            "example": EXAMPLE,
            "chain": issue("Мультиплощадочные продавцы переходят на ИИ-консультантов", "Клиентоориентированность сервисов растет с ИИ-консультантами"),
            "word": issue("Высококвалифицированными продавцами управляет ИИ", "Частнопредпринимательская торговля уходит с площадок"),
            "pair": issue("Торг идет не на маркетплейсах, а в мессенджерах", "Площадки закрыли 10 000 мультиаккаунтов за неделю"),
        }
        pages = {f"{name}.html": render.page(render.check(data)) for name, data in cases.items()}
        rows = chromium.measure(chromium.HEAD_PROBE, HEAD_WIDTHS, pages)
        self.assertEqual(len(rows), len(pages) * len(HEAD_WIDTHS))
        self.assertEqual(chromium.heading_problems(rows, render.R), [])
        at = {(row["page"], row["width"]): row["heads"] for row in rows}
        # Страница примера: длинных кусков нет, кегль прежний - 36 px у темы и 28 px у заголовка главной возможности.
        self.assertEqual([(head["tag"], head["w"], head["font"]) for head in at["example.html", 320][:2]], [("h1", 0, 36), ("h2", 0, 28)])
        # Тема из постановки: на экране 320 px кегль 26,42 px и три строки, с экрана 422 px кегль прежний.
        self.assertEqual([at["chain.html", width][0]["font"] for width in (320, 421, 422)], [26.42, 35.94, 36])
        self.assertEqual((at["chain.html", 320][0]["lines"], at["chain.html", 320][0]["blocks"]), (3, [1, 1]))

    def test_page_without_optional_parts_keeps_the_russian_section(self):
        issue = copy.deepcopy(EXAMPLE)
        for key in ("cards", "russian", "active", "brief", "developers"):
            issue.pop(key)
        issue["main"]["figure"] = None
        checked = render.check(issue)
        markup = render.page(checked)
        self.assertIn(render.NO_RUSSIAN, visible(markup))
        for anchor in ("more", "active", "brief", "developers"):
            self.assertNotIn(f'id="{anchor}"', markup)
        letter = render.mail(checked)
        self.assertNotIn("Цифра выпуска", letter["text"])
        self.assertNotIn("Действует сейчас", letter["text"])
        self.assertIn("01 Сверить договор с приложениями", letter["text"])

    def test_letter_takes_its_words_from_the_issue(self):
        issue = render.check(EXAMPLE)
        corpus = " ".join(re.sub(r"\s+", " ", render.R._visible(render.R.SOURCE_BRACKETS.sub("", text))) for text in raw_fields(EXAMPLE))
        content = render._letter(issue)
        pieces = [content["essence"], *content["main"].values(), *content["figure"].values(), *(short for _, short in content["map"])]
        for card in content["cards"]:
            pieces += [card["title"], card["what"], card["where"]]
        pieces += [item["text"] for item in content["active"]]
        shown = visible(render.mail(issue)["html"])
        for piece in filter(None, pieces):
            self.assertIn(piece, corpus)
            self.assertIn(render.R._display(piece).replace('"', ""), shown)
        # Второго уровня в письме нет: вторых абзацев, шагов, источников, коротких строк.
        for absent in ("читается на странице", "example.com", "Пример первого шага", "Пятый сервис", "Шестой источник", "Ограничение"):
            self.assertNotIn(absent, shown)

    def test_letter_is_a_short_report_in_the_approved_design(self):
        markup = render.mail(render.check(EXAMPLE))["html"]
        letter = markup[markup.index("<table", markup.index("max-width:600px")):]
        shown = visible(letter)
        self.assertRegex(shown, r"NOWATER\.TECH ЖЖ ИИ Выпуск 7 2-8 января 1 минута чтения Суть Пример сути выпуска одной фразой о том, "
                                r"что теперь можно сделать в нейросетях 01 Сверить договор с приложениями 02 Таблица из снимка экрана")
        self.assertIn("Цифра выпуска до 30 файлов в одном запросе на бесплатном тарифе Пример фразы о том, что эта цифра значит для читателя "
                      "Запрос для пробы Сверь договор с приложениями и покажи расхождения таблицей Еще 3 возможности 02", shown)
        self.assertTrue(shown.rstrip().endswith("Весь выпуск на сайте → Виктория Уткина NOWATER.TECH "
                                                "Вы получили это письмо, потому что подписались на ЖЖ ИИ на сайте nowater.tech Отписаться от рассылки"))
        # Ссылок две: кнопка на страницу выпуска и отписка.
        self.assertEqual(re.findall(r'href="([^"]+)"', markup), [URL, UNSUBSCRIBE])
        # Три цвета текста без серого, пять размеров шрифта, только таблицы разметки.
        self.assertEqual(set(re.findall(r"(?<![-\w])color:(#[0-9A-Fa-f]{6})", letter)), {render.R.INK, render.R.ACCENT, render.R.BG})
        self.assertEqual(set(int(x) for x in re.findall(r"font-size:(\d+)px", letter)) - {0}, {13, 17, 20, 26, 36})
        tables = re.findall(r"<table\b[^>]*>", markup)
        self.assertTrue(tables and all('role="presentation"' in tag for tag in tables))
        for forbidden in ("<img", "<script", "display:flex", "display:grid", "var(--", '"Сверь'):
            self.assertNotIn(forbidden, markup)
        # Подпись стоит на своей строке, без двоеточия, текст начинается с новой.
        self.assertRegex(letter, r">Запрос для пробы</p><p [^>]*>Сверь договор")
        self.assertRegex(letter, r">Где работает</p><p [^>]*>Пример сервиса")
        self.assertLess(len(markup.encode("utf-8")), 80 * 1024)

    def test_own_words_follow_the_text_rules_and_give_no_orders(self):
        own = [render.FOOT_WHY, render.FOOT_LINK, render.BUTTON, render.NO_RUSSIAN, render.NAME, *render.L.values()]
        for text in own:
            for pattern, why in render.R.FORBIDDEN:
                self.assertIsNone(pattern.search(text), f"{text}: {why}")
            self.assertFalse(text.endswith("."), text)
            self.assertNotRegex(text.lower(), r"\b(откройте|нажмите|перейдите|подпишитесь|читайте|смотрите|узнайте|попробуйте)\b")

    def test_text_rules_and_sources_are_checked(self):
        self.assertEqual(broken(lambda issue: None), "")
        cases = [
            (lambda i: i["main"].update(title="Заголовок с точкой."), "main.title: заголовок с точкой"),
            (lambda i: i.update(summary="Суть с длинным тире — так нельзя"), "summary: длинное или среднее тире"),
            (lambda i: i["cards"][0].update(where="Сервис помогает работать."), "cards[1].where: слова"),
            (lambda i: i["main"].update(what="Фраза без ссылки на источник."), "main.what: нет ссылки на первоисточник"),
            (lambda i: i["cards"][0].update(what="Фраза ([источник](http://example.com/x))."), "cards[1].what: ссылка должна начинаться с https://"),
            (lambda i: i["brief"].__setitem__(0, "Строка без ссылки."), "brief[1]: нет ссылки"),
            (lambda i: i["main"].update(date="05.01.2027"), "main.date: дата нужна в виде ГГГГ-ММ-ДД"),
            (lambda i: i.update(subject="Один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать тринадцать"), "subject: тема длиннее"),
            (lambda i: i.update(number="7"), "number: номер выпуска"),
            (lambda i: i.update(sources=[]), "sources: нужен хотя бы один источник"),
            (lambda i: i["main"].update(steps=[]), "main.steps: нужен хотя бы один шаг"),
            (lambda i: i.update(send_at="2027-01-08T12:00:00+03:00"), "send_at: время отправки"),
            (lambda i: i["period"].update(to="2027-03-01"), "period: конец периода раньше начала или период длиннее"),
            (lambda i: i.update(russian=i["cards"] * 3), "cards и russian: вместе не больше"),
        ]
        for change, expected in cases:
            self.assertIn(expected, broken(change))

    def test_send_time_from_the_issue_is_kept(self):
        issue = copy.deepcopy(EXAMPLE)
        issue["send_at"] = "2027-01-10T12:00:00+03:00"
        self.assertEqual(render.mail(render.check(issue))["send_at"], "2027-01-10T12:00:00+03:00")

    def test_issue_for_a_month_goes_out_on_the_28th(self):
        """Решение Виктории от 01.01.2027: выпуск раз в месяц, 28-го числа. Период - с 28-го по 27-е число."""
        issue = copy.deepcopy(EXAMPLE)
        issue["period"] = {"from": "2026-12-28", "to": "2027-01-27"}
        self.assertEqual(render.mail(render.check(issue))["send_at"], "2027-01-28T12:00:00+03:00")
        # Самый длинный такой период - 31 день подряд. На день длиннее сборщик уже не принимает.
        issue["period"] = {"from": "2027-07-28", "to": "2027-08-27"}
        self.assertEqual(render.check(issue)["send_at"], "2027-08-28T12:00:00+03:00")
        self.assertIn("period: конец периода раньше начала или период длиннее 31 дня",
                      broken(lambda i: i["period"].update({"from": "2027-07-27", "to": "2027-08-28"})))

    def test_sample_from_the_research_prompt_is_built_as_it_is(self):
        """Исследование пишет выпуск по образцу из своей инструкции: сборщик должен принимать этот образец."""
        prompt = (ROOT / "digest" / "prompts" / "research.txt").read_text(encoding="utf-8")
        step = prompt[prompt.index("ШАГ 8. ВЫПУСК ДЛЯ САЙТА И ПИСЬМА"):prompt.index("ШАГ 9. ОТЧЕТ В ЧАТЕ")]
        sample = step[step.index("\n{\n") + 1:step.rindex("\n}\n") + 2]
        sample = sample.replace('"number": N', '"number": 7').replace("ГГГГ-ММ-ДД", "2027-01-08").replace("https://АДРЕС", "https://example.com/a")
        issue = render.check(json.loads(sample))
        self.assertEqual(set(json.loads(sample)), set(EXAMPLE))
        self.assertEqual((len(issue["cards"]), len(issue["russian"]), len(issue["active"])), (1, 1, 1))
        letter = render.mail(issue)
        self.assertEqual(letter["send_at"], "2027-01-09T12:00:00+03:00")
        gateway.letter(json.dumps(letter).encode("utf-8"), "7")
        self.assertIn("ЗАГОЛОВОК-ДЕЙСТВИЕ", render.page(issue))

    def test_prompts_keep_the_handover_words_and_the_text_rules(self):
        research = (ROOT / "digest" / "prompts" / "research.txt").read_text(encoding="utf-8")
        build = (ROOT / "digest" / "prompts" / "build.txt").read_text(encoding="utf-8")
        # Сборка находит итог исследования по этим словам.
        for words in ('"ВЫПУСК ГОТОВ', '"ВЫПУСК НЕ СОБРАН'):
            self.assertIn(words, research)
            self.assertIn(words, build)
        self.assertIn("одним блоком кода с пометкой json", research)
        # Репозиторий открытый: идентификаторы папки Диска и задач по расписанию в него не попадают.
        for text in (research, build):
            self.assertIsNone(re.search(r"trig_[0-9A-Za-z]{8,}|env_[0-9A-Za-z]{8,}|parentId = '[0-9A-Za-z_-]{20,}'", text))
        self.assertIn("ИДЕНТИФИКАТОР_ПАПКИ", research)
        self.assertIn("ИДЕНТИФИКАТОР_ЗАДАЧИ_ИССЛЕДОВАНИЯ", build)
        # Слова Виктории: без согласования, суббота, 12:00 по Москве, скрытая копия, без субагентов.
        for text in (research, build):
            for words in ("согласования не жди", "12:00 по Москве", "в скрытой копии", "Субагентов не запускай"):
                self.assertIn(words, text)
        own = research[:research.index("=== ШАБЛОН issue.html ===")] + build
        own = re.sub(r"&[a-z]+;", "", own)  # в инструкции названы знаки HTML: &amp; и &lt;
        self.assertEqual(sorted(set(re.findall("[ёЁ—–«»„“”;]", own))), [])


if __name__ == "__main__":
    unittest.main()
