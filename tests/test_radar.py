"""Тесты еженедельного AI-радара: сборщик radar/render.py и шлюз deploy/radar_gateway.py.

    python3 -m unittest discover -s tests -p 'test_*.py'
"""

from __future__ import annotations

import copy
import html
import importlib.util
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


render = load("radar_render", ROOT / "radar" / "render.py")
gateway = load("radar_gateway", ROOT / "deploy" / "radar_gateway.py")
chromium = load("chromium_probe", ROOT / "tests" / "chromium.py")
EXAMPLE = json.loads((ROOT / "radar" / "example-issue.json").read_text(encoding="utf-8"))
URL = "https://nowater.tech/AI-radar/Avito/Goods/17.11-23.11.26"


def visible(markup: str) -> str:
    """Текст, который видит читатель: без тегов, с раскрытыми сущностями, пробелы схлопнуты."""
    inline = re.sub(r"</?(?:a|strong|span)\b[^>]*>", "", markup)  # ссылка и выделение не рвут фразу
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", inline)))


# Замер карты выпуска на готовой странице в Chromium: что шире экрана, что вышло за строку плитки, какая строка
# метки или подписи начинается с дефиса. Как идет замер и когда тест пропускается, сказано в tests/chromium.py.
MAP_WIDTHS = [320, 390, 475, 639, 640, 641, 700, 720, 760, 800, 818, 900, 930, 959, 960, 961, 1000, 1100, 1159, 1180, 1440]
# Заголовки замеряются на каждой ширине телефона и на нескольких экранах шире.
HEAD_WIDTHS = [*range(320, 431), 480, 600, 639, 640, 768, 959, 960, 1024, 1180, 1440]
MAP_PROBE = r"""
function probe() {
  const doc = document.documentElement;
  const round = (x) => Math.round(x * 100) / 100;
  // Строки текста: знак за знаком, строка определяется по вертикали знака.
  function lines(el) {
    const out = [];
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    let node;
    while ((node = walker.nextNode())) {
      for (let i = 0; i < node.nodeValue.length; i++) {
        range.setStart(node, i);
        range.setEnd(node, i + 1);
        const rect = range.getClientRects()[0];
        if (!rect || (rect.width === 0 && /\s/.test(node.nodeValue[i]))) continue;
        const middle = (rect.top + rect.bottom) / 2;
        let line = out.find((x) => middle > x.top && middle < x.bottom);
        if (!line) out.push(line = { top: rect.top, bottom: rect.bottom, right: rect.right, text: '' });
        line.text += node.nodeValue[i];
        line.right = Math.max(line.right, rect.right);
      }
    }
    return out.sort((a, b) => a.top - b.top);
  }
  const bento = document.querySelector('.bento');
  const row = {
    wide: doc.scrollWidth - doc.clientWidth,
    columns: bento ? getComputedStyle(bento).gridTemplateColumns.split(' ').length : 0,
    tiles: 0, out: [], dash: [], figure: null,
  };
  for (const tile of document.querySelectorAll('.bento .tile')) {
    row.tiles += 1;
    const box = tile.getBoundingClientRect();
    const style = getComputedStyle(tile);
    const edge = box.right - parseFloat(style.paddingRight) - parseFloat(style.borderRightWidth);
    for (const part of tile.querySelectorAll('.tag, .t, .d, .v, .n')) {
      const found = lines(part);
      const right = Math.max(part.matches('.tag') ? part.getBoundingClientRect().right : -1e9, ...found.map((x) => x.right));
      if (right - edge > 0.5) row.out.push({ part: part.className, over: round(right - edge), text: part.textContent.slice(0, 40) });
      if (part.matches('.tag, .d')) found.slice(1).forEach((x) => { if (/^\s*-/.test(x.text)) row.dash.push(x.text.slice(0, 40)); });
      if (part.matches('.v')) row.figure = round(parseFloat(getComputedStyle(part).fontSize));
    }
  }
  return row;
}
"""


def fields(issue: dict) -> list[str]:
    """Все тексты выпуска по абзацам, как их видит читатель."""
    main = issue["main_signal"]
    texts = [issue["subject"], issue["summary"], issue.get("limits", ""), main["title"]]
    texts += [main[key] for key in ("what", "why", "product", "question")]
    for signal in issue["signals"]:
        texts += [signal[key] for key in ("title", "text", "contour", "feature") if signal.get(key)]
    for row in issue["table"]:
        texts += list(row.values())
    for item in issue["noise"]:
        texts += [item] if isinstance(item, str) else list(item.values())
    return [part.strip() for text in texts for part in render._visible(text).split("\n") if part.strip()]


