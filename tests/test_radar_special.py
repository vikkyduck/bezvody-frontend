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
                     "Первый абзац пункта идет в письмо.", "Первый абзац второго пункта.",
                     "Пример первого абзаца: слово автора идет в письмо целиком.", "Пример второго абзаца.",
                     "Пример приглашения: куда и зачем зовет автор.", "Опора первая", "42%"):
            self.assertIn(text, shown)
        # Вторые абзацы, источники и ограничения читаются на странице.
        for text in ("Подробности читаются на странице", "Второй абзац сути", "Пример источника", "Пример ограничений"):
            self.assertNotIn(text, shown)
            self.assertNotIn(text, letter["text"])
        # Текстовая версия несет те же слова и обе ссылки.
        for text in ("Коллеги, пример приветствия одной строкой", "Первый абзац пункта идет в письмо.", "Пример второго абзаца.", "Пример подписи ссылки"):
            self.assertIn(text, letter["text"])

    def test_letter_keeps_the_approved_look(self):
        letter = body(render.build(EXAMPLE)[2]["html"])
        # Три цвета текста и размеры шрифта из утвержденного письма.
        self.assertEqual(set(re.findall(r"(?<![-\w])color:(#[0-9A-Fa-f]{6})", letter)), {render.INK, render.ACCENT, render.BG})
        sizes = set(int(x) for x in re.findall(r"font-size:(\d+)px", letter)) - {0}
        self.assertLessEqual(sizes, {13, 17, 20, 26, 36})
        # Подпись стоит на своей строке, текст начинается с новой. Приветствие и суть идут без точки в конце.
        self.assertRegex(letter, r">Коллеги, пример приветствия одной&nbsp;строкой</h1><p [^>]*>Суть</p>")
        self.assertRegex(letter, r">Пример подписи приглашения</p><p [^>]*>Пример приглашения")
        self.assertNotIn("из выпуска.</p>", letter)
        # В шапке название выпуска и время чтения: период с длинным названием на телефоне в строку не помещается.
        head = visible(letter[:letter.index("Коллеги")])
        self.assertIn("Особый выпуск", head)
        self.assertNotIn("2026 год", head)
        # Свои слова сборщика - без команд читателю.
        shown = visible(letter)
        self.assertIn("Весь выпуск на сайте", shown)
        for harsh in ("Открыть", "Разобрать", "Читать", "Нажмите", "Перейти", "Подробнее"):
            self.assertNotIn(harsh, shown)

    def test_page_has_its_sections_and_is_hidden_from_search(self):
        page = render.build(EXAMPLE)[1]
        self.assertIn('<meta name="robots" content="noindex, nofollow">', page)
        self.assertEqual(len(re.findall(r"<h1[ >]", page)), 1)
        for anchor in ("items", "item-1", "item-2", "figure", "closing", "invite", "limits", "sources"):
            self.assertIn(f'id="{anchor}"', page)
        for anchor in ("item-1", "item-2", "closing", "invite", "limits", "sources"):
            self.assertIn(f'<li><a href="#{anchor}"><span class="k">', page)
        self.assertIn('<a class="tile tile-hero" href="#item-1">', page)
        self.assertIn('<a class="tile tile-figure" href="#figure">', page)
        # Первая фраза большой плитки идет без источника в скобках.
        self.assertIn('<span class="d">Первый абзац пункта идет в&nbsp;письмо.</span>', page)
        # Заголовок страницы свой, если он дан, иначе это тема письма.
        self.assertIn("Пример заголовка страницы", visible(page))
        plain = copy.deepcopy(EXAMPLE)
        del plain["title"]
        subject = render._typo(EXAMPLE["subject"], tail=True, dash=render.H1_DASH_LIMIT)
        self.assertIn(f'<h2 class="about">{subject}</h2>', render.build(plain)[1])
        del plain["greeting"]
        self.assertIn(f"<h1>{subject}</h1>", render.build(plain)[1])
        # Три цвета текста и фон: серого на странице для экрана нет.
        screen = page[:page.index("@media print")]
        colors = set(c.upper() for c in re.findall(r"(?<![-\w])color:(#[0-9A-Fa-f]{6})", screen))
        self.assertEqual(colors, {render.INK, render.ACCENT, render.BG})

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

    def test_items_need_sources_and_only_one_figure(self):
        bare = copy.deepcopy(EXAMPLE)
        bare["items"][1]["text"] = "Пункт без источника."
        self.refused(bare, "items[2].text: нужен источник ссылкой")
        many = copy.deepcopy(EXAMPLE)
        many["items"] = [copy.deepcopy(EXAMPLE["items"][1]) for _ in range(7)]
        self.refused(many, "items: от 1 до 6 пунктов")
        self.refused({**EXAMPLE, "items": []}, "items: от 1 до 6 пунктов")
        twice = copy.deepcopy(EXAMPLE)
        twice["items"][1]["figure"] = copy.deepcopy(EXAMPLE["items"][0]["figure"])
        self.refused(twice, "цифра стоит только у одного пункта")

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
        festive["greeting"] = "Коллеги, с праздником вас! Пусть планы сбудутся! Спасибо за работу"
        _, page, letter = render.build(festive)
        # Письмо: первая фраза приветствия - самая крупная строка, остальные под ней, каждая с новой строки.
        # Суть обзора идет ниже и на ступень меньше приветствия.
        found = re.search(r'<h1 style="([^"]*)">(.*?)</h1><p style="([^"]*)">(.*?)</p><p [^>]*>Суть</p><p style="([^"]*)">', body(letter["html"]))
        self.assertIsNotNone(found)
        self.assertIn("font-size:36px", found.group(1))
        self.assertEqual(visible(found.group(2)), "Коллеги, с праздником вас!")
        self.assertIn("font-size:26px", found.group(3))
        self.assertEqual([visible(line) for line in found.group(4).split("<br>")], ["Пусть планы сбудутся!", "Спасибо за работу"])
        self.assertIn("font-size:20px", found.group(5))
        lines = letter["text"].split("\n")
        self.assertEqual(lines[2:6], ["Коллеги, с праздником вас!", "Пусть планы сбудутся!", "Спасибо за работу", ""])
        # Страница: первая фраза - единственный главный заголовок, остальные строки под ней, заголовок обзора - вторым уровнем.
        top = page[page.index('<div class="intro">'):page.index('<nav class="bento"')]
        order = [top.index(mark) for mark in ('<h1 class="hello">', '<p class="wishes">', '<p class="label">Суть</p>', '<h2 class="about">', '<p class="essence">')]
        self.assertEqual(order, sorted(order))
        self.assertEqual(visible(re.search(r'<h1 class="hello">(.*?)</h1>', top).group(1)), "Коллеги, с праздником вас!")
        self.assertEqual([visible(line) for line in re.search(r'<p class="wishes">(.*?)</p>', top).group(1).split("<br>")],
                         ["Пусть планы сбудутся!", "Спасибо за работу"])
        # Приветствие из одной фразы: строк под заголовком нет.
        one = render.build(EXAMPLE)[1]
        self.assertIn('<h1 class="hello">', one)
        self.assertNotIn('<p class="wishes">', one)
        # Без приветствия главный заголовок страницы - заголовок обзора, а суть - самая крупная фраза письма.
        plain = copy.deepcopy(EXAMPLE)
        del plain["greeting"]
        _, page, letter = render.build(plain)
        self.assertNotIn("<h1", body(letter["html"]))
        self.assertRegex(body(letter["html"]), r'>Суть</p><p style="[^"]*font-size:26px')
        self.assertRegex(page, r"<h1>Пример заголовка страницы")
        self.assertNotIn('class="about"', page[page.index('<div class="intro">'):])

    def test_long_word_in_the_greeting_is_refused(self):
        # Первая фраза стоит шрифтом 36 px, остальные - 26 px: длинное слово на телефоне не поместится в строку.
        loud = copy.deepcopy(EXAMPLE)
        loud["greeting"] = "Коллеги, поздравительнейшее слово"
        self.refused(loud, 'greeting: слово "поздравительнейшее" длиннее 12 знаков')
        calm = copy.deepcopy(EXAMPLE)
        calm["greeting"] = "Коллеги, привет! Высокопроизводительного года"
        self.refused(calm, 'greeting: слово "Высокопроизводительного" длиннее 16 знаков')
        fine = copy.deepcopy(EXAMPLE)
        fine["greeting"] = "Коллеги, привет! Пусть сотрудничество растет"
        render.build(fine)

    def test_last_row_of_the_page_map_is_filled_to_the_edge(self):
        def classes(issue: dict) -> list[str]:
            return re.findall(r'<a class="(tile[^"]*)"', render.build(issue)[1])

        # В образце две малые плитки стоят рядом с большой: свободного места в ряду нет.
        self.assertEqual(classes(copy.deepcopy(EXAMPLE)), ["tile tile-hero", "tile", "tile tile-figure"])
        more = [{"title": f"Пункт {n}", "text": f"Текст пункта ([источник](https://example.com/{n}))."} for n in range(3, 6)]
        # Пять пунктов и цифра: пятая малая плитка одна в ряду под большой и занимает весь ряд.
        five = copy.deepcopy(EXAMPLE)
        five["items"] += more
        del five["closing"]
        self.assertEqual(classes(five)[-1], "tile tile-figure tile-w4")
        # Со словом автора малых плиток шесть: в последнем ряду две, вторая занимает три колонки из четырех.
        six = copy.deepcopy(EXAMPLE)
        six["items"] += more
        self.assertEqual(classes(six)[-2:], ["tile tile-figure", "tile tile-w3"])
        # Три пункта без цифры: третья плитка одна в своем ряду рядом с большой и занимает обе колонки.
        three = copy.deepcopy(EXAMPLE)
        three["items"] = [{key: value for key, value in item.items() if key != "figure"} for item in three["items"]] + more[:1]
        del three["closing"]
        self.assertEqual(classes(three), ["tile tile-hero", "tile", "tile"])
        four = copy.deepcopy(three)
        four["items"] += more[1:2]
        self.assertEqual(classes(four)[-1], "tile tile-w2")
        # На телефоне карта в одну колонку, поэтому ширина плитки задана только для широкого экрана.
        page = render.build(five)[1]
        self.assertIn("@media (min-width:640px){.tile-w2{grid-column:span 2}.tile-w3{grid-column:span 3}.tile-w4{grid-column:span 4}}", page)

    def test_optional_parts_can_be_absent(self):
        bare = {key: copy.deepcopy(EXAMPLE[key]) for key in ("kind", "period", "edition", "subject", "summary")}
        bare["items"] = [{"title": "Пункт", "text": "Текст пункта ([источник](https://example.com/one))."}]
        issue, page, letter = render.build(bare)
        self.assertEqual(issue["name"], "AI-радар")
        self.assertEqual(re.findall(r'href="([^"]+)"', letter["html"]), [URL])
        for anchor in ("closing", "invite", "limits", "figure"):
            self.assertNotIn(f'id="{anchor}"', page)
        # Без коротких слов у пунктов карты сути в письме нет, в шапке страницы стоит сам период.
        self.assertNotIn("border-top:2px solid", letter["html"])
        self.assertIn("1 января - 29 декабря 2026", visible(page))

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
