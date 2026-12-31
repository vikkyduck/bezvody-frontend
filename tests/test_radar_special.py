"""Тесты внеочередного выпуска AI-радара: radar/render.py, выпуск с полем "kind": "special".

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


render = load("radar_render_special", ROOT / "radar" / "render.py")
gateway = load("radar_gateway_special", ROOT / "deploy" / "radar_gateway.py")
EXAMPLE = json.loads((ROOT / "radar" / "example-special.json").read_text(encoding="utf-8"))
WEEKLY = json.loads((ROOT / "radar" / "example-issue.json").read_text(encoding="utf-8"))
PERIOD = "01.01-29.12.26"
URL = "https://nowater.tech/AI-radar/Avito/Goods/" + PERIOD
CHANNEL = "https://example.com/channel"


def visible(markup: str) -> str:
    """Текст, который видит читатель: без тегов, с раскрытыми сущностями, пробелы схлопнуты."""
    inline = re.sub(r"</?(?:a|strong|span)\b[^>]*>", "", markup)  # ссылка и выделение не рвут фразу
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", inline)))


def paragraphs(*texts: str) -> list[str]:
    """Тексты выпуска по абзацам, как их видит читатель."""
    return [part.strip() for text in texts for part in render._visible(text).split("\n") if part.strip()]


def body(markup: str) -> str:
    """Письмо без служебной шапки документа и строки превью."""
    return markup[markup.index("<table", markup.index("max-width:600px")):]


class SpecialIssueTest(unittest.TestCase):
    def refused(self, issue: dict, words: str) -> None:
        with self.assertRaises(render.IssueError) as caught:
            render.build(issue)
        self.assertIn(words, str(caught.exception))

    def test_example_gives_period_url_and_a_letter_the_gateway_accepts(self):
        issue, page, letter = render.build(EXAMPLE)
        self.assertEqual((issue["slug"], issue["url"]), (PERIOD, URL))
        self.assertEqual((letter["period"], letter["url"], letter["subject"]), (PERIOD, URL, EXAMPLE["subject"]))
        # Шлюз отправляет письмо, только если в нем есть ссылка на страницу своего периода.
        data, _ = gateway.letter(json.dumps(letter, ensure_ascii=False).encode("utf-8"), PERIOD)
        self.assertEqual(data["subject"], EXAMPLE["subject"])
        self.assertIn("<title>AI-радар. Особый выпуск | Авито Товары | 1 января - 29 декабря 2026</title>", page)

    def test_weekly_issue_is_built_as_before_and_unknown_kind_is_refused(self):
        issue, page, letter = render.build(WEEKLY)
        self.assertEqual(page, render.page(render.check(WEEKLY)))
        self.assertEqual(letter, render.mail(render.check(WEEKLY)))
        self.refused({**EXAMPLE, "kind": "digest"}, "такого вида выпуска нет")

    def test_letter_has_two_links_the_page_and_the_invitation(self):
        letter = render.build(EXAMPLE)[2]
        self.assertEqual(re.findall(r'href="([^"]+)"', letter["html"]), [URL, CHANNEL])
        self.assertIn(URL, letter["text"])
        self.assertIn(CHANNEL, letter["text"])
        alone = copy.deepcopy(EXAMPLE)
        del alone["invite"]
        self.assertEqual(re.findall(r'href="([^"]+)"', render.build(alone)[2]["html"]), [URL])

    def test_page_carries_the_issue_word_for_word(self):
        page = visible(render.build(EXAMPLE)[1])
        first = EXAMPLE["items"][0]
        texts = [EXAMPLE["greeting"], EXAMPLE["title"], EXAMPLE["summary"], EXAMPLE["limits"],
                 first["figure"]["value"], first["figure"]["caption"], first["figure"]["note"],
                 EXAMPLE["closing"]["title"], EXAMPLE["closing"]["text"], EXAMPLE["invite"]["text"], EXAMPLE["invite"]["button"]]
        texts += [item[key] for item in EXAMPLE["items"] for key in ("title", "text")]
        for part in paragraphs(*texts):
            self.assertIn(part, page)
        # Ссылка источника стоит в тексте на своем месте и в списке источников, ссылка приглашения - отдельной кнопкой.
        markup = render.build(EXAMPLE)[1]
        self.assertEqual(markup.count('href="https://example.com/source"'), 2)
        self.assertIn(f'<a class="cta" href="{CHANNEL}"', markup)
        sources = markup[markup.index('<ol class="src">'):]
        self.assertNotIn(CHANNEL, sources[:sources.index("</ol>")])

    def test_letter_takes_first_paragraphs_and_the_whole_word_of_the_author(self):
        letter = render.build(EXAMPLE)[2]
        shown = visible(body(letter["html"]))
        for text in ("Коллеги, пример приветствия одной строкой", "Пример сути одной фразой: что читатель должен унести из выпуска",
                     "Пример подписи над пунктами", "Первый абзац пункта идет в письмо.", "Первый абзац второго пункта.",
                     "Пример первого абзаца: слово автора идет в письмо целиком.", "Пример второго абзаца.",
                     "Пример приглашения: куда и зачем зовет автор."):
            self.assertIn(text, shown)
        # Вторые абзацы, цифры пунктов, источники и ограничения читаются на странице.
        for text in ("Подробности читаются на странице", "Второй абзац сути", "Пример источника", "Пример ограничений", "42%"):
            self.assertNotIn(text, shown)
            self.assertNotIn(text, letter["text"])
        # Текстовая версия несет те же слова и обе ссылки.
        for text in ("Коллеги, пример приветствия одной строкой", "Пример подписи над пунктами", "Первый абзац пункта идет в письмо.",
                     "Пример второго абзаца.", "Пример подписи ссылки"):
            self.assertIn(text, letter["text"])

    def test_letter_keeps_the_approved_look(self):
        letter = body(render.build(EXAMPLE)[2]["html"])
        # Три цвета текста и размеры шрифта из утвержденного письма.
        self.assertEqual(set(re.findall(r"(?<![-\w])color:(#[0-9A-Fa-f]{6})", letter)), {render.INK, render.ACCENT, render.BG})
        sizes = set(int(x) for x in re.findall(r"font-size:(\d+)px", letter)) - {0}
        self.assertLessEqual(sizes, {13, 17, 20, 26, 36})
        # Приветствие стоит на розовой открытке во всю ширину письма, темным текстом по центру, без точки в конце.
        # Обращение до запятой - своя строка. После открытки идет вступление обычным абзацем, подписи над ним нет.
        card = re.search(rf'<td align="center" bgcolor="{render.ACCENT}" style="background-color:{render.ACCENT};padding:44px 24px 46px 24px;">'
                         r'<h1 style="([^"]*)">Коллеги,<br>пример приветствия одной&nbsp;строкой</h1></td></tr></table>'
                         r'<table [^>]*><tr><td [^>]*><p style="[^"]*font-size:17px[^"]*">Пример сути', letter)
        self.assertIsNotNone(card)
        for rule in ("font-size:36px", f"color:{render.BG}", "text-align:center"):
            self.assertIn(rule, card.group(1))
        self.assertNotIn(">Суть<", letter)
        self.assertRegex(letter, r">Пример подписи приглашения</p><p [^>]*>Пример приглашения")
        # Подпись над пунктами - заголовок второго уровня. Под ним каждый пункт стоит своей темной плиткой
        # во всю ширину письма: номер с меткой, заголовок-вывод, первый абзац.
        self.assertRegex(letter, r'<h2 style="[^"]*font-size:26px[^"]*">Пример подписи над&nbsp;пунктами</h2>')
        tiles = re.findall(rf'<tr><td bgcolor="{render.PANEL}" style="background-color:{render.PANEL};padding:22px 24px 26px 24px;">'
                           r'<p style="[^"]*font-size:13px[^"]*">(.*?)</p><h2 style="[^"]*font-size:20px[^"]*">(.*?)</h2><p style="[^"]*font-size:17px', letter)
        self.assertEqual([kick for kick, _ in tiles], ["01&nbsp;пример метки", "02"])
        self.assertEqual([visible(title) for _, title in tiles], [item["title"] for item in EXAMPLE["items"]])
        # В шапке знак и название выпуска. Периода и времени чтения в ней нет.
        head = visible(letter[:letter.index("Коллеги")])
        self.assertEqual(head.split(), ["NOWATER.TECH", "AI-радар.", "Особый", "выпуск"])
        # Текст в блоках и между ними стоит на одной левой линии: поле текста везде 24 px, у правого края ничего нет.
        self.assertNotIn('align="right"', letter)
        self.assertEqual(set(re.findall(r"padding:\d+px (\d+)px \d+px (\d+)px;", letter)) - {("20", "20"), ("22", "22")}, {("24", "24")})
        # Розовых линий над плитками нет: розовое в письме - открытка, подписи и кнопка.
        self.assertNotIn("border-top:2px solid", letter)
        # Свои слова сборщика - без команд читателю.
        shown = visible(letter)
        self.assertIn("Весь выпуск на сайте", shown)
        for harsh in ("Открыть", "Разобрать", "Читать", "Нажмите", "Перейти", "Подробнее"):
            self.assertNotIn(harsh, shown)

    def test_page_has_its_sections_and_is_hidden_from_search(self):
        page = render.build(EXAMPLE)[1]
        self.assertIn('<meta name="robots" content="noindex, nofollow">', page)
        self.assertEqual(len(re.findall(r"<h1[ >]", page)), 1)
        for anchor in ("item-1", "item-2", "closing", "invite", "limits", "sources"):
            self.assertIn(f'id="{anchor}"', page)
        # Заголовок обзора: с приветствием он стоит вторым уровнем над вступлением, если дан. Если не дан, его нет.
        title = render._typo(EXAMPLE["title"], tail=True)
        self.assertIn(f'<div class="lead"><h2>{title}</h2><p>', page)
        plain = copy.deepcopy(EXAMPLE)
        del plain["title"]
        self.assertIn('<div class="lead"><p>', render.build(plain)[1])
        # Без приветствия заголовок страницы - заголовок обзора, а если его нет - тема письма.
        del plain["greeting"]
        subject = render._typo(EXAMPLE["subject"], tail=True, dash=render.H1_DASH_LIMIT)
        self.assertIn(f'<div class="hello plain"><h1>{subject}</h1></div>', render.build(plain)[1])
        plain["title"] = EXAMPLE["title"]
        self.assertIn(f'<h1>{render._typo(EXAMPLE["title"], tail=True, dash=render.H1_DASH_LIMIT)}</h1>', render.build(plain)[1])
        # Три цвета текста и фон: серого на странице для экрана нет.
        screen = page[:page.index("@media print")]
        colors = set(c.upper() for c in re.findall(r"(?<![-\w])color:(#[0-9A-Fa-f]{6})", screen))
        self.assertEqual(colors, {render.INK, render.ACCENT, render.BG})

    def test_page_is_a_postcard_a_map_of_tiles_and_a_centered_column(self):
        page = render.build(EXAMPLE)[1]
        main = page[page.index('<main class="wrap"'):page.index("<footer>")]
        # Порядок страницы: открытка с приветствием, вступление, карта пунктов, текст, справочная часть.
        order = [main.index(mark) for mark in ('<div class="hello">', '<div class="lead">', '<nav class="map"', '<article class="read">', '<section class="refs">')]
        self.assertEqual(order, sorted(order))
        # Открытка - единственное розовое поле страницы, текст на ней темный и стоит по центру.
        self.assertIn(f".hello{{margin:clamp(16px,3vw,40px) 0 0;padding:clamp(52px,8vw,108px) clamp(20px,5vw,72px);background:{render.ACCENT};color:{render.BG};text-align:center}}", page)
        self.assertEqual(page[:page.index("@media print")].count(f"background:{render.ACCENT}"), 2)  # открытка и полоса прогресса
        # Обращение до запятой стоит своей строкой заголовка.
        self.assertIn("<h1>Коллеги,<br>пример приветствия одной&nbsp;строкой</h1>", main)
        # Карта пунктов под своей подписью - оглавление страницы: плитка с номером и заголовком-выводом ведет к пункту.
        # В примере метка есть не у каждого пункта: плитки идут подряд, метка стоит в плитке.
        self.assertIn('<nav class="map" aria-label="Содержание"><h2>Пример подписи над&nbsp;пунктами</h2><div class="flat">', main)
        self.assertEqual(re.findall(r'<a class="tile" href="#([^"]+)"><span class="k">(.*?)</span><span class="t">', main),
                         [("item-1", "01 · пример метки"), ("item-2", "02")])
        # Текст стоит по центру колонкой до 720 px. Сбоку от него нет оглавления и ничего, что сдвигало бы его к краю.
        self.assertIn(".read{max-width:720px;margin:0 auto;", page)
        for gone in ('class="bento"', 'class="toc"', 'class="layout"', 'class="tag"', 'class="tags"', 'class="list"', ">Суть<"):
            self.assertNotIn(gone, page)
        # Над заголовком пункта крупный номер, линия и метка.
        self.assertIn('<section class="part" id="item-1"><p class="kick"><span class="k">01</span><span class="line"></span>'
                      '<span class="label">пример метки</span></p><h2>', main)
        self.assertIn('<section class="part" id="item-2"><p class="kick"><span class="k">02</span><span class="line"></span></p><h2>', main)
        # Цифра пункта стоит плиткой под его первым абзацем.
        first = main[main.index('id="item-1"'):main.index('id="item-2"')]
        self.assertRegex(first, r'идет в&nbsp;письмо \(<a [^>]*>Пример источника, 18.02.2026</a>\).</p><div class="stats"><div class="stat">'
                                r'<p class="value">42%</p><p class="caption">[^<]*</p><p class="note">[^<]*</p></div></div><p>Подробности')
        self.assertNotIn('class="stats"', main[main.index('id="item-2"'):])
        # Ограничения и источники - справочная часть в конце, на широком экране двумя колонками.
        refs = main[main.index('<section class="refs">'):]
        self.assertLess(refs.index('<div class="note" id="limits">'), refs.index('<div class="note" id="sources">'))
        # В шапке знак и сведения о выпуске, без времени чтения.
        head = visible(page[page.index('<header class="top">'):page.index("</header>")])
        self.assertEqual(head.split(), ["NOWATER.TECH", "AI-радар", "Особый", "выпуск", "2026", "год"])
        # Правила страницы недели на страницу внеочередного выпуска не попадают.
        for weekly in (".bento{", ".toc{", ".layout{", ".tag{"):
            self.assertNotIn(weekly, page)

    def test_map_groups_neighbour_items_under_their_badge(self):
        grouped = copy.deepcopy(EXAMPLE)
        second = EXAMPLE["items"][1]
        grouped["items"] = [{**copy.deepcopy(second), "badge": badge} for badge in ("Продавцы", "Продавцы", "Покупатели")]
        grouped["labels"]["items"] = "Заметила 3 изменения"
        page = render.build(grouped)[1]
        # Соседние пункты с одной меткой стоят колонкой под этой меткой, метка в плитках не повторяется.
        self.assertEqual(re.findall(r'<div class="group"><p class="label">([^<]+)</p>((?:<a class="tile".*?</a>)+)</div>', page)[0][0], "Продавцы")
        self.assertIn('<div class="groups" style="--n:2">', page)
        self.assertEqual(re.findall(r'<a class="tile" href="#item-(\d)"><span class="k">([^<]*)</span>', page), [("1", "01"), ("2", "02"), ("3", "03")])
        groups = re.findall(r'<div class="group"><p class="label">([^<]+)</p>(.*?)</div>', page)
        self.assertEqual([(badge, tiles.count('class="tile"')) for badge, tiles in groups], [("Продавцы", 2), ("Покупатели", 1)])
        # Число в подписи над картой выделено цветом акцента. Слова подписи не меняются.
        self.assertIn('<h2>Заметила <span class="num">3</span>&nbsp;изменения</h2>', page)
        # Больше трех групп в ряд не помещаются: плитки идут подряд.
        many = copy.deepcopy(grouped)
        many["items"] = [{**copy.deepcopy(second), "badge": badge} for badge in ("А", "Б", "В", "Г")]
        self.assertIn('<div class="flat">', render.build(many)[1])

    def test_period_is_not_a_week_and_edition_fits_the_head(self):
        week = copy.deepcopy(EXAMPLE)
        week["period"] = {"start": "2026-12-21", "end": "2026-12-27"}
        self.refused(week, "период не равен неделе")
        back = copy.deepcopy(EXAMPLE)
        back["period"] = {"start": "2026-12-29", "end": "2026-12-01"}
        self.refused(back, "конец периода раньше начала")
        self.refused({**EXAMPLE, "edition": "Очень длинное название выпуска"}, "не помещается в шапку письма")
        day = copy.deepcopy(EXAMPLE)
        day["period"] = {"start": "2026-12-30", "end": "2026-12-30"}
        self.assertEqual(render.build(day)[0]["slug"], "30.12-30.12.26")

    def test_items_need_sources_and_figures_fit_the_tiles(self):
        bare = copy.deepcopy(EXAMPLE)
        bare["items"][1]["text"] = "Пункт без источника."
        self.refused(bare, "items[2].text: нужен источник ссылкой")
        many = copy.deepcopy(EXAMPLE)
        many["items"] = [copy.deepcopy(EXAMPLE["items"][1]) for _ in range(7)]
        self.refused(many, "items: от 1 до 6 пунктов")
        self.refused({**EXAMPLE, "items": []}, "items: от 1 до 6 пунктов")
        # Цифры могут стоять у нескольких пунктов, у пункта их одна или две: на странице они идут плитками в ряд.
        figure = EXAMPLE["items"][0]["figure"]
        pair = copy.deepcopy(EXAMPLE)
        pair["items"][1]["figure"] = [copy.deepcopy(figure), {"value": "7 дней", "caption": "пример второй цифры"}]
        page = render.build(pair)[1]
        self.assertEqual(page.count('<div class="stats">'), 2)
        self.assertEqual(page.count('<div class="stat">'), 3)
        self.assertIn('<p class="value">7&nbsp;дней</p><p class="caption">пример второй цифры</p></div>', page)
        three = copy.deepcopy(EXAMPLE)
        three["items"][0]["figure"] = [copy.deepcopy(figure) for _ in range(3)]
        self.refused(three, "items[1].figure: у пункта не больше 2 цифр")
        wide = copy.deepcopy(EXAMPLE)
        wide["items"][0]["figure"]["value"] = "более 800 тысяч штук"
        self.refused(wide, "items[1].figure.value: число длиннее 16 знаков не помещается в плитку")

    def test_invitation_needs_https_link_and_text_rules_apply(self):
        plain = copy.deepcopy(EXAMPLE)
        plain["invite"]["url"] = "http://example.com/channel"
        self.refused(plain, "invite.url: нужна ссылка, начинающаяся с https://")
        dotted = copy.deepcopy(EXAMPLE)
        dotted["greeting"] = "Коллеги, с праздником."
        self.refused(dotted, "greeting: заголовок с точкой в конце")
        marked = copy.deepcopy(EXAMPLE)
        marked["closing"]["text"] = "Все идет своим чередом; так и должно быть."
        self.refused(marked, "closing.text: точка с запятой")
        self.refused({**EXAMPLE, "labels": {"main": "Главный сигнал"}}, "labels.main: такой подписи нет")

    def test_greeting_is_the_main_line_of_the_letter_and_the_page(self):
        festive = copy.deepcopy(EXAMPLE)
        festive["greeting"] = "Коллеги, с праздником вас\nИ пусть планы сбудутся!\nСпасибо за работу ♥"
        _, page, letter = render.build(festive)
        lines = ["Коллеги, с праздником вас", "И пусть планы сбудутся!", "Спасибо за работу"]
        # Письмо: первая строка приветствия - самая крупная строка письма, остальные под ней, каждая своим абзацем.
        found = re.search(r'<h1 style="([^"]*)">(.*?)</h1><p style="([^"]*)">(.*?)</p><p style="([^"]*)">(.*?)</p></td></tr></table>'
                          r'<table [^>]*><tr><td [^>]*><p style="([^"]*)">Пример сути', body(letter["html"]))
        self.assertIsNotNone(found)
        self.assertIn("font-size:36px", found.group(1))
        self.assertIn("font-size:20px", found.group(3))
        self.assertIn("font-size:20px", found.group(5))
        self.assertIn("font-size:17px", found.group(7))
        self.assertEqual([visible(found.group(n)).replace("♥\ufe0e", "").strip() for n in (2, 4, 6)], lines)
        # Все строки открытки темные и стоят по центру, строки под заголовком не шире 380 px.
        for n in (1, 3, 5):
            self.assertIn(f"color:{render.BG}", found.group(n))
            self.assertIn("text-align:center", found.group(n))
        self.assertIn("max-width:380px", found.group(3))
        # Сердце в письме - знак текста цвета строки, привязанный к последнему слову. За ним идет указание
        # показывать знак буквой, а не цветной картинкой.
        self.assertTrue(found.group(6).endswith(f'работу&nbsp;<span style="color:{render.BG};">&#9829;&#65038;</span>'))
        self.assertEqual(letter["text"].split("\n")[2:6], lines[:2] + ["Спасибо за работу ♥", ""])
        # Страница: первая строка - единственный главный заголовок, остальные строки под ней, вступление ниже.
        top = page[page.index('<div class="hello">'):page.index('<nav class="map"')]
        self.assertEqual(visible(re.search(r"<h1>(.*?)</h1>", top).group(1)), lines[0])
        wishes = re.findall(r'<p class="wish">(.*?)</p>', top)
        self.assertEqual([visible(wish).strip() for wish in wishes], lines[1:])
        # Сердце на странице - рисунок цвета строки с подписью для тех, кто страницу слушает.
        self.assertTrue(wishes[1].endswith('работу&nbsp;<svg class="heart" viewBox="0 0 24 24" role="img" aria-label="сердце">'
                                           '<path d="M12 20.5 3.6 12.1A5.23 5.23 0 0 1 11 4.7l1 1 1-1a5.23 5.23 0 0 1 7.4 7.4z"/></svg>'))
        self.assertLess(top.index("</h1>"), top.index('<div class="lead">'))
        # Приветствие, записанное одной строкой, делится по фразам.
        phrases = copy.deepcopy(EXAMPLE)
        phrases["greeting"] = "Коллеги, с праздником вас! Пусть планы сбудутся! Спасибо за работу"
        _, page, letter = render.build(phrases)
        self.assertEqual([visible(x) for x in re.findall(r'<p class="wish">(.*?)</p>', page)], ["Пусть планы сбудутся!", "Спасибо за работу"])
        self.assertEqual(letter["text"].split("\n")[2:6], ["Коллеги, с праздником вас!", "Пусть планы сбудутся!", "Спасибо за работу", ""])
        # Приветствие из одной фразы: строк под заголовком нет.
        self.assertNotIn('<p class="wish">', render.build(EXAMPLE)[1])
        # Без приветствия вступление - самая крупная фраза письма, без точки в конце.
        plain = copy.deepcopy(EXAMPLE)
        del plain["greeting"]
        letter = body(render.build(plain)[2]["html"])
        self.assertNotIn("<h1", letter)
        self.assertRegex(letter, r'<p style="[^"]*font-size:26px[^"]*">Пример сути')
        self.assertNotIn("из выпуска.</p>", letter)

    def test_heart_is_allowed_only_in_the_greeting(self):
        warm = copy.deepcopy(EXAMPLE)
        warm["greeting"] = "Коллеги, спасибо за год ♥"
        render.build(warm)
        # Остальные знаки-рисунки в приветствии и сердце в других полях запрещены, как и раньше.
        warm["greeting"] = "Коллеги, спасибо за год ☀"
        self.refused(warm, "greeting: эмодзи")
        cold = copy.deepcopy(EXAMPLE)
        cold["summary"] = "Пример сути с сердцем ♥"
        self.refused(cold, "summary: эмодзи")
        cold = copy.deepcopy(EXAMPLE)
        cold["closing"]["text"] = "Спасибо за год ♥"
        self.refused(cold, "closing.text: эмодзи")

    def test_long_word_in_the_greeting_is_refused(self):
        # Первая строка стоит в письме шрифтом 36 px, остальные - 20 px: длинное слово на телефоне не поместится в строку.
        loud = copy.deepcopy(EXAMPLE)
        loud["greeting"] = "Коллеги, поздравительнейшее слово"
        self.refused(loud, 'greeting: слово "поздравительнейшее" длиннее 12 знаков')
        calm = copy.deepcopy(EXAMPLE)
        calm["greeting"] = "Коллеги, привет\nВысокопроизводительного года"
        self.refused(calm, 'greeting: слово "Высокопроизводительного" длиннее 22 знаков')
        fine = copy.deepcopy(EXAMPLE)
        fine["greeting"] = "Коллеги, привет\nПусть сотрудничество растет\nПусть будет так"
        page = render.build(fine)[1]
        # Два последних слова строки под заголовком связаны, только если в них вместе до 12 знаков: длинная связка
        # на телефоне оставляет слово перед ней одно на строке.
        self.assertIn('<p class="wish">Пусть сотрудничество растет</p>', page)
        self.assertIn('<p class="wish">Пусть будет&nbsp;так</p>', page)

    def test_optional_parts_can_be_absent(self):
        bare = {key: copy.deepcopy(EXAMPLE[key]) for key in ("kind", "period", "edition", "subject", "summary")}
        bare["items"] = [{"title": "Пункт", "text": "Текст пункта ([источник](https://example.com/one))."}]
        issue, page, letter = render.build(bare)
        self.assertEqual(issue["name"], "AI-радар")
        self.assertEqual(re.findall(r'href="([^"]+)"', letter["html"]), [URL])
        for anchor in ("closing", "invite", "limits"):
            self.assertNotIn(f'id="{anchor}"', page)
        self.assertNotIn('class="stats"', page)
        # Без своих слов о периоде в шапке страницы стоит сам период.
        self.assertIn("1 января - 29 декабря 2026", visible(page[page.index('<header class="top">'):page.index("</header>")]))

    def test_letter_and_page_are_escaped(self):
        sharp = copy.deepcopy(EXAMPLE)
        sharp["closing"]["text"] = "Цена <b>ниже</b> & выше."
        sharp["invite"]["text"] = "Канал <script>alert(1)</script>."
        _, page, letter = render.build(sharp)
        for markup in (page, letter["html"]):
            self.assertNotIn("<b>ниже</b>", markup)
            self.assertNotIn("<script>alert(1)</script>", markup)
            self.assertIn("&lt;b&gt;ниже&lt;/b&gt;", markup)


if __name__ == "__main__":
    unittest.main()