class RenderTest(unittest.TestCase):
    def test_example_gives_period_url_and_letter(self):
        issue = render.check(EXAMPLE)
        self.assertEqual(issue["slug"], "17.11-23.11.26")
        self.assertEqual(issue["url"], URL)
        letter = render.mail(issue)
        self.assertIn(URL, letter["html"])
        self.assertIn(URL, letter["text"])
        self.assertTrue(letter["text"].rstrip().endswith("Виктория Уткина\nNOWATER.TECH"))

    def test_page_carries_the_issue_word_for_word(self):
        # Страница - полный выпуск: каждый абзац каждого поля стоит на ней целиком, со ссылками.
        page = visible(render.page(render.check(EXAMPLE)))
        for part in fields(EXAMPLE):
            self.assertIn(re.sub(r"\s+", " ", part), page)
        for address in ("https://example.com/source", "https://example.com/second", "https://example.com/third", "https://example.com/noise"):
            self.assertIn(f'href="{address}"', render.page(render.check(EXAMPLE)))

    def test_letter_takes_its_words_from_the_issue(self):
        # Письмо короче выпуска, но своих слов в текст не добавляет: каждая его фраза стоит в выпуске.
        issue = render.check(EXAMPLE)
        corpus = " ".join(re.sub(r"\s+", " ", render._visible(render.SOURCE_BRACKETS.sub("", part))) for part in fields(EXAMPLE))
        corpus += " " + " ".join([EXAMPLE["figure"]["value"], EXAMPLE["figure"]["caption"], EXAMPLE["figure"]["note"]])
        corpus += " " + " ".join([EXAMPLE["main_signal"]["short"]] + [s["short"] for s in EXAMPLE["signals"]])
        content = render._letter(issue)
        pieces = [content["essence"], *content["figure"].values(), *content["main"].values(), *(short for _, short in content["map"])]
        for signal in content["signals"]:
            pieces += [signal["title"], signal["text"], signal["question"]]
        shown = visible(render.mail(issue)["html"])
        for piece in filter(None, pieces):
            self.assertIn(piece, corpus)
            # В верстке у фразы нет кавычек вокруг и точки в конце, слова те же.
            self.assertIn(render._display(piece).replace('"', ""), shown)

    def test_letter_is_first_level_of_the_pyramid(self):
        issue = render.check(EXAMPLE)
        markup = render.mail(issue)["html"]
        shown = visible(markup)
        for expected in ("NOWATER.TECH", render.BG, render.ACCENT, 'lang="ru"', "Весь выпуск на сайте"):
            self.assertIn(expected, markup)
        # Порядок: шапка, суть, карта сути, главный сигнал с цифрой и вопросом, остальные сигналы, кнопка, подпись.
        self.assertRegex(shown, r"NOWATER\.TECH AI-радар Выпуск 1 17-23 ноября 1 минута чтения Суть Пример сути недели одной фразой о том, "
                                r"что меняется в поведении платящих селлеров 01 Опора первая 02 Опора вторая 03 Опора третья 01 Пример главного сигнала")
        self.assertIn("Цифра недели от 4 990 рублей настройка у стороннего сервиса Пример фразы выпуска о том, что эта цифра значит для продавца "
                      "Возможный вопрос клиенту Одна готовая формулировка вопроса для менеджера?", shown)
        self.assertIn("Еще 2 сигнала недели 02 Пример короткого сигнала со ссылкой в тексте Суть практики в 1-2 предложениях. "
                      "Возможный вопрос клиенту Второй вопрос клиенту?", shown)
        self.assertTrue(shown.rstrip().endswith("Весь выпуск на сайте → Виктория Уткина NOWATER.TECH"))
        # В письме одна ссылка - кнопка на страницу выпуска.
        self.assertEqual(re.findall(r'href="([^"]+)"', markup), [URL])
        # Второго и третьего уровня в письме нет: вторых абзацев, источников, идей фич, таблицы, шума, оговорок.
        for absent in ("читается на странице", "example.com", "Профи-ресейлеры", "Идея фичи", "шум", "Шум", "Пример ограничений", "Вывод", "<th"):
            self.assertNotIn(absent, markup)
        # Почта: только таблицы разметки, без картинок, скриптов и современной сетки.
        tables = re.findall(r"<table\b[^>]*>", markup)
        self.assertTrue(tables)
        self.assertTrue(all('role="presentation"' in tag for tag in tables))
        for forbidden in ("<img", "<script", "display:flex", "display:grid", "var(--"):
            self.assertNotIn(forbidden, markup)
        self.assertLess(len(markup.encode("utf-8")), 80 * 1024)

    def test_letter_is_clean_for_the_eye(self):
        # Знаки, которые служили строке в файле, заменяет верстка. Серого текста нет.
        issue = copy.deepcopy(EXAMPLE)
        issue["signals"][0]["text"] = 'После выбора "не то" покупателю предлагают "передумал" ([источник](https://example.com/second)).'
        markup = render.mail(render.check(issue))["html"]
        letter = markup[markup.index("<table", markup.index("max-width:600px")):]
        shown = visible(letter)
        for mark in (":", '"', "·", " / ", ";"):
            self.assertNotIn(mark, shown)
        self.assertIn('После выбора <strong style="font-weight:700;">не&nbsp;то</strong> покупателю предлагают <strong style="font-weight:700;">передумал</strong>.', letter)
        # Подпись стоит на своей строке, текст начинается с новой.
        self.assertRegex(letter, r">Возможный вопрос клиенту</p><p [^>]*>Одна готовая формулировка вопроса для&nbsp;менеджера\?</p>")
        self.assertRegex(letter, r">Суть</p><p [^>]*>Пример сути недели[^<]*селлеров</p>")
        # Три цвета текста: светлый, розовый и темный на розовой заливке.
        self.assertEqual(set(re.findall(r"(?<![-\w])color:(#[0-9A-Fa-f]{6})", letter)), {render.INK, render.ACCENT, render.BG})
        sizes = set(int(x) for x in re.findall(r"font-size:(\d+)px", letter)) - {0}
        self.assertEqual(sizes, {13, 17, 20, 26, 36})

    def test_typograph_keeps_short_words_and_numbers_with_their_neighbours(self):
        # Предлог не остается в конце строки, число не отрывается от слова, слово с дефисом не рвется.
        self.assertEqual(render._typo("Тариф от 4 990 рублей в месяц"), "Тариф от&nbsp;4&nbsp;990&nbsp;рублей в&nbsp;месяц")
        self.assertEqual(render._typo("с 1 января 2027 и далее"), "с&nbsp;1&nbsp;января&nbsp;2027 и&nbsp;далее")
        self.assertEqual(render._typo("Допуск ИИ-агентов к чатам"),
                         'Допуск <span style="white-space:nowrap;">ИИ-агентов</span> к&nbsp;чатам')
        # В заголовке два последних слова стоят вместе: одно слово на строке не повисает.
        self.assertEqual(render._typo("Площадки забирают возврат себе", tail=True), "Площадки забирают возврат&nbsp;себе")
        # Длинную пару слов типограф не связывает: она не поместится в строку заголовка на узком телефоне.
        self.assertEqual(render._typo("Площадки забирают оформление возврата", tail=True), "Площадки забирают оформление возврата")
        # Адрес ссылки и слова выпуска типограф не меняет.
        issue = copy.deepcopy(EXAMPLE)
        issue["main_signal"]["why"] = "Продавцы читают [обзор в журнале](https://example.com/v-go/a-b?x=1) и меняют цены."
        page = render.page(render.check(issue))
        self.assertIn('href="https://example.com/v-go/a-b?x=1"', page)
        self.assertIn(">обзор в&nbsp;журнале</a> и&nbsp;меняют цены.", page)
        letter = render.mail(render.check(EXAMPLE))
        self.assertNotIn("&nbsp;", letter["text"])
        self.assertNotIn("\u00a0", letter["text"])

    def test_typograph_keeps_the_dash_with_the_word_before_it(self):
        # Тире в выпуске записано как дефис с пробелами. Строка с него не начинается: пробел перед тире
        # неразрывный, пробел после него обычный, поэтому строка переносится только после тире.
        self.assertEqual(render._typo("довод для покупателя - Etsy закрепила право"),
                         "довод для&nbsp;покупателя&nbsp;- Etsy закрепила право")
        self.assertEqual(render._typo("раз - два - три"), "раз&nbsp;- два&nbsp;- три")
        # Дефис без пробелов - не тире: диапазон чисел, слово с дефисом и минус перед числом остаются как были.
        self.assertEqual(render._typo("14-20 декабря"), "14-20&nbsp;декабря")
        self.assertEqual(render._typo("6-8 фунтов"), "6-8&nbsp;фунтов")
        self.assertEqual(render._typo("мороз -5 градусов"), "мороз -5&nbsp;градусов")
        self.assertEqual(render._typo("Допуск ИИ-агентов - риск"),
                         'Допуск <span style="white-space:nowrap;">ИИ-агентов</span>&nbsp;- риск')
        # Перед дефисом в начале строки слова нет, дефис в конце строки стоит не между пробелами: оба как были.
        self.assertEqual(render._typo("- пункт списка"), "- пункт списка")
        self.assertEqual(render._typo("слово -"), "слово -")
        # Связку длиннее 16 знаков типограф не собирает: в строку заголовка на телефоне 320 px она не поместится,
        # и письмо станет шире экрана. Длина считается вместе с предлогом, который уже привязан к слову.
        self.assertEqual(render._typo("довод для покупателей - Etsy"), "довод для&nbsp;покупателей - Etsy")
        self.assertEqual(render._typo("продавцы профессиональные - нет"), "продавцы профессиональные - нет")
        # В абзаце строка длиннее строки заголовка: там связка с тире может быть до 20 знаков.
        self.assertEqual(render._rich("Продвижение и автоматизация - аналитика спроса"),
                         "Продвижение и&nbsp;автоматизация&nbsp;- аналитика спроса")
        self.assertEqual(render._rich("запросы с 15.10 по 14.11.2026 - это рост"),
                         "запросы с&nbsp;15.10&nbsp;по&nbsp;14.11.2026 - это рост")
        # Там, где строка короче строки заголовка, правило отключается.
        self.assertEqual(render._typo("30 ноября - 6 декабря", dash=0), "30&nbsp;ноября - 6&nbsp;декабря")
        # Два последних слова строки считаются вместе с тире: короткая связка стоит целиком, длинная делится после тире.
        self.assertEqual(render._typo("Цена - итог", tail=True), "Цена&nbsp;-&nbsp;итог")
        self.assertEqual(render._typo("Возврат - не убыток", tail=True), "Возврат&nbsp;- не&nbsp;убыток")
        # Тире, которое не привязано к слову перед ним, не привязывается и к слову после: иначе строка с него начнется.
        self.assertEqual(render._typo("продавцы профессиональные - нет", tail=True), "продавцы профессиональные - нет")
        # Тире после ссылки остается со ссылкой, тире перед ссылкой - со словом перед ним.
        linked = render._rich("По данным [обзора](https://example.com/a-b) - это рост, а итог - [в таблице](https://example.com/c).")
        self.assertIn(">обзора</a>&nbsp;- это рост, а&nbsp;итог&nbsp;- <a ", linked)
        self.assertIn('href="https://example.com/a-b"', linked)
        # Слово перед тире считается целиком, даже если оно началось в ссылке: скобка после ссылки - его часть.
        closed = render._rich("Рост заметен ([обзор площадки, 16.12.2026](https://example.com/a)) - это видно по тарифам.")
        self.assertIn(">обзор площадки, 16.12.2026</a>)&nbsp;- это видно", closed)
        long = render._rich("Данные [marketplacepulse.example.com](https://marketplacepulse.example.com) - за квартал.")
        self.assertIn(">marketplacepulse.example.com</a> - за&nbsp;квартал.", long)

    def test_dash_rule_in_the_letter_and_on_the_page(self):
        issue = copy.deepcopy(EXAMPLE)
        issue["period"] = {"start": "2026-11-30", "end": "2026-12-06"}
        issue["subject"] = "Довод покупателя - у площадки"
        issue["summary"] = "ИИ забирает у продавца довод для покупателя - Etsy закрепила право учить модели на фото магазинов"
        issue["main_signal"]["title"] = "Etsy учит модели на фото продавцов - без их согласия"
        issue["main_signal"]["why"] = "Затронуты продвижение и автоматизация - два контура, где продавец платит за результат."
        issue["main_signal"]["short"] = "Довод - охват"
        issue["figure"]["caption"] = "активных продавцов Etsy - за третий квартал"
        clean = render.check(issue)
        letter, page = render.mail(clean), render.page(clean)
        # Письмо: суть, заголовок, абзац и подпись цифры недели.
        self.assertRegex(letter["html"], r"font-size:26px[^>]*>ИИ забирает у&nbsp;продавца довод для&nbsp;покупателя&nbsp;- Etsy закрепила")
        self.assertIn("на&nbsp;фото продавцов&nbsp;- без&nbsp;их&nbsp;согласия</h1>", letter["html"])
        self.assertIn(">Затронуты продвижение и&nbsp;автоматизация&nbsp;- два контура,", letter["html"])
        self.assertIn(">активных продавцов Etsy&nbsp;- за&nbsp;третий квартал</p>", letter["html"])
        # В шапке письма и в плитке карты сути тире не привязано: связка в эти ячейки на телефоне 320 px не помещается.
        self.assertRegex(letter["html"], r'<td width="100%" align="center" valign="top"[^>]*>30&nbsp;ноября - 6&nbsp;декабря</td>')
        self.assertIn(">Довод - охват</p>", letter["html"])
        # Слова письма те же, в текстовой версии неразрывных пробелов нет.
        self.assertIn("довод для покупателя - Etsy закрепила право", visible(letter["html"]))
        self.assertIn("довод для покупателя - Etsy закрепила право", letter["text"])
        self.assertNotIn("\u00a0", letter["text"])
        # Страница: главный заголовок, суть, абзац, цифра недели, список шума.
        self.assertIn("<h1>Довод покупателя&nbsp;- у&nbsp;площадки</h1>", page)
        self.assertIn('<p class="essence">ИИ забирает у&nbsp;продавца довод для&nbsp;покупателя&nbsp;- Etsy закрепила', page)
        self.assertIn("<p>Затронуты продвижение и&nbsp;автоматизация&nbsp;- два контура,", page)
        self.assertIn("<p>Контур&nbsp;- Доверие и&nbsp;защита сделок, идея фичи&nbsp;- одной строкой.</p>", page)
        self.assertIn('<p class="caption">активных продавцов Etsy&nbsp;- за&nbsp;третий квартал</p>', page)
        self.assertIn("<strong>Пример темы в два поля</strong>&nbsp;- разовый случай", page)
        # В плитке цифры недели тире тоже остается со словом перед ним. До 01.01.2027 оно не было привязано:
        # строка этой плитки на экране 640 px была 99 px. Теперь строка малой плитки не уже 175 px.
        self.assertIn('<span class="d">активных продавцов Etsy&nbsp;- за&nbsp;третий квартал</span>', page)
        self.assertIn("довод для покупателя - Etsy закрепила право", visible(page))
        # Главный заголовок страницы набран крупнее заголовка письма: связку длиннее 12 знаков он не держит.
        issue["subject"] = "Довод для покупателя - у площадки"
        self.assertIn("<h1>Довод для&nbsp;покупателя - у&nbsp;площадки</h1>", render.page(render.check(issue)))

    def test_letter_head_lines_up_with_the_edges(self):
        # Сведения о выпуске стоят по краям письма: первое слева, последнее справа, как знак и название над ними.
        letter = render.mail(render.check(EXAMPLE))["html"]
        self.assertRegex(letter, r'<td align="left" valign="top"[^>]*>Выпуск&nbsp;1</td>')
        self.assertRegex(letter, r'<td width="100%" align="center" valign="top"[^>]*>17-23&nbsp;ноября</td>')
        self.assertRegex(letter, r'<td align="right" valign="top"[^>]*>1&nbsp;минута&nbsp;чтения</td>')
        # Среднее сведение может перенестись: длинный период не выталкивает строку за край узкого телефона.
        self.assertNotRegex(letter, r'<td width="100%"[^>]*white-space:nowrap')
        # Строка превью идет без хвоста невидимых символов.
        self.assertNotIn("&#847;", letter)
        self.assertNotIn("&zwnj;", letter)

    def test_long_paragraph_gives_its_first_sentence_without_sources(self):
        issue = copy.deepcopy(EXAMPLE)
        long = ("По данным одного источника, ассистент предлагает покупателю два варианта без загрузки фото "
                "([Источник, 15.11.2026](https://example.com/a), [обзор](https://example.com/b)), площадка механику не подтвердила. "
                + "Второе предложение стоит на странице и в письмо не идет, потому что абзац длинный и упаковщик его не разбил на части. " * 2)
        issue["signals"][0]["text"] = long.strip()
        shown = visible(render.mail(render.check(issue))["html"])
        self.assertIn("варианта без загрузки фото, площадка механику не подтвердила.", shown)
        self.assertNotIn("Второе предложение", shown)
        # Сокращение не рвет фразу на сокращениях вроде "тыс." и "т.е."
        issue["signals"][0]["text"] = ("Продавцы платят от 5 тыс. Рублей в месяц, т.е. Сумма заметная для малого бизнеса, и это подтверждает "
                                       "[источник](https://example.com/a). " + "Вторая фраза длинного абзаца остается на странице выпуска. " * 4).strip()
        shown = visible(render.mail(render.check(issue))["html"])
        self.assertIn("т.е. Сумма заметная для малого бизнеса, и это подтверждает источник.", shown)
        self.assertNotIn("Вторая фраза", shown)

    def test_letter_without_optional_parts_still_builds(self):
        # Нет цифры, нет слов для карты, строк таблицы не столько, сколько сигналов: письмо собирается без этих блоков.
        issue = copy.deepcopy(EXAMPLE)
        issue["table"] = issue["table"][:1]
        issue.pop("figure")
        issue["signals"][1].pop("short")
        shown = visible(render.mail(render.check(issue))["html"])
        self.assertNotIn("Цифра недели", shown)
        self.assertNotIn("Опора первая", shown)
        self.assertEqual(shown.count("Возможный вопрос клиенту"), 1)
        # Нечетное число плиток: последняя встает во всю ширину.
        odd = render.mail(render.check(EXAMPLE))["html"]
        self.assertEqual(odd.count(f'<td width="50%" bgcolor="{render.PANEL}"'), 2)
        self.assertEqual(odd.count(f'<td colspan="2" bgcolor="{render.PANEL}"'), 1)

    def test_signal_can_carry_its_own_question_when_table_has_extra_rows(self):
        # В таблице на строку больше, чем сигналов: по порядку строк вопрос не найти, он задан у сигнала.
        issue = copy.deepcopy(EXAMPLE)
        issue["table"].append({**issue["table"][-1], "signal": "Сигнал только для таблицы", "question": "Вопрос только из таблицы?"})
        without = visible(render.mail(render.check(issue))["html"])
        self.assertEqual(without.count("Возможный вопрос клиенту"), 1)
        for signal, row in zip(issue["signals"], issue["table"][1:]):
            signal["question"] = row["question"]
        shown = visible(render.mail(render.check(issue))["html"])
        self.assertEqual(shown.count("Возможный вопрос клиенту"), 1 + len(issue["signals"]))
        self.assertNotIn("Вопрос только из таблицы", shown)
        # Вопрос, которого нет в таблице, не попал бы на страницу: сборщик его не принимает.
        issue["signals"][0]["question"] = "Вопрос, которого нет в таблице?"
        with self.assertRaises(render.IssueError):
            render.check(issue)

    def test_page_follows_the_page_rules(self):
        # Решение Виктории от 15.12.2026: страница сверстана по правилам страницы разбора из скилла trend-radar-web
        # (исследования ноября 2026): карта выпуска плитками, липкое оглавление, колонка чтения, источники списком.
        clean = render.check(EXAMPLE)
        page = render.page(clean)
        # Первый экран: один главный заголовок, суть, карта выпуска. Главный сигнал - большая плитка.
        self.assertEqual(len(re.findall(r"<h1[ >]", page)), 1)
        same = copy.deepcopy(EXAMPLE); same["subject"] = same["main_signal"]["title"]
        self.assertEqual(len(re.findall(r"<h1[ >]", render.page(render.check(same)))), 1)
        self.assertIn('<a class="tile tile-hero" href="#main">', page)
        for n in range(2, 2 + len(EXAMPLE["signals"])):
            self.assertIn(f'<a class="tile" href="#signal-{n}">', page)
        self.assertIn('<a class="tile tile-figure" href="#figure">', page)
        # Плитка растягивается на две колонки только на широком экране: на узком это ломает правый край сетки.
        css = page[page.index("<style>"):page.index("</style>")]
        self.assertNotIn("span 2", css[:css.index("@media (min-width:640px)")])
        # Оглавление ведет к каждому разделу, номер пункта не задевает слова заголовка, колонка чтения до 68 знаков.
        for anchor in ("main", "signal-2", "signal-3", "product", "noise", "sources"):
            self.assertIn(f'<li><a href="#{anchor}"><span class="k">', page)
        self.assertNotIn(".toc a span{", css)
        self.assertIn(".read{max-width:68ch", css)
        # Полоса прогресса чтения - только если браузер умеет и человек не просил меньше движения.
        self.assertIn("@supports (animation-timeline:scroll()){@media (prefers-reduced-motion:no-preference)", css)
        # Сводная таблица карточками, вопрос клиенту у каждого сигнала, источники нумерованным списком без повторов.
        self.assertNotIn("<table", page)
        self.assertEqual(page.count('<article class="row">'), len(EXAMPLE["table"]))
        self.assertIn(f'<dt>{render.LABELS["col_segment"]}</dt>', page)
        self.assertEqual(page.count('class="panel ask"'), 1 + len(EXAMPLE["signals"]))
        sources = page[page.index('<ol class="src">'):]
        hrefs = re.findall(r'href="([^"]+)"', sources[:sources.index("</ol>")])
        self.assertEqual(len(hrefs), len(set(hrefs)))
        self.assertIn("https://example.com/source", hrefs)
        # Три цвета текста и фон: серого на странице для экрана нет.
        screen = page[:page.index("@media print")]
        colors = set(c.upper() for c in re.findall(r"(?<![-\w])color:(#[0-9A-Fa-f]{6})", screen))
        self.assertEqual(colors, {render.INK, render.ACCENT, render.BG})
        # Цифра недели и время чтения есть и на странице.
        self.assertIn('<div class="figure" id="figure">', page)
        self.assertRegex(visible(page), r"\d+ минут[аы]? чтения")

    def test_issue_map_stands_in_two_columns_before_four(self):
        # Решение Виктории от 01.01.2027: на экране 640-959 px карта выпуска стоит в две колонки, в четыре - с 960 px.
        # Раньше четыре колонки начинались с 640 px. Строка малой плитки на таком экране была 99 px: цифра недели
        # "от 4 990 рублей" выходила за край плитки, и страница выпуска 6 получала прокрутку вбок.
        page = render.page(render.check(EXAMPLE))
        css = page[page.index("<style>"):page.index("</style>")]
        two, four = css.index("@media (min-width:640px){.bento"), css.index("@media (min-width:960px){.bento")
        self.assertIn(".bento{grid-template-columns:repeat(2,1fr)}.tile-hero{grid-column:span 2;", css[two:four])
        self.assertNotIn("repeat(4,1fr)", css[:four])
        self.assertNotIn("grid-row", css[:four])
        self.assertTrue(css[four:].startswith("@media (min-width:960px){.bento{grid-template-columns:repeat(4,1fr)}.tile-hero{grid-row:span 2}}"))
        # Текст плитки переносится внутри плитки: слово длиннее строки делится по буквам. Рамка метки не шире строки.
        tile = re.search(r"\.tile\{[^}]*\}", css).group(0)
        for rule in ("min-width:0", "overflow-wrap:anywhere", "container-type:inline-size"):
            self.assertIn(rule, tile)
        tag = re.search(r"\.tag\{[^}]*\}", css).group(0)
        for rule in ("display:inline-block", "max-width:100%", "overflow-wrap:anywhere"):
            self.assertIn(rule, tag)
        # Цифра недели в узкой плитке меньше: 21% ширины строки плитки, от 32 до 48 px.
        # Браузер, который не знает единиц контейнера, берет первое значение - 48 px.
        self.assertIn(".tile .v{font-size:48px;font-size:clamp(32px,21cqi,48px);", css)

    def test_badge_line_does_not_start_with_a_dash(self):
        # Метка стоит в плитке карты, где строка короче всего. Строка метки не начинается с тире: конец слова
        # перед тире и само тире стоят в куске без переноса. Слова метки те же.
        self.assertEqual(render._tag("первоисточник - исследование компании"),
                         'первоисточ<span class="nb">ник&nbsp;-</span> исследование компании')
        self.assertEqual(render._tag("вывод о риске - из одного издания"), 'вывод о ри<span class="nb">ске&nbsp;-</span> из одного издания')
        # Дефис внутри слова: слово шире строки плитка делит по буквам, и такой перенос не встает перед дефисом.
        self.assertEqual(render._tag("ИИ-агент, бизнес-модель"), '<span class="nb">ИИ-</span>агент, биз<span class="nb">нес-</span>модель')
        # Метка без дефиса, дефис в начале и в конце метки и минус перед числом остаются как были.
        for plain in ("Пример метки: площадка, дата", "- пункт", "слово -", "мороз -5 градусов"):
            self.assertEqual(render._tag(plain), plain)
        # Текст метки экранирован.
        self.assertEqual(render._tag('<b> - "a&b"'), '<span class="nb">&lt;b&gt;&nbsp;-</span> &quot;a&amp;b&quot;')
        # Метка стоит и в плитке карты, и над заголовком сигнала в тексте страницы.
        issue = copy.deepcopy(EXAMPLE)
        badge = "первоисточник - исследование компании, которая продает оптимизацию карточек"
        issue["signals"][0]["badge"] = badge
        page = render.page(render.check(issue))
        marked = '<span class="tag">первоисточ<span class="nb">ник&nbsp;-</span> исследование компании, которая продает оптимизацию карточек</span>'
        self.assertIn(f'<span class="tags">{marked}</span>', page)
        self.assertIn(f'<p class="tags">{marked}</p>', page)
        self.assertIn(badge, visible(page))
        self.assertIn(".nb{white-space:nowrap}", page)

    def test_long_word_with_hyphen_can_wrap_in_a_small_tile(self):
        # Слову с дефисом перенос по дефису запрещен, и по буквам такое слово не делится. В малой плитке карты
        # запрет держится для слова до 12 знаков: слово длиннее может оказаться шире строки плитки и выйти за край.
        self.assertEqual(render._typo("Переход на ИИ-консультантов", compound=render.TILE_COMPOUND_LIMIT), "Переход на&nbsp;ИИ-консультантов")
        self.assertEqual(render._typo("Допуск ИИ-агентов к чатам", compound=render.TILE_COMPOUND_LIMIT),
                         'Допуск <span style="white-space:nowrap;">ИИ-агентов</span> к&nbsp;чатам')
        issue = copy.deepcopy(EXAMPLE)
        issue["main_signal"]["title"] = "Площадки готовят ИИ-консультантов"
        issue["signals"][0]["title"] = "Продавцы переходят на ИИ-консультантов"
        issue["signals"][1]["title"] = "Допуск ИИ-агентов к чатам"
        page = render.page(render.check(issue))
        self.assertIn('<span class="t">Продавцы переходят на&nbsp;ИИ-консультантов</span>', page)
        self.assertIn('<span class="t">Допуск <span style="white-space:nowrap;">ИИ-агентов</span> к&nbsp;чатам</span>', page)
        # В большой плитке слово стоит целиком, как раньше. В заголовке раздела связка предлога с этим словом шире
        # строки телефона: она стоит блоком, и кегль заголовка берется по ее ширине.
        self.assertIn('<span class="t">Площадки готовят <span style="white-space:nowrap;">ИИ-консультантов</span></span>', page)
        self.assertIn('<h2 style="--w:10.60">Продавцы переходят <span class="hold">на ИИ-консультантов</span></h2>', page)

    @unittest.skipUnless(shutil.which("node"), "нужен node")
    def test_issue_map_fits_the_screen_in_chromium(self):
        # Три дефекта страницы от 22.12.2026 видны только в браузере: страница шире экрана, текст за краем плитки,
        # строка метки с дефиса. Замер идет на примере выпуска и на выпуске с длинной меткой, длинными словами
        # и цифрой недели в крайней правой плитке.
        long = copy.deepcopy(EXAMPLE)
        long["signals"].append({**copy.deepcopy(long["signals"][1]), "title": "Мультиплощадочные продавцы торгуют с ИИ-консультантами"})
        long["signals"][0]["title"] = "Площадки проверяют подлинность маркированных товаров, доказательств нет"
        for signal in long["signals"]:
            signal["badge"] = "первоисточник - исследование компании, которая продает оптимизацию карточек"
        long["signals"][1]["badge"] = "объявление eBay UK и справка OpenAI, вывод о риске - из одного издания"
        long["figure"]["caption"] = "рекомендательных алгоритмов площадки - за третий квартал"
        long["table"].append(copy.deepcopy(long["table"][-1]))
        pages = {"example.html": render.page(render.check(EXAMPLE)), "long.html": render.page(render.check(long))}
        rows = chromium.measure(MAP_PROBE, MAP_WIDTHS, pages)
        self.assertEqual(len(rows), len(pages) * len(MAP_WIDTHS))
        for row in rows:
            with self.subTest(page=row["page"], width=row["width"]):
                self.assertEqual(row["tiles"], 5)
                self.assertEqual(row["columns"], 1 if row["width"] < 640 else 2 if row["width"] < 960 else 4)
                self.assertLessEqual(row["wide"], 0, "страница шире экрана")
                self.assertEqual(row["out"], [], "текст вышел за строку плитки")
                self.assertEqual(row["dash"], [], "строка метки или подписи начинается с дефиса")
                # Цифра недели меньше 48 px только в плитке со строкой уже 229 px: на экране 960-1158 px.
                self.assertEqual(row["figure"] < 48, 960 <= row["width"] <= 1158)

    def test_long_piece_of_a_heading_sets_its_font_size(self):
        # Решение Виктории от 01.01.2027: тема выпуска и заголовок сигнала на телефоне набраны кеглем, при котором
        # самое длинное слово и самая длинная связка входят в строку целиком. До этого тема "Мультиплощадочные
        # продавцы переходят на ИИ-консультантов" делала страницу шире экрана 320 px на 68 px.
        def h1(text: str) -> str:
            return render._heading(1, text, tail=True, dash=render.H1_DASH_LIMIT)

        def h2(text: str) -> str:
            return render._heading(2, text, tail=True)

        # Заголовок, все куски которого входят в строку телефона, собран как раньше.
        self.assertEqual(h1("Пример темы: один сдвиг недели до 10 слов"), "<h1>Пример темы: один сдвиг недели до&nbsp;10&nbsp;слов</h1>")
        self.assertEqual(h2("Продавцы отказываются от ИИ-ассистентов"),
                         '<h2>Продавцы отказываются от&nbsp;<span style="white-space:nowrap;">ИИ-ассистентов</span></h2>')
        self.assertEqual(h2("Покупатели из Санкт-Петербурга выбирают интернет-магазины"),
                         "<h2>Покупатели из&nbsp;Санкт-Петербурга выбирают интернет-магазины</h2>")
        # Слово шире строки стоит блоком с переносом по слогам. Связка стоит блоком, в нем пробел обычный и слово
        # может перенестись по дефису: так связка переносится, если не входит в строку и наименьшим кеглем.
        # Ширина самого длинного куска с запасом 3% идет в переменную --w, по ней браузер берет кегль.
        self.assertEqual(h1("Мультиплощадочные продавцы переходят на ИИ-консультантов"),
                         '<h1 style="--w:10.60"><span class="hold syl">Мультиплощадочные</span> продавцы переходят '
                         '<span class="hold">на ИИ-консультантов</span></h1>')
        self.assertEqual(h2("Клиентоориентированность площадок растет"),
                         '<h2 style="--w:14.07"><span class="hold syl">Клиентоориентированность</span> площадок&nbsp;растет</h2>')
        # Кегль темы крупнее кегля заголовка сигнала: та же связка в теме шире строки, в заголовке сигнала входит.
        self.assertEqual(h1("Площадки разом снижают комиссию"), '<h1 style="--w:9.56">Площадки разом <span class="hold">снижают комиссию</span></h1>')
        self.assertEqual(h2("Площадки разом снижают комиссию"), "<h2>Площадки разом снижают&nbsp;комиссию</h2>")
        # Разряды числа в блоке не разрываются. Тире в блоке остается со словом перед ним.
        self.assertEqual(h2("Площадки закрыли 10 000 мультиаккаунтов за неделю"),
                         '<h2 style="--w:11.83">Площадки закрыли <span class="hold">10&nbsp;000 мультиаккаунтов</span> за&nbsp;неделю</h2>')
        self.assertEqual(render._loosen("по&nbsp;маркетплейсам&nbsp;-"), "по маркетплейсам&nbsp;-")
        # Слово шире строки внутри связки - свой блок с переносом по слогам.
        self.assertEqual(h1("Торг идет не на маркетплейсах, а в мессенджерах"),
                         '<h1 style="--w:10.66">Торг идет <span class="hold">не на <span class="hold syl">маркетплейсах,</span></span> '
                         '<span class="hold">а в мессенджерах</span></h1>')
        self.assertEqual(h2("Площадки ищут ИИ-телекоммуникационных партнеров"),
                         '<h2 style="--w:13.81">Площадки ищут <span class="hold">ИИ-<span class="hold syl">телекоммуникационных</span></span> партнеров</h2>')
        # Текст заголовка экранирован, слова те же.
        escaped = h1('Клиентоориентированность & "сервис" <b>')
        self.assertEqual(escaped, '<h1 style="--w:14.07"><span class="hold syl">Клиентоориентированность</span> &amp; &quot;сервис&quot;&nbsp;&lt;b&gt;</h1>')
        self.assertEqual(visible(escaped).strip(), 'Клиентоориентированность & "сервис" <b>')
        for text in ("Мультиплощадочные продавцы переходят на ИИ-консультантов", "Торг идет не на маркетплейсах, а в мессенджерах",
                     "Площадки закрыли 10 000 мультиаккаунтов за неделю"):
            self.assertEqual(visible(h1(text)).replace("\u00a0", " ").strip(), text)
        # Ширина строки - сумма ширин знаков в долях кегля. Знак, которого нет в шрифте страницы, считается шириной в кегль.
        self.assertEqual(render._em("а"), render.GLYPH["а"] / render.GLYPH_EM)
        self.assertEqual(render._em("₽"), 1)
        self.assertAlmostEqual(render._em("Мультиплощадочные"), 10.1935)
        # Страница: заголовки собраны этим правилом, стили считают кегль от ширины экрана и переменной --w.
        issue = copy.deepcopy(EXAMPLE)
        issue["subject"] = "Мультиплощадочные продавцы переходят на ИИ-консультантов"
        issue["main_signal"]["title"] = "Клиентоориентированность площадок растет"
        issue["signals"][0]["title"] = "Площадки закрыли 10 000 мультиаккаунтов за неделю"
        page = render.page(render.check(issue))
        self.assertIn(h1(issue["subject"]) + '<p class="label">', page)
        self.assertIn(h2(issue["main_signal"]["title"]) + '<h3 class="label">', page)
        self.assertIn(h2(issue["signals"][0]["title"]) + '<p class="thesis">', page)
        css = page[page.index("<style>"):page.index("</style>")]
        self.assertIn("h1{margin:16px 0 0;max-width:max(20ch,calc(var(--w,0)*1em));"
                      "font-size:min(clamp(36px,5.6vw,68px),max(26px,calc((100vw - 40px)/var(--w,1))));line-height:1.04;font-weight:400}", css)
        self.assertIn("h2{margin:12px 0 0;font-size:min(clamp(28px,3.4vw,40px),max(22px,calc((100vw - 40px)/var(--w,1))));line-height:1.1;font-weight:400}", css)
        self.assertIn("h1,h2,h3{overflow-wrap:break-word}.hold{display:inline-block;max-width:100%}.syl{-webkit-hyphens:auto;hyphens:auto}", css)
        # Кегль считается от строки телефона: экран минус поля страницы по 20 px. Язык страницы назван: без него
        # браузер не переносит по слогам.
        self.assertIn("@media (max-width:639px){body{font-size:16px}.top-in,.wrap{padding-left:20px;padding-right:20px}", css)
        self.assertIn('<html lang="ru">', page)
        # На странице примера и в письме этих блоков нет: макет письма не меняется.
        for markup in (render.page(render.check(EXAMPLE)), render.mail(render.check(issue))["html"]):
            body = markup[markup.index("<body"):]
            self.assertNotIn("--w", body)
            self.assertNotIn('class="hold', body)

    def test_glyph_table_matches_the_page_font_in_chromium(self):
        # Ширину куска заголовка сборщик считает по таблице ширин знаков. Таблица верна, пока шрифт страницы тот же:
        # тест набирает каждый знак шрифтом страницы и сверяет ширину. При смене шрифта он покажет, что изменилось.
        words = ["Мультиплощадочные", "на\u00a0ИИ-консультантов", "Клиентоориентированность", "снижают\u00a0комиссию", "с\u00a0маркетплейсов",
                 "10\u00a0000\u00a0мультиаккаунтов", "Высококвалифицированными", "ИИ-телекоммуникационных", "API-интеграции", "Marketplace-2027"]
        rows = chromium.measure(chromium.FONT_PROBE, [1280], {"example.html": render.page(render.check(EXAMPLE))},
                                {"chars": "".join(render.GLYPH), "words": words})
        found = rows[0]
        self.assertEqual(len(found["chars"]), len(render.GLYPH))
        wrong = {ch: (render.GLYPH[ch], width) for ch, width in found["chars"].items() if abs(width - render.GLYPH[ch]) > 0.5}
        self.assertEqual(wrong, {}, "знак: ширина в таблице GLYPH и ширина в шрифте страницы")
        # Слово на экране не шире суммы ширин его знаков: шрифт только сдвигает соседние знаки, здесь - не больше чем на 7%.
        for word, width in zip(words, found["words"]):
            with self.subTest(word=word):
                self.assertLessEqual(width, render._em(word) + 0.002)
                self.assertGreater(width, render._em(word) * 0.93)

    def test_headings_fit_the_phone_screen_in_chromium(self):
        # Замер готовой страницы на каждой ширине экрана от 320 до 430 px и на нескольких экранах шире: страница
        # не шире экрана, строка заголовка не выходит за колонку, кегль равен расчету, а пока он выше наименьшего,
        # ни один кусок не переносится и ни одно слово не разделено.
        def issue(subject: str, main: str, *titles: str) -> dict:
            out = copy.deepcopy(EXAMPLE)
            out["subject"], out["main_signal"]["title"], out["table"][0]["signal"] = subject, main, main
            while len(out["signals"]) < len(titles):
                out["signals"].append(copy.deepcopy(out["signals"][1]))
                out["table"].append(copy.deepcopy(out["table"][-1]))
            for n, title in enumerate(titles):
                out["signals"][n]["title"], out["table"][n + 1]["signal"] = title, title
            return out

        cases = {
            "example": EXAMPLE,
            # Тема из постановки от 01.01.2027 и связки предлога со словом через дефис.
            "chain": issue("Мультиплощадочные продавцы переходят на ИИ-консультантов", "Мультиплощадочные продавцы торгуют с ИИ-консультантами",
                           "Площадки открывают кабинеты для ИИ-консультантов", "Покупатель выбирает товар без ИИ-консультантов, а не с ними",
                           "Площадки закрыли 10 000 мультиаккаунтов за неделю"),
            # Слова из 18-25 букв: на узком экране кегль упирается в наименьший, и слово переносится внутри своего блока.
            "word": issue("Высококвалифицированными продавцами управляет ИИ", "Клиентоориентированность площадок растет",
                          "Высококонкурентные категории закрывают для новичков", "Площадки ищут ИИ-телекоммуникационных партнеров",
                          "Частнопредпринимательская торговля уходит с площадок"),
            # Два последних слова темы и связки из нескольких предлогов и союзов.
            "pair": issue("Площадки разом снижают комиссию", "Торг идет не на маркетплейсах, а в мессенджерах",
                          "Продавцы торгуют и не на маркетплейсах, и не в мессенджерах", "Комиссия растет не для перекупщиков",
                          "Продавцы уходят с маркетплейсов в мессенджеры"),
        }
        pages = {f"{name}.html": render.page(render.check(data)) for name, data in cases.items()}
        rows = chromium.measure(chromium.HEAD_PROBE, HEAD_WIDTHS, pages)
        self.assertEqual(len(rows), len(pages) * len(HEAD_WIDTHS))
        self.assertEqual(chromium.heading_problems(rows, render), [])
        at = {(row["page"], row["width"]): row["heads"] for row in rows}
        # Страница примера: длинных кусков нет, кегль прежний - 36 px у темы и 28 px у заголовка сигнала.
        for head in at["example.html", 320]:
            self.assertEqual((head["w"], head["font"]), (0, {"h1": 36, "h2": 28, "h3": 20}[head["tag"]]))
        # Тема из постановки: на экране 320 px кегль 26,42 px и три строки, с экрана 422 px кегль прежний.
        theme = {width: at["chain.html", width][0] for width in (320, 360, 390, 421, 422, 430)}
        self.assertEqual([theme[width]["font"] for width in (320, 360, 390, 421, 422, 430)], [26.42, 30.19, 33.02, 35.94, 36, 36])
        self.assertEqual((theme[320]["lines"], theme[320]["blocks"]), (3, [1, 1]))
        # Слово из 24 букв в заголовке сигнала: до экрана 339 px кегль наименьший, 22 px, и слово перенесено внутри
        # своего блока. С экрана 340 px оно входит в строку целиком, с экрана 350 px кегль растет.
        long = {width: at["word.html", width][1] for width in (320, 339, 340, 349, 350)}
        self.assertEqual([(long[width]["font"], long[width]["blocks"]) for width in (320, 339, 340, 349, 350)],
                         [(22, [2]), (22, [2]), (22, [1]), (22, [1]), (22.03, [1])])
        self.assertEqual(long[320]["syllables"] + long[320]["letters"], 1)
        # Заголовок карточки сводной таблицы кегль не меняет: слово длиннее строки карточки делится по буквам
        # и за карточку не выходит.
        card = next(head for head in at["word.html", 320] if head["tag"] == "h3" and head["text"].startswith("Клиентоориентированность"))
        self.assertEqual((card["font"], card["letters"]), (20, 1))
        self.assertLessEqual(card["over"], 0.5)

    def test_page_keeps_sections_for_links(self):
        page = render.page(render.check(EXAMPLE))
        for anchor in ("main", "signals", "signal-2", "signal-3", "product", "noise"):
            self.assertIn(f'id="{anchor}"', page)

    def test_links_inside_text_stay_in_place_on_the_page(self):
        issue = render.check(EXAMPLE)
        link = '<a href="https://example.com/second" target="_blank" rel="noopener noreferrer"'
        self.assertIn(link + ">Пример второго источника, 20.11.2026</a>).", render.page(issue))
        # Правила текста не касаются адреса ссылки.
        changed = copy.deepcopy(EXAMPLE)
        changed["signals"][0]["text"] = "Суть ([источник](https://example.com/a;b?x=1—2))."
        render.check(changed)
        # Ссылка с ошибкой не превращается в текст молча.
        changed["signals"][0]["text"] = "Суть ([источник](https://example.com/a b))."
        with self.assertRaisesRegex(render.IssueError, "ссылка записана с ошибкой"):
            render.check(changed)

    def test_signal_needs_a_source_in_list_or_in_text(self):
        issue = copy.deepcopy(EXAMPLE)
        issue["signals"][0]["text"] = "Суть практики без единой ссылки."
        with self.assertRaisesRegex(render.IssueError, r"signals\[1\]\.sources: нужен хотя бы один источник"):
            render.check(issue)
        issue["signals"][0]["sources"] = [{"title": "Источник списком", "url": "https://example.com/list", "date": "2026-11-19"}]
        self.assertIn("Источник списком", render.page(render.check(issue)))

    def test_contour_and_feature_are_not_repeated_on_the_page(self):
        # У первого сигнала контур и идея стоят в самом абзаце, у второго - отдельными полями.
        self.assertEqual(render.page(render.check(EXAMPLE)).count("<strong>Контур Авито:</strong>"), 1)

    def test_edition_labels_and_badges_come_from_the_issue(self):
        issue = copy.deepcopy(EXAMPLE)
        issue.update(name="Слабые сигналы селлеров", number=6, labels={"question": "Вопрос для разговора"})
        clean = render.check(issue)
        letter, page = render.mail(clean), render.page(clean)
        shown = visible(letter["html"])
        self.assertIn("NOWATER.TECH Слабые сигналы селлеров Выпуск 6 17-23 ноября", shown)
        self.assertIn("NOWATER.TECH / Слабые сигналы селлеров / Выпуск 6 / 17-23 ноября", letter["text"])
        for where in (shown, letter["text"]):
            self.assertIn("Еще 2 сигнала недели", where)
            self.assertIn("Вопрос для разговора", where)
            self.assertNotIn(render.LABELS["question"], where)
        # Подпись блока стоит на своей строке. Прописными ее делает только оформление, слова в разметке те же.
        self.assertIn('<p class="label">Вопрос для разговора</p>', page)
        self.assertIn("NOWATER.TECH Слабые сигналы селлеров Выпуск 6 17-23 ноября 2026", visible(page))
        self.assertIn(f'<span class="tag">{EXAMPLE["main_signal"]["badge"]}</span>', page)
        self.assertNotIn(render.LABELS["question"], visible(page))
        issue["labels"] = {"unknown": "Подпись"}
        with self.assertRaisesRegex(render.IssueError, "labels.unknown"):
            render.check(issue)
        issue["labels"], issue["number"] = {}, "шесть"
        with self.assertRaisesRegex(render.IssueError, "number"):
            render.check(issue)

    def test_own_words_of_the_letter_are_polite(self):
        # Свои слова сборщика - знак, время чтения, подпись на кнопке и подпись автора. Без команд читателю.
        shown = visible(render.mail(render.check(EXAMPLE))["html"])
        self.assertIn("Весь выпуск на сайте", shown)
        for harsh in ("Открыть", "Разобрать", "Читать", "Нажмите", "Перейти", "Подробнее"):
            self.assertNotIn(harsh, shown)

    def test_letter_is_escaped(self):
        issue = copy.deepcopy(EXAMPLE)
        issue["main_signal"]["why"] = "Продавец пишет <script>alert(1)</script> в описании"
        markup = render.mail(render.check(issue))["html"]
        self.assertNotIn("<script", markup)
        self.assertIn("&lt;script&gt;", markup)

    def test_line_break_starts_a_paragraph_and_letter_takes_the_first(self):
        issue = copy.deepcopy(EXAMPLE)
        issue["main_signal"]["why"] = "Первый абзац о сегменте.\nВторой абзац о гипотезе."
        clean = render.check(issue)
        self.assertIn("<p>Первый абзац о&nbsp;сегменте.</p><p>Второй абзац о&nbsp;гипотезе.</p>", render.page(clean))
        letter = render.mail(clean)
        self.assertEqual(letter["html"].count("абзац о"), 1)
        self.assertIn("Первый абзац о сегменте.", letter["text"])
        self.assertNotIn("Второй абзац", letter["text"])

    def test_preheader_is_optional(self):
        issue = copy.deepcopy(EXAMPLE)
        issue.pop("preheader", None)
        self.assertIn('aria-hidden="true">Пример сути недели одной фразой', render.mail(render.check(issue))["html"])
        issue["preheader"] = "Своя строка превью для списка писем"
        self.assertIn("Своя строка превью для списка писем", render.mail(render.check(issue))["html"])

    def test_page_is_escaped_and_hidden_from_search(self):
        issue = copy.deepcopy(EXAMPLE)
        issue["main_signal"]["why"] = "Продавец пишет <script>alert(1)</script> в описании"
        page = render.page(render.check(issue))
        self.assertNotIn("<script>alert(1)", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn('content="noindex, nofollow"', page)

    @unittest.skipUnless(shutil.which("node") or shutil.which("bun"), "нужен node или bun")
    def test_page_gets_nowater_branding(self):
        issue = render.check(EXAMPLE)
        branded = render.brand(render.page(issue), issue["url"])
        self.assertIn("NOWATER:BRAND:BEGIN", branded)
        self.assertIn(f'content="{URL}"', branded)

    def test_typography_rules_are_listed_together(self):
        issue = copy.deepcopy(EXAMPLE)
        issue["subject"] = "Еще один «сдвиг» — недели."
        issue["summary"] = "Ёлка; сервис помогает продавцам"
        with self.assertRaises(render.IssueError) as caught:
            render.check(issue)
        text = str(caught.exception)
        for expected in ("кавычки", "тире", "заголовок с точкой", "двумя точками", "точка с запятой", "помогает"):
            self.assertIn(expected, text)

    def test_sources_need_https_link_and_date(self):
        issue = copy.deepcopy(EXAMPLE)
        issue["main_signal"]["sources"] = [{"title": "Без ссылки", "url": "javascript:alert(1)", "date": "18.11.2026"}]
        with self.assertRaises(render.IssueError) as caught:
            render.check(issue)
        self.assertIn("https://", str(caught.exception))
        self.assertIn("ГГГГ-ММ-ДД", str(caught.exception))

    def test_week_is_seven_days(self):
        issue = copy.deepcopy(EXAMPLE)
        issue["period"]["end"] = "2026-11-24"
        with self.assertRaises(render.IssueError):
            render.check(issue)

    def test_issue_can_cover_two_weeks(self):
        # Выпуск за две недели выходит вместо двух еженедельных, например после каникул. Период может перейти через год.
        issue = copy.deepcopy(EXAMPLE)
        issue["period"] = {"start": "2026-12-28", "end": "2027-01-10"}
        clean = render.check(issue)
        self.assertEqual((clean["slug"], clean["period_text"]), ("28.12-10.01.27", "28 декабря 2026 - 10 января 2027"))
        letter, page = render.mail(clean), render.page(clean)
        # Подписи говорят о двух неделях: в письме - над короткими сигналами и цифрой, на странице - над главным сигналом и цифрой.
        shown = visible(page)
        self.assertIn("Главный сигнал двух недель", shown)
        self.assertIn("Цифра двух недель", shown)
        for where in (visible(letter["html"]), letter["text"]):
            self.assertIn("Еще 2 сигнала двух недель", where)
            self.assertIn("Цифра двух недель", where)
        for where in (visible(letter["html"]), letter["text"], shown):
            for weekly in ("Главный сигнал недели", "Еще 2 сигнала недели", "Цифра недели"):
                self.assertNotIn(weekly, where)
        self.assertIn("28 декабря - 10 января", visible(letter["html"]))
        self.assertIn("28 декабря - 10 января 2027", visible(page))
        # Шлюз принимает письмо такого периода, ссылка ведет на страницу выпуска.
        self.assertEqual(letter["url"], "https://nowater.tech/AI-radar/Avito/Goods/28.12-10.01.27")
        gateway.letter(json.dumps(letter, ensure_ascii=False).encode("utf-8"), "28.12-10.01.27")
        # Свои подписи выпуска по-прежнему важнее подписей сборщика.
        issue["labels"] = {"main": "Главный сигнал каникул"}
        self.assertIn("Главный сигнал каникул", visible(render.page(render.check(issue))))
        # Еженедельный выпуск подписан как раньше, другой длины периода у выпуска нет.
        self.assertIn("Главный сигнал недели", visible(render.page(render.check(EXAMPLE))))
        for end in ("2027-01-09", "2027-01-11", "2027-01-17"):
            issue["period"]["end"] = end
            with self.assertRaisesRegex(render.IssueError, "за неделю .* или за две недели"):
                render.check(issue)


class FakeMail:
    """Подставная почта. refuse - адреса, которые "почтовый сервер" не принимает, с его ответом."""

    def __init__(self, fail: Exception | None = None, refuse: dict | None = None):
        self.sent: list[tuple[list[str], str]] = []
        self.letters: list = []
        self.fail = fail
        self.refuse = refuse or {}

    def __call__(self, settings, message, to):
        if self.fail:
            raise self.fail
        refused = {address: self.refuse[address] for address in to if address in self.refuse}
        if len(refused) == len(to):
            raise gateway.NotSent("почтовый сервер не принял ни одного адреса получателя", refused)
        self.sent.append((to, message["To"]))
        self.letters.append(message)
        return refused


class GatewayTest(unittest.TestCase):
    def setUp(self):
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base)
        self.paths = gateway.Paths(config=base / "etc", state=base / "state", pages=base / "pages")
        for folder in (self.paths.config, self.paths.state, self.paths.pages):
            folder.mkdir()
        (self.paths.config / "mail.json").write_text(json.dumps(
            {"host": "smtp.example.com", "port": 465, "user": "vu@example.com", "password": "x",
             "from": "vu@example.com", "name": "Виктория Уткина"}), encoding="utf-8")
        (self.paths.config / "recipients.txt").write_text("a@example.com\n# комментарий\nb@example.com\n", encoding="utf-8")
        issue = render.check(EXAMPLE)
        self.page = render.page(issue).replace("</head>", "<!-- NOWATER:BRAND:BEGIN --></head>").encode()
        self.letter = json.dumps(render.mail(issue), ensure_ascii=False).encode()

    def run_gateway(self, command: str, data: bytes = b"", mail: FakeMail | None = None) -> str:
        return gateway.run(command, io.BytesIO(data), self.paths, mail or FakeMail())

    def test_full_cycle_publish_test_send_once(self):
        mail = FakeMail()
        self.assertIn(URL, self.run_gateway("publish 17.11-23.11.26", self.page))
        self.assertIn("vu@example.com", self.run_gateway("test 17.11-23.11.26", self.letter, mail))
        self.assertEqual(mail.sent[-1][0], ["vu@example.com"])
        self.assertIn("адресатам: 2", self.run_gateway("send 17.11-23.11.26", self.letter, mail))
        self.assertEqual(mail.sent[-1], (["a@example.com", "b@example.com", "vu@example.com"], "vu@example.com"))
        with self.assertRaisesRegex(gateway.GatewayError, "уже отправлено"):
            self.run_gateway("send 17.11-23.11.26", self.letter, mail)
        with self.assertRaisesRegex(gateway.GatewayError, "после отправки"):
            self.run_gateway("publish 17.11-23.11.26", self.page)
        self.assertIn("письмо адресатам: ", self.run_gateway("status 17.11-23.11.26"))

    def test_recipients_do_not_see_each_other(self):
        """Решение Виктории от 22.12.2026: все адресаты в скрытой копии."""
        mail = FakeMail()
        self.run_gateway("publish 17.11-23.11.26", self.page)
        self.run_gateway("test 17.11-23.11.26", self.letter, mail)
        self.assertIn("все в скрытой копии", self.run_gateway("send 17.11-23.11.26", self.letter, mail))
        control, letter = mail.letters
        # Письмо доставляется всем адресатам и отправителю, но в самом письме адресов получателей нет.
        self.assertEqual(mail.sent[-1][0], ["a@example.com", "b@example.com", "vu@example.com"])
        self.assertEqual(letter["To"], "vu@example.com")
        self.assertIsNone(letter["Cc"])
        self.assertIsNone(letter["Bcc"])
        for address in ("a@example.com", "b@example.com"):
            self.assertNotIn(address, letter.as_string())
        # Контрольная копия отличается от письма адресатам только датой и номером письма.
        for header in ("From", "To", "Subject"):
            self.assertEqual(control[header], letter[header])
        self.assertEqual(sorted(control.keys()), sorted(letter.keys()))
        self.assertEqual(control.get_body(("html",)).get_content(), letter.get_body(("html",)).get_content())
        self.assertEqual(control.get_body(("plain",)).get_content(), letter.get_body(("plain",)).get_content())

    def test_send_needs_the_same_letter_as_control_copy(self):
        self.run_gateway("publish 17.11-23.11.26", self.page)
        with self.assertRaisesRegex(gateway.GatewayError, "контрольной копией"):
            self.run_gateway("send 17.11-23.11.26", self.letter)
        self.run_gateway("test 17.11-23.11.26", self.letter)
        changed = json.loads(self.letter)
        changed["subject"] = "Другая тема"
        with self.assertRaisesRegex(gateway.GatewayError, "контрольной копией"):
            self.run_gateway("send 17.11-23.11.26", json.dumps(changed).encode())

    def test_letter_must_link_to_its_page(self):
        self.run_gateway("publish 24.11-30.11.26", self.page)
        with self.assertRaisesRegex(gateway.GatewayError, "не для периода"):
            self.run_gateway("test 24.11-30.11.26", self.letter)

    def test_refused_mail_can_be_retried_unclear_result_cannot(self):
        self.run_gateway("publish 17.11-23.11.26", self.page)
        self.run_gateway("test 17.11-23.11.26", self.letter)
        with self.assertRaisesRegex(gateway.GatewayError, "пароль"):
            self.run_gateway("send 17.11-23.11.26", self.letter, FakeMail(gateway.NotSent("неверный пароль")))
        with self.assertRaises(gateway.GatewayError):
            self.run_gateway("send 17.11-23.11.26", self.letter, FakeMail(gateway.GatewayError("разговор оборвался")))
        with self.assertRaisesRegex(gateway.GatewayError, "прервалась"):
            self.run_gateway("send 17.11-23.11.26", self.letter)

    def prepare_send(self) -> None:
        self.run_gateway("publish 17.11-23.11.26", self.page)
        self.run_gateway("test 17.11-23.11.26", self.letter)

    def last_log(self) -> dict:
        return json.loads((self.paths.state / "log").read_text(encoding="utf-8").splitlines()[-1])

    def test_full_success_keeps_old_answer_and_logs_zero_refused(self):
        self.prepare_send()
        answer = self.run_gateway("send 17.11-23.11.26", self.letter)
        self.assertEqual(answer, "письмо отправлено адресатам: 2, все в скрытой копии, копия на vu@example.com")
        entry = self.last_log()
        self.assertEqual((entry["recipients"], entry["accepted"], entry["refused"]), (2, 2, 0))
        self.assertEqual(entry["refused_addresses"], {})
        self.assertTrue(entry["sender_copy"])

    def test_partial_refusal_gives_both_numbers_and_keeps_addresses_on_server(self):
        self.prepare_send()
        mail = FakeMail(refuse={"b@example.com": (550, b"5.1.1 no such user")})
        answer = self.run_gateway("send 17.11-23.11.26", self.letter, mail)
        self.assertIn("письмо отправлено адресатам: 1 из 2, все в скрытой копии, почтовый сервер не принял: 1", answer)
        self.assertIn("копия на vu@example.com", answer)
        self.assertIn("дослать вручную", answer)
        # Адресов адресатов и ответа сервера в ответе шлюза нет: они только в журнале на сервере.
        for private in ("a@example.com", "b@example.com", "no such user"):
            self.assertNotIn(private, answer)
        entry = self.last_log()
        self.assertEqual(entry["action"], "send")
        self.assertEqual((entry["recipients"], entry["accepted"], entry["refused"]), (2, 1, 1))
        self.assertEqual(entry["refused_addresses"], {"b@example.com": "550 5.1.1 no such user"})
        # Период помечен отправленным: второе письмо тем, кто его уже получил, не уйдет.
        self.assertTrue(self.paths.mark("17.11-23.11.26", "sent").exists())
        self.assertFalse(self.paths.mark("17.11-23.11.26", "sending").exists())
        with self.assertRaisesRegex(gateway.GatewayError, "уже отправлено"):
            self.run_gateway("send 17.11-23.11.26", self.letter)

    def test_refused_sender_copy_is_said_in_words(self):
        self.prepare_send()
        mail = FakeMail(refuse={"vu@example.com": (552, b"5.2.2 mailbox full")})
        answer = self.run_gateway("send 17.11-23.11.26", self.letter, mail)
        self.assertIn("письмо отправлено адресатам: 2, все в скрытой копии", answer)
        self.assertIn("вашу копию на vu@example.com почтовый сервер не принял", answer)
        self.assertNotIn(" из 2", answer)
        self.assertNotIn("mailbox full", answer)
        entry = self.last_log()
        self.assertEqual((entry["accepted"], entry["refused"]), (2, 0))
        self.assertFalse(entry["sender_copy"])
        self.assertEqual(entry["refused_addresses"], {"vu@example.com": "552 5.2.2 mailbox full"})
        self.assertTrue(self.paths.mark("17.11-23.11.26", "sent").exists())

    def test_when_only_sender_is_accepted_period_is_still_sent(self):
        """Наблюдатель сам повторяет неудачный send, поэтому такой случай - не ошибка, а ответ "0 из 2"."""
        self.prepare_send()
        reply = (550, b"5.1.1 no such user")
        answer = self.run_gateway("send 17.11-23.11.26", self.letter, FakeMail(refuse={"a@example.com": reply, "b@example.com": reply}))
        self.assertIn("адресатам: 0 из 2, все в скрытой копии, почтовый сервер не принял: 2", answer)
        self.assertNotIn("@example.com", answer.replace("vu@example.com", ""))
        self.assertEqual((self.last_log()["accepted"], self.last_log()["refused"]), (0, 2))
        self.assertTrue(self.paths.mark("17.11-23.11.26", "sent").exists())

    def test_when_nobody_is_accepted_letter_is_not_sent_and_can_be_repeated(self):
        self.prepare_send()
        reply = (550, b"5.1.1 no such user")
        refuse = {"a@example.com": reply, "b@example.com": reply, "vu@example.com": reply}
        with self.assertRaises(gateway.NotSent) as caught:
            self.run_gateway("send 17.11-23.11.26", self.letter, FakeMail(refuse=refuse))
        text = str(caught.exception)
        self.assertIn("можно повторить", text)
        for private in ("a@example.com", "b@example.com", "no such user"):
            self.assertNotIn(private, text)
        entry = self.last_log()
        self.assertEqual((entry["action"], entry["accepted"], entry["refused"]), ("send-refused", 0, 2))
        self.assertIn("b@example.com", entry["refused_addresses"])
        self.assertFalse(self.paths.mark("17.11-23.11.26", "sent").exists())
        self.assertFalse(self.paths.mark("17.11-23.11.26", "sending").exists())
        self.assertIn("адресатам: 2", self.run_gateway("send 17.11-23.11.26", self.letter))

    def test_refused_control_copy_shows_server_reply(self):
        self.run_gateway("publish 17.11-23.11.26", self.page)
        mail = FakeMail(refuse={"vu@example.com": (552, b"5.2.2 mailbox full")})
        with self.assertRaisesRegex(gateway.NotSent, "552 5.2.2 mailbox full"):
            self.run_gateway("test 17.11-23.11.26", self.letter, mail)
        self.assertFalse(self.paths.mark("17.11-23.11.26", "test").exists())

    def test_bad_commands_and_pages_are_refused(self):
        for command in ("", "rm -rf /", "publish ../../etc", "publish 17.11-23.11.26 extra", "shell 17.11-23.11.26"):
            with self.assertRaises(gateway.GatewayError):
                self.run_gateway(command, self.page)
        with self.assertRaisesRegex(gateway.GatewayError, "оформления"):
            self.run_gateway("publish 17.11-23.11.26", b"<!doctype html><p>no brand</p>")
        self.assertFalse(self.paths.page("17.11-23.11.26").exists())

    def test_recipients_must_be_addresses(self):
        (self.paths.config / "recipients.txt").write_text("not-an-address\n", encoding="utf-8")
        self.run_gateway("publish 17.11-23.11.26", self.page)
        with self.assertRaisesRegex(gateway.GatewayError, "адрес почты"):
            self.run_gateway("test 17.11-23.11.26", self.letter)


if __name__ == "__main__":
    unittest.main()
