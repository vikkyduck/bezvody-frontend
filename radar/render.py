#!/usr/bin/env python3
"""Выпуск AI-радара Авито Товаров: страница для nowater.tech и письмо из одного файла JSON.

    python3 -I radar/render.py ВЫПУСК.json --out ПАПКА

В папке появятся:
  page.html          - страница выпуска, ее Ева присылает Виктории на просмотр и публикует шлюзом;
  mail.json          - тема, HTML и текст письма, их шлюз отправляет (radar/README.md);
  mail-preview.html  - письмо как HTML-файл, чтобы посмотреть его в браузере.

Страница несет выпуск целиком, слово в слово: сборщик ничего не сокращает и не пересказывает.
Ссылки внутри текста записываются как [текст](https://адрес) и остаются на своем месте.

Письмо построено по пирамиде Минто и несет первый уровень чтения: суть недели, карту сути,
сигналы с заголовками-выводами, цифру недели и вопрос клиенту. В письмо идет первый абзац
каждого поля без ссылок на источники. Идеи фич, источники, сводная таблица и шум читаются на странице.

Скрипт ничего не публикует и не отправляет. Перед сборкой он проверяет текст по правилам
Виктории (буква "е", короткий дефис, прямые кавычки, без точки с запятой, без точки в конце
заголовка, без "помогает" и "способствует") и форму выпуска. Нарушения печатаются списком,
и файлы не создаются.

Формат JSON - radar/example-issue.json. Нужен node или bun: оформление nowater.tech
(значки, превью ссылки) добавляет scripts/brand-publications.mjs.

Внеочередной выпуск (поздравление, обзор года) собирается той же командой из файла с полем
"kind": "special", формат - radar/example-special.json. Чем он отличается, сказано в разделе
"внеочередной выпуск" ниже.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
FONTS_FROM = ROOT / "reports" / "seller-signals-2026-10-26.html"
BASE_URL = "https://nowater.tech/AI-radar/Avito/Goods/"
SIGNATURE = "Виктория Уткина"
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня",
          "июля", "августа", "сентября", "октября", "ноября", "декабря"]

# Правила текста. Каждое - что искать и как объяснить человеку.
FORBIDDEN = [
    (re.compile("[ёЁ]"), "буква с двумя точками, нужно \"е\""),
    (re.compile("[‒–—―−]"), "длинное или среднее тире, нужен короткий дефис \" - \""),
    (re.compile("[«»„“”‟‘’‚‹›]"), "кавычки не прямые, нужны \"\""),
    (re.compile(";"), "точка с запятой"),
    (re.compile(r"(?i)помога|способству"), "слова \"помогает\" и \"способствует\" запрещены"),
    (re.compile("[\U0001F000-\U0001FAFF☀-➿️]"), "эмодзи"),
]
HEADINGS = {"subject", "title", "name", "badge"}

# Ссылка внутри текста выпуска: [текст](https://адрес). Скобки и пробелы в адресе кодируются.
LINK = re.compile(r"\[([^\[\]\n]+)\]\((https?://[^\s()<>\"']+)\)")

# Подписи разделов. Они совпадают с заголовками в тексте выпуска. Если заголовки в выпуске
# другие, упаковщик передает их в поле labels: сборщик подписи не придумывает.
LABELS = {
    "summary": "Суть",
    "main": "Главный сигнал недели",
    "what": "Что происходит",
    "why": "Почему это важно для выручки",
    "product": "Возможные фичи для продукта",
    "question": "Возможный вопрос клиенту",
    "signals": "",  # пусто: "Еще 3 сигнала недели" по числу сигналов
    "table": "Сводная таблица возможных продуктовых фич",
    "noise": "Что отсеяли как шум",
    "limits": "Ограничения",
    "figure": "Цифра недели",
    "col_signal": "Сигнал",
    "col_segment": "Сегмент селлеров",
    "col_contour": "Контур Авито",
    "col_feature": "Идея фичи",
    "col_question": "Вопрос для понимания актуальности у клиентов",
}
# Выпуск за две недели выходит вместо двух еженедельных, например после каникул: в подписях стоят две недели.
LABELS_TWO_WEEKS = {**LABELS, "main": "Главный сигнал двух недель", "figure": "Цифра двух недель"}
TABLE_KEYS = ["signal", "segment", "contour", "feature", "question"]


class IssueError(Exception):
    """Выпуск нельзя собрать. Текст понятен человеку."""


# ---------- проверка ----------

def _visible(text: str) -> str:
    """Текст, как его видит читатель: от ссылки остается ее подпись."""
    return LINK.sub(lambda found: found.group(1), text)


def _plain(text: str) -> str:
    """Текст для письма без HTML: адрес ссылки идет в скобках после подписи."""
    return LINK.sub(lambda found: f"{found.group(1)} ({found.group(2)})", text)


def _text(value: Any, where: str, problems: list[str], *, required: bool = True, heading: bool = False) -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            problems.append(f"{where}: пусто")
        return ""
    if not isinstance(value, str):
        problems.append(f"{where}: нужен текст")
        return ""
    value = value.strip()
    visible = _visible(value)  # правила текста не касаются адресов ссылок
    if "](" in visible:
        problems.append(f"{where}: ссылка записана с ошибкой, нужен вид [текст](https://адрес), скобки и пробелы в адресе кодируются")
    for pattern, why in FORBIDDEN:
        found = pattern.search(visible)
        if found:
            problems.append(f"{where}: {why} (\"{_around(visible, found.start())}\")")
    if (heading or where.rsplit(".", 1)[-1] in HEADINGS) and visible.endswith("."):
        problems.append(f"{where}: заголовок с точкой в конце")
    return value


def _around(text: str, index: int) -> str:
    return text[max(0, index - 20): index + 20].replace("\n", " ")


def _date(value: Any, where: str, problems: list[str]) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(value))
    except ValueError:
        problems.append(f"{where}: дата нужна в виде ГГГГ-ММ-ДД, сейчас \"{value}\"")
        return None


def _sources(items: Any, where: str, problems: list[str], *, linked: bool) -> list[dict[str, str]]:
    """Источники списком. Список не нужен, если ссылки на источники стоят в самом тексте (linked)."""
    if items is None or items == []:
        if not linked:
            problems.append(f"{where}: нужен хотя бы один источник со ссылкой: списком sources или ссылкой [текст](https://адрес) в тексте")
        return []
    if not isinstance(items, list):
        problems.append(f"{where}: нужен список источников")
        return []
    result = []
    for n, item in enumerate(items, 1):
        place = f"{where}[{n}]"
        if not isinstance(item, dict):
            problems.append(f"{place}: нужен объект с title, url и date")
            continue
        title = _text(item.get("title"), f"{place}.title", problems)
        url = str(item.get("url") or "").strip()
        if not re.fullmatch(r"https?://[^\s\"'<>]+", url):
            problems.append(f"{place}.url: нужна ссылка, начинающаяся с https://")
        day = _date(item.get("date"), f"{place}.date", problems)
        result.append({"title": title, "url": url, "date": _human_date(day) if day else ""})
    return result


def _labels(custom: Any, defaults: dict[str, str], problems: list[str]) -> dict[str, str]:
    """Подписи разделов: свои из выпуска поверх подписей сборщика."""
    labels = dict(defaults)
    if custom is not None and not isinstance(custom, dict):
        problems.append("labels: нужен объект с подписями разделов")
    for key, value in (custom or {}).items() if isinstance(custom, dict) else []:
        if key not in defaults:
            problems.append(f"labels.{key}: такой подписи нет, есть: {', '.join(defaults)}")
        else:
            labels[key] = _text(value, f"labels.{key}", problems, heading=True)
    return labels


def check(issue: Any) -> dict[str, Any]:
    """Проверенный выпуск или IssueError со всеми нарушениями сразу."""
    problems: list[str] = []
    if not isinstance(issue, dict):
        raise IssueError("выпуск должен быть объектом JSON, как в radar/example-issue.json")
    period = issue.get("period") if isinstance(issue.get("period"), dict) else {}
    start = _date(period.get("start"), "period.start", problems)
    end = _date(period.get("end"), "period.end", problems)
    days = (end - start).days + 1 if start and end else 0
    if days and days not in (7, 14):
        problems.append("period: выпуск выходит за неделю (7 дней, например 2026-11-17 и 2026-11-23) или за две недели (14 дней)")
    subject = _text(issue.get("subject"), "subject", problems)
    if subject and len(subject.split()) > 10:
        problems.append("subject: тема длиннее 10 слов")
    main = issue.get("main_signal") if isinstance(issue.get("main_signal"), dict) else {}
    if not main:
        problems.append("main_signal: нет главного сигнала недели")
    name = _text(issue.get("name") or "AI-радар", "name", problems)
    number = issue.get("number")
    if number is not None and (isinstance(number, bool) or not isinstance(number, int) or number < 1):
        problems.append("number: номер выпуска - целое число от 1")
        number = None
    labels = _labels(issue.get("labels"), LABELS_TWO_WEEKS if days == 14 else LABELS, problems)
    main_texts = {key: _text(main.get(key), f"main_signal.{key}", problems) for key in ("what", "why", "product", "question")}
    clean: dict[str, Any] = {
        "name": name,
        "edition": f"{name}. Выпуск {number}" if number else name,
        "labels": labels,
        "span": "двух недель" if days == 14 else "недели",
        "audience": _text(issue.get("audience") or "Авито Товары", "audience", problems),
        "subject": subject,
        "summary": _text(issue.get("summary"), "summary", problems),
        "limits": _text(issue.get("limits"), "limits", problems, required=False),
        "preheader": _text(issue.get("preheader"), "preheader", problems, required=False),
        "main": {
            "title": _text(main.get("title"), "main_signal.title", problems),
            "badge": _text(main.get("badge"), "main_signal.badge", problems, required=False),
            "short": _text(main.get("short"), "main_signal.short", problems, required=False, heading=True),
            **main_texts,
            "sources": _sources(main.get("sources"), "main_signal.sources", problems,
                                linked=any(LINK.search(value) for value in main_texts.values())),
        },
        "signals": [],
        "table": [],
        "noise": [],
        "figure": None,
    }
    figure = issue.get("figure")
    if figure is not None:
        figure = figure if isinstance(figure, dict) else {}
        # Цифра недели: число словами выпуска, короткая подпись к нему и, если нужно, одна фраза выпуска о том, что оно значит.
        clean["figure"] = {"value": _text(figure.get("value"), "figure.value", problems, heading=True),
                           "caption": _text(figure.get("caption"), "figure.caption", problems, heading=True),
                           "note": _text(figure.get("note"), "figure.note", problems, required=False)}
    signals = issue.get("signals") or []
    if not isinstance(signals, list) or len(signals) > 3:
        problems.append("signals: от 0 до 3 коротких сигналов")
        signals = []
    for n, item in enumerate(signals, 1):
        item = item if isinstance(item, dict) else {}
        place = f"signals[{n}]"
        text = _text(item.get("text"), f"{place}.text", problems)
        clean["signals"].append({
            "title": _text(item.get("title"), f"{place}.title", problems),
            "text": text,
            # Контур и идея фичи отдельными полями не обязательны: в тексте выпуска они могут стоять
            # в самом абзаце сигнала, и тогда повторять их не нужно.
            **{key: _text(item.get(key), f"{place}.{key}", problems, required=False) for key in ("badge", "contour", "feature")},
            "short": _text(item.get("short"), f"{place}.short", problems, required=False, heading=True),
            # Вопрос клиенту для письма. Нужен, когда строк в сводной таблице больше, чем сигналов,
            # и по порядку строк вопрос сигнала не найти. На странице вопрос стоит в таблице.
            "question": _text(item.get("question"), f"{place}.question", problems, required=False),
            "sources": _sources(item.get("sources"), f"{place}.sources", problems, linked=bool(LINK.search(text))),
        })
    rows = issue.get("table") or []
    if not isinstance(rows, list) or not rows:
        problems.append("table: нужна сводная таблица для Продукта хотя бы из одной строки")
        rows = []
    for n, row in enumerate(rows, 1):
        row = row if isinstance(row, dict) else {}
        clean["table"].append({key: _text(row.get(key), f"table[{n}].{key}", problems) for key in TABLE_KEYS})
    # Страница несет выпуск целиком, а вопрос сигнала на ней стоит только в таблице:
    # поэтому вопрос сигнала должен слово в слово совпадать с вопросом одной из ее строк.
    asked = {row["question"] for row in clean["table"]}
    for n, signal in enumerate(clean["signals"], 1):
        if signal["question"] and signal["question"] not in asked:
            problems.append(f"signals[{n}].question: вопрос должен совпадать с вопросом одной из строк сводной таблицы")
    noise = issue.get("noise") or []
    if not isinstance(noise, list):
        problems.append("noise: нужен список")
        noise = []
    for n, item in enumerate(noise, 1):
        if isinstance(item, str):  # пункт одной фразой, как в тексте выпуска
            clean["noise"].append({"text": _text(item, f"noise[{n}]", problems)})
            continue
        item = item if isinstance(item, dict) else {}
        clean["noise"].append({key: _text(item.get(key), f"noise[{n}].{key}", problems) for key in ("topic", "reason")})
    if problems:
        raise IssueError("Выпуск не собран, поправьте:\n- " + "\n- ".join(problems))
    assert start and end
    clean["start"], clean["end"] = start, end
    clean["slug"] = f"{start:%d.%m}-{end:%d.%m.%y}"
    clean["url"] = BASE_URL + clean["slug"]
    clean["period_text"] = f"{_human_date(start, year=start.year != end.year)} - {_human_date(end)}"
    return clean


def _human_date(day: dt.date, *, year: bool = True) -> str:
    return f"{day.day} {MONTHS[day.month - 1]}" + (f" {day.year}" if year else "")


# ---------- страница ----------

# Страница собрана по правилам страницы разбора из скилла trend-radar-web (references/page-rules.md в radar-skills),
# их основа - два исследования Виктории за ноябрь 2026. Решение Виктории от 15.12.2026: страница, сверстанная
# как письмо, читалась полотном текста, поэтому она вернулась к этой верстке:
#   липкая шапка и полоса прогресса чтения на чистом CSS;
#   первый экран - тема, суть и карта выпуска плитками разного размера, главный сигнал - большая плитка;
#   дальше колонка чтения до 68 знаков, на компьютере слева липкое оглавление, на телефоне оно стоит перед текстом;
#   у сигнала метка, заголовок, первый абзац крупнее, подписи блоков, цифра недели, идея для Продукта, вопрос клиенту;
#   в конце сводная таблица карточками, шум, ограничения и нумерованный список источников.
# Цвета сайта nowater.tech, три цвета текста без серого. Крупные заголовки по правилу сайта из AGENTS.md:
# Manrope, вес 400, плотная строка, обычная разрядка. Подписи мелкие, прописными, с разрядкой, вес 700.
RULE = "rgba(238,242,248,.14)"
# Общая часть страницы: фон, шрифт, ссылки, полоса прогресса, шапка, колонка, подпись блока.
BASE_CSS = (
    "*{box-sizing:border-box}html{scroll-behavior:smooth;-webkit-text-size-adjust:100%}"
    "body{margin:0;background:#131417;color:#EEF2F8;font:17px/1.7 Manrope,-apple-system,BlinkMacSystemFont,'Segoe UI','Helvetica Neue',Helvetica,Arial,sans-serif}"
    "a{color:#E4A9CE;text-underline-offset:3px}a:focus-visible{outline:2px solid #E4A9CE;outline-offset:3px}p{margin:14px 0 0}"
    # Полоса прогресса чтения: только там, где браузер умеет анимацию по прокрутке и человек не просил меньше движения.
    ".progress{position:fixed;top:0;left:0;right:0;height:3px;background:#E4A9CE;transform-origin:0 50%;transform:scaleX(0);z-index:20}"
    "@supports (animation-timeline:scroll()){@media (prefers-reduced-motion:no-preference){.progress{animation:grow linear both;animation-timeline:scroll(root)}}}"
    "@keyframes grow{to{transform:scaleX(1)}}"
    ".top{position:sticky;top:0;z-index:10;background:#131417;border-bottom:1px solid " + RULE + "}"
    ".top-in{max-width:1180px;margin:0 auto;padding:12px 24px;display:flex;flex-wrap:wrap;justify-content:space-between;gap:4px 24px;font-size:14px;line-height:20px}"
    ".brand{color:#EEF2F8;text-decoration:none;font-weight:700;letter-spacing:.02em}.meta{display:flex;flex-wrap:wrap;gap:4px 16px}"
    ".wrap{max-width:1180px;margin:0 auto;padding:0 24px}"
    ".label{margin:0;font-size:12px;line-height:18px;font-weight:700;letter-spacing:.12em;text-transform:uppercase;color:#E4A9CE}"
)
# Заголовок на узком экране. Решение Виктории от 01.01.2027: тема выпуска и заголовок сигнала на телефоне набраны
# кеглем, при котором самое длинное слово и самая длинная связка заголовка входят в строку целиком. До этого тема
# "Мультиплощадочные продавцы переходят на ИИ-консультантов" делала страницу шире экрана на 68 px при ширине 320 px:
# слово из 17 букв кеглем 36 px занимает 366 px, а связка предлога со словом через дефис не переносится вовсе.
#   Кусок заголовка - текст, внутри которого строка не переносится: слово, предлог со словом, число со словом,
#     два последних слова, слово с коротким началом через дефис ("ИИ-консультантов").
#   Сборщик считает ширину каждого куска по таблице ширин знаков Manrope (GLYPH). Если кусок не входит в строку
#     экрана 320 px, его ширина в долях кегля идет на страницу в переменной --w заголовка, и браузер берет кегль
#     (ширина экрана - поля страницы) / --w. Меньше 26 px у темы и 22 px у заголовка сигнала кегль не становится.
#     У каждого заголовка кегль свой: он зависит от самого длинного куска этого заголовка.
#   Кусок, который не входит в строку и наименьшим кеглем, стоит отдельным блоком (.hold) и переносится внутри него:
#     связка - по пробелу и дефису, слово - по слогам (.syl), словарь переносов дает браузер. Где словаря нет, слово
#     делится по буквам. Блок, который перенесся, занимает строку целиком: текст после него идет с новой строки.
#   Заголовок, все куски которого входят в строку, собран как раньше: разметка и кегль те же.
PHONE_SCREEN, PHONE_PAD = 320, 20            # самый узкий телефон и поле страницы с каждой стороны на экране до 639 px
PHONE_COLUMN = PHONE_SCREEN - 2 * PHONE_PAD  # строка заголовка на таком телефоне, 280 px
HEAD_FONT = {1: 36, 2: 28}                   # кегль заголовка на телефоне: тема выпуска (h1), заголовок сигнала (h2)
HEAD_FLOOR = {1: 26, 2: 22}                  # наименьший кегль
# Запас к ширине куска, 3%. Ширина по таблице - сумма ширин знаков. Замер 01.01.2027 в Chromium на 1402 словах
# и связках от 10 знаков: на экране они уже этой суммы на 0-4,5%, потому что шрифт сдвигает соседние знаки.
# Раздвигает он редкие пары прописных ("ТТ", "ГТ", "АА"), не больше чем на 0,06 кегля на пару: их закрывает запас.
FIT_MARGIN = 1.03


def _head_size(level: int, wide: str) -> str:
    """Кегль заголовка в стилях страницы: как на широком экране (wide), но не крупнее, чем входит самый длинный кусок."""
    return f"min({wide},max({HEAD_FLOOR[level]}px,calc((100vw - {2 * PHONE_PAD}px)/var(--w,1))))"


CSS = BASE_CSS + (
    # Первый экран: тема, суть, карта выпуска.
    ".intro{padding:56px 0 40px}"
    # Строка темы - до 20 знаков "0", это 12,2 кегля. Если самый длинный кусок шире, строка темы равна ему:
    # на широком экране такой кусок стоит в строке целиком.
    "h1{margin:16px 0 0;max-width:max(20ch,calc(var(--w,0)*1em));font-size:" + _head_size(1, f"clamp({HEAD_FONT[1]}px,5.6vw,68px)")
    + ";line-height:1.04;font-weight:400}"
    # Страховка: слово длиннее строки делится по буквам и не делает страницу шире экрана.
    "h1,h2,h3{overflow-wrap:break-word}.hold{display:inline-block;max-width:100%}.syl{-webkit-hyphens:auto;hyphens:auto}"
    ".intro h1+.label{margin-top:40px}"
    ".essence{margin:10px 0 0;max-width:42ch;font-size:clamp(21px,2.4vw,28px);line-height:1.35}"
    ".intro p:not(.label):not(.essence){max-width:62ch}"
    # Карта выпуска. Растягивание плитки объявлено только на широком экране: на узком оно ломает правый край сетки.
    # Решение Виктории от 01.01.2027 по замеру в Chromium: на экране 640-959 px карта стоит в две колонки, большая
    # плитка - во всю ширину, в четыре колонки карта встает с 960 px. Раньше четыре колонки начинались с 640 px,
    # строка малой плитки на таком экране была 99 px: цифра недели, метка и слова заголовка выходили за край плитки,
    # страница получала прокрутку вбок. Теперь самая узкая строка малой плитки - 179 px на экране 960 px,
    # а в браузере, где полоса прокрутки занимает 15 px ширины окна, - 175 px.
    # Текст плитки переносится внутри плитки: слово длиннее строки делится по буквам. Рамка метки не шире строки.
    # Цифра недели в узкой плитке меньше: 21% ширины строки плитки, от 32 до 48 px, на экране 960 px это 37,6 px.
    # Размер считается от ширины плитки (container-type, единица cqi). Браузер, который таких единиц не знает
    # (до Chrome 105, Safari 16, Firefox 110), берет строку выше и показывает цифру прежним размером 48 px.
    ".bento{display:grid;grid-template-columns:1fr;gap:12px;grid-auto-rows:minmax(120px,auto);margin:0 0 64px}"
    ".tile{display:flex;flex-direction:column;gap:10px;min-width:0;padding:20px;background:#1A1C21;border-top:2px solid #E4A9CE;color:#EEF2F8;"
    "text-decoration:none;overflow-wrap:anywhere;container-type:inline-size}"
    ".tile:hover{background:#21242B}.tile .t{font-size:20px;line-height:1.2}.tile .d{font-size:16px;line-height:1.5}"
    ".tile .n{margin-top:auto;font-size:12px;line-height:18px;font-weight:700;letter-spacing:.12em;text-transform:uppercase;color:#E4A9CE}"
    ".tile .v{font-size:48px;font-size:clamp(32px,21cqi,48px);line-height:1.02;color:#E4A9CE}"
    "@media (min-width:640px){.bento{grid-template-columns:repeat(2,1fr)}.tile-hero{grid-column:span 2;padding:28px}"
    ".tile-hero .t{font-size:32px;line-height:1.1}.tile-hero .d{max-width:62ch;font-size:17px}}"
    "@media (min-width:960px){.bento{grid-template-columns:repeat(4,1fr)}.tile-hero{grid-row:span 2}}"
    ".tags{margin:12px 0 0}.tile .tags{margin:0}"
    ".tag{display:inline-block;max-width:100%;overflow-wrap:anywhere;border:1px solid #E4A9CE;color:#E4A9CE;padding:3px 10px;font-size:11px;line-height:16px;"
    "font-weight:700;letter-spacing:.08em;text-transform:uppercase}.nb{white-space:nowrap}"
    # Оглавление и колонка чтения.
    ".layout{display:block;padding-bottom:8px}"
    ".toc{margin:0 0 48px;background:#1A1C21;padding:18px 20px}.toc .label{margin-bottom:6px}.toc ol{list-style:none;margin:0;padding:0}.toc li{margin:0}"
    ".toc a{display:flex;gap:10px;padding:7px 0;color:#EEF2F8;text-decoration:none;font-size:15px;line-height:1.35}"
    ".toc a .k{flex:0 0 24px;font-size:13px;font-weight:700;color:#E4A9CE}.toc a:hover{color:#E4A9CE}"
    "@media (min-width:960px){.layout{display:grid;grid-template-columns:260px minmax(0,1fr);gap:56px;align-items:start}"
    ".toc{position:sticky;top:76px;margin:0;max-height:calc(100vh - 100px);overflow:auto}}"
    ".read{max-width:68ch;min-width:0}"
    ".part{scroll-margin-top:84px;padding:0 0 48px;margin:0 0 48px;border-bottom:1px solid " + RULE + "}"
    ".read>.part:last-child{border-bottom:0;margin-bottom:0}"
    "h2{margin:12px 0 0;font-size:" + _head_size(2, f"clamp({HEAD_FONT[2]}px,3.4vw,40px)") + ";line-height:1.1;font-weight:400}"
    "h3.label{margin:36px 0 0}h3.label+p{margin-top:10px}"
    ".thesis{font-size:20px;line-height:1.55}"
    ".figure{scroll-margin-top:84px;margin-top:32px;background:#E4A9CE;color:#131417;padding:24px}.figure .label{color:#131417}"
    ".figure .value{margin:8px 0 0;font-size:56px;line-height:1.02}.figure .caption{margin:8px 0 0;font-weight:700}.figure p{margin:8px 0 0}"
    ".panel{margin-top:32px;background:#1A1C21;padding:24px}.panel .label+p{margin-top:10px}"
    ".ask{border-left:3px solid #E4A9CE}.ask p:not(.label){font-size:20px;line-height:1.45;font-weight:700}"
    ".sources{margin-top:20px;font-size:15px;line-height:22px}.sources a{display:block;margin-top:6px}"
    ".row{margin-top:12px;background:#1A1C21;padding:24px}.label+.row{margin-top:16px}.row h3{margin:0;font-size:20px;line-height:1.35;font-weight:600}"
    "dl{display:grid;grid-template-columns:170px 1fr;gap:10px 20px;margin:16px 0 0}"
    "dt{padding-top:3px;font-size:12px;line-height:18px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:#E4A9CE}dd{margin:0}"
    "ul,ol{margin:12px 0 0;padding-left:22px}li{margin-top:12px}li::marker{color:#E4A9CE}.src li{margin-top:8px;font-size:16px;line-height:24px}"
    "footer{border-top:1px solid " + RULE + ";padding:24px 0 56px;font-size:14px;line-height:20px}footer p{margin:0}footer strong{font-weight:700}"
    "button{margin-top:20px;font:inherit;font-size:14px;line-height:20px;font-weight:700;background:none;border:1px solid #E4A9CE;color:#E4A9CE;padding:10px 18px;cursor:pointer}"
    "@media (max-width:639px){body{font-size:16px}"
    f".top-in,.wrap{{padding-left:{PHONE_PAD}px;padding-right:{PHONE_PAD}px}}"
    ".top-in{font-size:13px}.intro{padding:40px 0 32px}"
    ".thesis{font-size:18px}.figure,.panel,.row{padding:20px}.figure .value{font-size:44px}.ask p:not(.label){font-size:18px}"
    "dl{grid-template-columns:1fr;gap:4px}dt{padding-top:12px}}"
    "@media print{.progress,.toc,.bento,button{display:none}.top{position:static}body{background:#fff;color:#000}"
    "a,.label,.tag,dt,.toc a .k{color:#333}.tag{border-color:#999}.layout{display:block}.read{max-width:none}"
    ".panel,.row{background:#f5f5f5;color:#000}.figure{background:#eee}"
    "a[href^=\"http\"]:after{content:\" (\" attr(href) \")\";font-size:9px;word-break:break-all}}"
)
H = html.escape


def _lines(text: str) -> list[str]:
    """Текст выпуска по абзацам: абзацы разделяет перевод строки."""
    return [part.strip() for part in text.split("\n") if part.strip()]


# Типограф. Слова не меняются: меняются только пробелы и то, где строке можно переноситься.
#   короткий предлог или союз не остается в конце строки;
#   число не отрывается от слова после него, разряды числа и год после месяца не разрываются;
#   короткое слово с дефисом ("ИИ-агент", "API-ключ") не переносится по дефису.
#   Тире - дефис между пробелами ("покупателя - Etsy") - остается со словом перед ним: строка с него не начинается.
NBSP = "&nbsp;"
HANGING = re.compile(r"(?<![\w&-])(в|во|и|к|ко|у|о|об|с|со|на|по|за|из|от|до|не|ни|а|но|для|при|без|под|над|про|или)\s+(?=\S)", re.I)
DIGIT_GROUPS = re.compile(r"(?<=\d)\s+(?=\d{3}(?!\d))")
NUMBER_WORD = re.compile(r"(\d+)\s+(?=[а-яА-Яa-zA-Z])")
MONTH_YEAR = re.compile(r"((?:январ|феврал|март|апрел|ма|июн|июл|август|сентябр|октябр|ноябр|декабр)[а-я]{1,2})\s+(?=\d{4}\b)")
DASH = re.compile(r"(?<!\S)(\S*)\s+-(?=\s)")  # дефис без пробелов ("14-20 декабря", "ИИ-агент") и минус перед числом - не тире
SHORT_COMPOUND = re.compile(r"(?<![\w-])([^\W\d_]{1,3}-[^\W\d_]{2,})(?![\w-])")
NOWRAP = '<span style="white-space:nowrap;">'  # так типограф открывает слово, которому запрещен перенос по дефису
LAST_WORDS = re.compile(r"(\S+)\s+(\S+)$")
# Сколько знаков может быть в связке, которую типограф собирает сам. Связка длиннее не помещается в строку
# на телефоне шириной 320 px, и письмо или страница становятся шире экрана. Замер 22.12.2026 в Chromium
# на ширине 320 px: в строку сути письма входит связка с тире до 17 знаков, в заголовок карточки
# таблицы на странице - до 21, в главный заголовок страницы - до 14. Пределы взяты с запасом.
CHAIN_LIMIT = 16      # два последних слова строки и слово с тире: строка сути и заголовка письма, 26 px
TEXT_DASH_LIMIT = 20  # слово с тире в абзаце письма и в тексте страницы, 16-21 px
H1_DASH_LIMIT = 12    # слово с тире в главном заголовке страницы, 36 px
# Слово с дефисом в малой плитке карты выпуска, 20 px. Самая узкая строка такой плитки - 179 px на экране шириной
# 960 px и 175 px там, где полоса прокрутки занимает 15 px ширины окна. Слово, которому запрещен перенос, по буквам
# не делится: если оно шире строки, оно выходит за край плитки. Замер 01.01.2027 в Chromium: проверенные слова
# из 12 знаков занимают до 145 px ("ИИ-помощники"), слово из 16 знаков - 177 px ("ИИ-консультантов"), в строку
# 175 px оно не входит. Слову до 12 знаков перенос по дефису запрещен, как везде. Слово длиннее в малой плитке
# может перенестись по дефису.
TILE_COMPOUND_LIMIT = 12


def _dash(escaped: str, limit: int, lead: int = 0) -> str:
    """Тире остается со словом перед ним: пробел перед тире неразрывный, пробел после него обычный.

    Связку длиннее limit знаков правило не собирает: в ней тире стоит как в тексте выпуска.
    lead - сколько знаков слова стоит перед этим куском текста: так считается слово, которое началось в ссылке."""
    def bind(found: re.Match) -> str:
        before = lead if found.start() == 0 else 0
        chain = before + len(html.unescape(found.group(1))) + len(" -")
        return found.group(1) + NBSP + "-" if chain <= limit and (found.group(1) or before) else found.group(0)
    return DASH.sub(bind, escaped)


def _open_chain(markup: str) -> int:
    """Сколько знаков в слове, которым кончается собранная разметка: текст после последнего обычного пробела."""
    return len(re.search(r"[^ \t\r\n]*$", html.unescape(re.sub(r"<[^>]+>", "", markup))).group(0))


def _typo(text: str, *, tail: bool = False, dash: int = CHAIN_LIMIT, lead: int = 0, pair: int = CHAIN_LIMIT, compound: int = 0) -> str:
    """Экранированный текст с неразрывными пробелами. tail - связать два последних слова строки.

    pair - сколько знаков может быть в связке двух последних слов: строке шрифтом мельче заголовка можно больше.
    dash - сколько знаков может быть в связке слова с тире в этом месте. 0 - тире не привязывать:
    так набраны узкие ячейки и плитки, где связка вытолкнула бы текст за край.
    lead - сколько знаков слова стоит перед этим текстом, если текст - кусок строки со ссылками.
    compound - сколько знаков может быть в слове с дефисом, которому запрещен перенос по дефису. 0 - сколько угодно.
    Предел нужен малой плитке карты выпуска: слово шире ее строки вышло бы за край плитки."""
    out = H(text)
    out = DIGIT_GROUPS.sub(NBSP, out)
    # Год к следующему слову не привязывается: "с мая 2026 обратная доставка".
    out = NUMBER_WORD.sub(lambda m: m.group(1) + (" " if re.fullmatch(r"(?:19|20)\d\d", m.group(1)) else NBSP), out)
    out = MONTH_YEAR.sub(r"\1" + NBSP, out)
    out = HANGING.sub(r"\1" + NBSP, out)
    out = _dash(out, dash, lead)
    if tail:
        def bind(found: re.Match) -> str:
            # Тире, которое не привязано к слову перед ним, не привязывается и к слову после: иначе строка с него начнется.
            if found.group(1) == "-" and found.start():
                return found.group(0)
            last = html.unescape(found.group(1) + " " + found.group(2))
            return found.group(1) + (NBSP if len(last) <= pair else " ") + found.group(2)
        out = LAST_WORDS.sub(bind, out)

    def whole(found: re.Match) -> str:
        word = found.group(1)  # в слове только буквы и дефис: длина в разметке равна длине на экране
        return f"{NOWRAP}{word}</span>" if not compound or len(word) <= compound else word
    return SHORT_COMPOUND.sub(whole, out)


# ---------- заголовок на узком экране ----------
# Правило и его причина записаны над стилями страницы, у PHONE_SCREEN.
# Ширина знака Manrope 400 в единицах шрифта, в кегле их 2000. Замер 01.01.2027 в Chromium: знак набран один кеглем
# 2000 px шрифтом страницы. Знака, которого нет в таблице, в шрифте страницы нет: его ширина принята равной кеглю.
# Таблицу сверяет со шрифтом тест test_glyph_table_matches_the_page_font_in_chromium: при смене шрифта он покажет,
# какие ширины изменились.
GLYPH_EM = 2000
GLYPH = {
    " ": 400, "!": 627, "\"": 784, "#": 1841, "$": 1178, "%": 1803, "&": 1303, "'": 427, "(": 852, ")": 852, "*": 873, "+": 1153, ",": 531, "-": 840,
    ".": 507, "/": 775, "0": 1220, "1": 780, "2": 1140, "3": 1106, "4": 1179, "5": 1155, "6": 1241, "7": 1004, "8": 1161, "9": 1241, ":": 598,
    ";": 611, "<": 1229, "=": 1500, ">": 1229, "?": 1047, "@": 1807, "A": 1267, "B": 1226, "C": 1431, "D": 1343, "E": 1140, "F": 1007, "G": 1410,
    "H": 1369, "I": 467, "J": 927, "K": 1187, "L": 1021, "M": 1681, "N": 1369, "O": 1447, "P": 1208, "Q": 1447, "R": 1261, "S": 1233, "T": 1193,
    "U": 1404, "V": 1207, "W": 1871, "X": 1212, "Y": 1112, "Z": 1228, "[": 814, "\\": 775, "]": 814, "^": 1339, "_": 1320, "`": 979, "a": 1111,
    "b": 1184, "c": 1107, "d": 1185, "e": 1169, "f": 709, "g": 1184, "h": 1188, "i": 467, "j": 501, "k": 992, "l": 467, "m": 1696, "n": 1188,
    "o": 1183, "p": 1184, "q": 1185, "r": 721, "s": 1050, "t": 801, "u": 1188, "v": 1016, "w": 1535, "x": 1054, "y": 1055, "z": 1059, "{": 839,
    "|": 507, "}": 839, "~": 1324, "\u00a0": 400, "¡": 627, "¢": 1107, "£": 1142, "¤": 1283, "¥": 1112, "¦": 507, "§": 1050, "¨": 1021, "©": 1607,
    "ª": 630, "«": 1071, "¬": 1200, "®": 1250, "¯": 981, "°": 900, "±": 1200, "²": 800, "³": 779, "´": 979, "µ": 1207, "¶": 1269, "·": 453, "¸": 794,
    "¹": 642, "º": 690, "»": 1071, "¼": 1947, "½": 1868, "¾": 1959, "¿": 1047, "À": 1267, "Á": 1267, "Â": 1267, "Ã": 1267, "Ä": 1267, "Å": 1267,
    "Æ": 1837, "Ç": 1431, "È": 1140, "É": 1140, "Ê": 1140, "Ë": 1140, "Ì": 467, "Í": 467, "Î": 467, "Ï": 467, "Ð": 1331, "Ñ": 1369, "Ò": 1447,
    "Ó": 1447, "Ô": 1447, "Õ": 1447, "Ö": 1447, "×": 975, "Ø": 1447, "Ù": 1404, "Ú": 1404, "Û": 1404, "Ü": 1404, "Ý": 1112, "Þ": 1189, "ß": 1197,
    "à": 1111, "á": 1111, "â": 1111, "ã": 1111, "ä": 1111, "å": 1111, "æ": 1884, "ç": 1107, "è": 1169, "é": 1169, "ê": 1169, "ë": 1169, "ì": 467,
    "í": 467, "î": 467, "ï": 467, "ð": 1165, "ñ": 1188, "ò": 1183, "ó": 1183, "ô": 1183, "õ": 1183, "ö": 1183, "÷": 1080, "ø": 1183, "ù": 1188,
    "ú": 1188, "û": 1188, "ü": 1188, "ý": 1055, "þ": 1184, "ÿ": 1055, "ı": 467, "Œ": 2239, "œ": 2038, "Ѐ": 1140, "Ё": 1140, "Ђ": 1292, "Ѓ": 1060,
    "Є": 1433, "Ѕ": 1233, "І": 467, "Ї": 467, "Ј": 927, "Љ": 2179, "Њ": 2117, "Ћ": 1293, "Ќ": 1187, "Ѝ": 1369, "Ў": 1246, "Џ": 1467, "А": 1267,
    "Б": 1208, "В": 1226, "Г": 1060, "Д": 1475, "Е": 1140, "Ж": 1781, "З": 1193, "И": 1369, "Й": 1369, "К": 1187, "Л": 1399, "М": 1681, "Н": 1369,
    "О": 1447, "П": 1383, "Р": 1208, "С": 1431, "Т": 1193, "У": 1246, "Ф": 1421, "Х": 1212, "Ц": 1433, "Ч": 1293, "Ш": 1813, "Щ": 1846, "Ъ": 1236,
    "Ы": 1575, "Ь": 1227, "Э": 1406, "Ю": 1835, "Я": 1261, "а": 1111, "б": 1166, "в": 1071, "г": 930, "д": 1197, "е": 1169, "ж": 1397, "з": 1013,
    "и": 1138, "й": 1138, "к": 992, "л": 1151, "м": 1383, "н": 1182, "о": 1183, "п": 1138, "р": 1184, "с": 1107, "т": 1013, "у": 1055, "ф": 1440,
    "х": 1054, "ц": 1235, "ч": 1088, "ш": 1517, "щ": 1538, "ъ": 1117, "ы": 1340, "ь": 1069, "э": 1108, "ю": 1582, "я": 1105, "ѐ": 1169, "ё": 1169,
    "ђ": 1188, "ѓ": 930, "є": 1108, "ѕ": 1050, "і": 467, "ї": 467, "ј": 501, "љ": 1675, "њ": 1609, "ћ": 1188, "ќ": 992, "ѝ": 1138, "ў": 1055,
    "џ": 1138, "Ґ": 1080, "ґ": 930, "–": 1080, "—": 1560, "‘": 443, "’": 443, "‚": 531, "“": 745, "”": 745, "„": 745, "•": 1307, "…": 1264, "‹": 1229,
    "›": 1229, "€": 1297, "№": 2213, "™": 1789, "↑": 1419, "↓": 1419, "−": 1080,
}
HEAD_ATOM = re.compile(re.escape(NOWRAP) + r"([^<]*)</span>|([ \t\r\n\f]+)|([^ \t\r\n\f<]+|<)")
HYPHEN_BREAK = re.compile(r"(?<=[^\W\d_]-)(?=[^\W\d_])")  # дефис между буквами: после него строка может перенестись


def _em(text: str) -> float:
    """Ширина строки в долях кегля: сумма ширин ее знаков."""
    return sum(GLYPH.get(ch, GLYPH_EM) for ch in text) / GLYPH_EM


def _too_wide(piece: str, level: int) -> bool:
    """Кусок заголовка не входит в строку телефона: piece - экранированный текст без тегов."""
    return _em(html.unescape(piece)) * FIT_MARGIN * HEAD_FONT[level] > PHONE_COLUMN


def _loosen(chain: str) -> str:
    """Связка, которой можно переноситься: пробелы в ней обычные.

    Неразрывным остается пробел между разрядами числа и перед тире: строка с тире не начинается."""
    words = chain.split(NBSP)
    out = words[0]
    for before, word in zip(words, words[1:]):
        digits = re.search(r"\d$", before) and re.match(r"\d{3}(?!\d)", word)
        out += (NBSP if digits or word.startswith("-") else " ") + word
    return out


def _fit(markup: str, level: int) -> tuple[str, float]:
    """Заголовок, собранный типографом, по кускам: кусок шире строки телефона становится блоком.

    Возвращает разметку и ширину самого длинного такого куска в долях кегля. Если все куски входят в строку,
    разметка та же, ширина - 0. Куски разделяет пробел и дефис между буквами вне слова, которому запрещен перенос."""
    out: list[str] = []
    piece: list[tuple[str, bool]] = []  # части куска: текст и знак, что это слово с запретом переноса по дефису
    widest = 0.0

    def block(text: str) -> str:
        return f'<span class="hold syl">{text}</span>' if _too_wide(text, level) else text

    def close() -> None:
        nonlocal widest
        if not piece:
            return
        text = "".join(part for part, _ in piece)
        if not _too_wide(text, level):
            out.append("".join(f"{NOWRAP}{part}</span>" if whole else part for part, whole in piece))
        else:
            widest = max(widest, _em(html.unescape(text)))
            if NBSP in text or any(whole for _, whole in piece):
                # Связка: в блоке она переносится по пробелу и дефису, а слово шире строки - по слогам.
                words = ("".join(block(part) for part in HYPHEN_BREAK.split(word)) for word in _loosen(text).split(" "))
                out.append(f'<span class="hold">{" ".join(words)}</span>')
            else:
                out.append(block(text))
        piece.clear()

    for found in HEAD_ATOM.finditer(markup):
        whole, gap, run = found.groups()
        if gap is not None:
            close()
            out.append(gap)
        elif whole is not None:
            piece.append((whole, True))
        else:
            first, *rest = HYPHEN_BREAK.split(run)
            piece.append((first, False))
            for part in rest:
                close()
                piece.append((part, False))
    close()
    return "".join(out), widest


def _heading(level: int, text: str, **how: int | bool) -> str:
    """Заголовок страницы: level 1 - тема выпуска, 2 - заголовок сигнала. how - настройки типографа (_typo).

    Заголовок с куском шире строки телефона несет ширину этого куска в переменной --w: по ней браузер берет кегль."""
    markup, widest = _fit(_typo(text, **how), level)
    width = f' style="--w:{widest * FIT_MARGIN:.2f}"' if widest else ""
    return f"<h{level}{width}>{markup}</h{level}>"


def _rich(text: str, link_style: str = "") -> str:
    """Текст выпуска в HTML: все экранировано, ссылки [текст](адрес) остаются на своем месте."""
    out, last = [], 0
    style = f' style="{link_style}"' if link_style else ""

    def piece(raw: str) -> str:
        # Слово перед тире может начаться в соседнем куске - в ссылке или перед ней: в связку оно входит целиком.
        return _typo(raw, dash=TEXT_DASH_LIMIT, lead=_open_chain("".join(out)))

    for found in LINK.finditer(text):
        out.append(piece(text[last:found.start()]))
        out.append(f'<a href="{H(found.group(2), quote=True)}" target="_blank" rel="noopener noreferrer"{style}>')
        out.append(piece(found.group(1)) + "</a>")
        last = found.end()
    out.append(piece(text[last:]))
    return "".join(out)


def _p(text: str) -> str:
    return "".join(f"<p>{_rich(part)}</p>" for part in _lines(text))


# Метка сигнала ("первоисточник - исследование компании") набрана мелко и стоит в плитке карты, где строка короче
# всего. Типограф метку не трогает, правило у нее одно: строка не начинается с тире и с дефиса внутри слова.
# Неразрывного пробела для этого мало: слово шире строки плитка делит по буквам, и такой перенос может встать
# перед дефисом. Поэтому конец слова перед дефисом, до трех знаков, и сам дефис стоят в куске без переноса.
# Кусок короткий и помещается в любую плитку, начало слова переносится как обычно.
TAG_DASH = re.compile(r"(\S{1,3})(?:(\s+)-(?=\s)|-(?=\S))")


def _tag(badge: str) -> str:
    """Текст метки в HTML: все экранировано, слова те же, строка с дефиса не начинается."""
    out, last = [], 0
    for found in TAG_DASH.finditer(badge):
        out.append(H(badge[last:found.start()]))
        out.append(f'<span class="nb">{H(found.group(1))}{NBSP if found.group(2) else ""}-</span>')
        last = found.end()
    return "".join(out) + H(badge[last:])


def _signals_label(issue: dict[str, Any]) -> str:
    n = len(issue["signals"])
    return issue["labels"]["signals"] or f"Еще {n} {_count(n, 'сигнал', 'сигнала', 'сигналов')} {issue['span']}"


def _count(n: int, one: str, few: str, many: str) -> str:
    """1 сигнал, 3 сигнала, 5 сигналов."""
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else many


def _source_links(sources: list[dict[str, str]]) -> str:
    return "".join(
        f'<a href="{H(s["url"], quote=True)}" target="_blank" rel="noopener noreferrer">{H(s["title"])}, {H(s["date"])} ↗</a>'
        for s in sources)


def _rows_html(rows: list[dict[str, str]], labels: dict[str, str]) -> str:
    """Сводная таблица карточками: в строке таблицы пять длинных текстов, столбцами они читаются тяжело."""
    def row(r: dict[str, str]) -> str:
        pairs = "".join(f"<dt>{H(labels['col_' + key])}</dt><dd>{_rich(r[key])}</dd>" for key in TABLE_KEYS[1:])
        return f'<article class="row"><h3>{_rich(r["signal"])}</h3><dl>{pairs}</dl></article>'
    return "".join(row(r) for r in rows)


def _first_sentence(text: str) -> str:
    """Первая фраза первого абзаца без ссылок: описание большой плитки карты. Слова выпуска не меняются."""
    parts = _lines(text)
    first = _visible(parts[0]) if parts else ""
    found = SENTENCE_END.search(first)
    return first[:found.end()] if found else first


def _links(issue: dict[str, Any]) -> list[tuple[str, str]]:
    """Источники выпуска без повторов, в порядке появления на странице: подпись и адрес."""
    m, found = issue["main"], []
    for text in (issue["summary"], m["what"], (issue["figure"] or {}).get("note", ""), m["why"], m["product"], m["question"]):
        found += LINK.findall(text)
    found += [(f'{s["title"]}, {s["date"]}', s["url"]) for s in m["sources"]]
    for s in issue["signals"]:
        for key in ("text", "contour", "feature"):
            found += LINK.findall(s[key])
        found += [(f'{x["title"]}, {x["date"]}', x["url"]) for x in s["sources"]]
    for row in issue["table"]:
        for key in TABLE_KEYS:
            found += LINK.findall(row[key])
    for item in issue["noise"]:
        for value in item.values():
            found += LINK.findall(value)
    found += LINK.findall(issue["limits"])
    seen: set[str] = set()
    return [(title, url) for title, url in found if not (url in seen or seen.add(url))]


def _fonts() -> str:
    fonts = "".join(re.findall(r"@font-face\{[^}]*\}", FONTS_FROM.read_text(encoding="utf-8")))
    if not fonts:
        raise IssueError(f"в {FONTS_FROM.name} не нашлись шрифты Manrope для страницы")
    return fonts


def _minutes(markup: str) -> int:
    """Время чтения по словам готовой разметки. Считаются слова из букв, цифры и номера не в счет."""
    words = len(re.findall(r"[^\W\d_]{2,}", html.unescape(re.sub(r"<[^>]+>", " ", markup))))
    return max(1, round(words / READING_SPEED))


def _reading(minutes: int) -> str:
    return f"{minutes} {_count(minutes, 'минута', 'минуты', 'минут')} чтения"


def _page_shell(issue: dict[str, Any], meta: str, main: str, css: str) -> str:
    """Каркас страницы: шапка со сведениями о выпуске, содержимое колонки, подвал."""
    title = f"{issue['edition']} | {issue['audience']} | {issue['period_text']}"
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{H(title)}</title><meta name="description" content="{H(issue['subject'], quote=True)}"><meta name="robots" content="noindex, nofollow">
<style>{_fonts()}{css}</style></head><body>
<div class="progress" aria-hidden="true"></div>
<header class="top"><div class="top-in"><a class="brand" href="#top">NOWATER.TECH</a> <span class="meta">{meta}</span></div></header>
<main class="wrap" id="top">
{main}
<footer><p><strong>{SIGNATURE}</strong></p><p>NOWATER.TECH</p><p>Выпуск за {H(issue['period_text'])}</p><button id="print">Печать / PDF</button></footer></main>
<script>document.querySelector('#print').addEventListener('click',()=>window.print())</script></body></html>
"""


def _page_doc(issue: dict[str, Any], period: str, intro: str, bento: str, nav: str, read: str) -> str:
    """Страница выпуска недели: первый экран, карта, оглавление и колонка чтения."""
    number = issue["edition"][len(issue["name"]) + 2:]  # "Выпуск 6" или пусто
    # Время чтения считается по словам выпуска на странице, без карты и оглавления.
    meta = " ".join(f"<span>{H(x)}</span>" for x in (issue["name"], number, period, _reading(_minutes(intro + read))) if x)
    return _page_shell(issue, meta, f'{intro}\n{bento}\n<div class="layout">{nav}<article class="read">{read}</article></div>', CSS)


def page(issue: dict[str, Any]) -> str:
    m, L, signals, table, f = issue["main"], issue["labels"], issue["signals"], issue["table"], issue["figure"]

    def label(text: str, tag: str = "p") -> str:
        return f'<{tag} class="label">{H(text)}</{tag}>'

    def tags(badge: str, tag: str = "p") -> str:
        return f'<{tag} class="tags"><span class="tag">{_tag(badge)}</span></{tag}>' if badge else ""

    def lead(text: str) -> str:
        """Первый абзац набран крупнее: по нему читатель решает, читать ли раздел дальше."""
        parts = _lines(text)
        return (f'<p class="thesis">{_rich(parts[0])}</p>' if parts else "") + "".join(f"<p>{_rich(part)}</p>" for part in parts[1:])

    def ask(question: str) -> str:
        return f'<div class="panel ask">{label(L["question"])}{_p(question)}</div>' if question else ""

    def sources(items: list[dict[str, str]]) -> str:
        return f'<div class="sources">{_source_links(items)}</div>' if items else ""

    # Первый экран: тема письма, суть, карта выпуска.
    summary = _lines(issue["summary"])
    number = issue["edition"][len(issue["name"]) + 2:]  # "Выпуск 6" или пусто
    period = f"{_short_period(issue['start'], issue['end'])} {issue['end'].year}"
    intro = ('<div class="intro">' + label(" · ".join(x for x in (number, period) if x))
             + f'{_heading(1, issue["subject"], tail=True, dash=H1_DASH_LIMIT)}{label(L["summary"])}<p class="essence">{_rich(summary[0])}</p>'
             + "".join(f"<p>{_rich(part)}</p>" for part in summary[1:]) + "</div>")

    def tile(anchor: str, kind: str, inner: str) -> str:
        return f'<a class="tile{kind}" href="#{anchor}">{inner}</a>'

    def small(text: str, **how: int) -> str:
        """Текст малой плитки: длинное слово с дефисом в ней может перенестись по дефису, иначе оно выйдет за край."""
        return _typo(text, compound=TILE_COMPOUND_LIMIT, **how)

    tiles = [tile("main", " tile-hero", tags(m["badge"], "span") + f'<span class="t">{_typo(m["title"])}</span>'
                  f'<span class="d">{_typo(_first_sentence(m["why"]))}</span><span class="n">{H(L["main"])}</span>')]
    tiles += [tile(f"signal-{n}", "", tags(s["badge"], "span") + f'<span class="t">{small(s["title"])}</span><span class="n">{n:02d}</span>')
              for n, s in enumerate(signals, 2)]
    if f:
        # Тире в подписи цифры остается со словом перед ним, как в остальном тексте страницы. До 01.01.2027 оно
        # не было привязано: строка этой плитки на экране 640 px была 99 px. Теперь строка не уже 175 px, а связка
        # слова с тире до 16 знаков шрифтом 16 px по замеру занимает до 146 px.
        tiles.append(tile("figure", " tile-figure", f'<span class="v">{DIGIT_GROUPS.sub(NBSP, H(f["value"]))}</span>'
                          f'<span class="d">{small(f["caption"])}</span><span class="n">{H(L["figure"])}</span>'))
    if len(tiles) % 2 == 0:  # малых плиток нечетное число: последний ряд дополняет плитка сводной таблицы
        tiles.append(tile("product", "", f'<span class="t">{small(L["table"])}</span>'))
    bento = '<nav class="bento" aria-label="Карта выпуска">' + "".join(tiles) + "</nav>"

    figure = ""
    if f:
        figure = (f'<div class="figure" id="figure">{label(L["figure"])}<p class="value">{DIGIT_GROUPS.sub(NBSP, H(f["value"]))}</p>'
                  f'<p class="caption">{_typo(f["caption"])}</p>' + (_p(f["note"]) if f["note"] else "") + "</div>")
    main = (f'<section class="part" id="main">{label("01 · " + L["main"])}{tags(m["badge"])}{_heading(2, m["title"], tail=True)}'
            f'{label(L["what"], "h3")}{lead(m["what"])}{figure}{label(L["why"], "h3")}{_p(m["why"])}'
            f'<div class="panel" id="idea">{label(L["product"])}{_p(m["product"])}</div>{ask(m["question"])}{sources(m["sources"])}</section>')

    # Вопрос клиенту у сигнала: свой или из строки таблицы с тем же номером, как в письме.
    rows = table if len(table) == 1 + len(signals) else None

    def signal(n: int, s: dict[str, Any]) -> str:
        extra = " ".join(f"<strong>{H(L[name])}:</strong> {_rich(s[key])}."
                         for key, name in (("contour", "col_contour"), ("feature", "col_feature")) if s[key])
        question = s["question"] or (rows[n - 1]["question"] if rows else "")
        kick = f"{n:02d} · {s['short']}" if s["short"] else f"{n:02d}"
        return (f'<section class="part" id="signal-{n}">{label(kick)}{tags(s["badge"])}{_heading(2, s["title"], tail=True)}{lead(s["text"])}'
                + (f"<p>{extra}</p>" if extra else "") + ask(question) + sources(s["sources"]) + "</section>")

    noise = "".join(f"<li>{_rich(x['text'])}</li>" if "text" in x
                    else f"<li><strong>{H(x['topic'])}</strong>{NBSP}- {_rich(x['reason'])}</li>" for x in issue["noise"])
    links = _links(issue)
    read = (main + '<div id="signals">' + "".join(signal(n, s) for n, s in enumerate(signals, 2)) + "</div>"
            + f'<section class="part" id="product">{label(L["table"])}{_rows_html(table, L)}</section>'
            + (f'<section class="part" id="noise">{label(L["noise"])}<ul>{noise}</ul></section>' if noise else "")
            + (f'<section class="part" id="limits">{label(L["limits"])}{_p(issue["limits"])}</section>' if issue["limits"] else "")
            + (f'<section class="part" id="sources">{label("Источники")}<ol class="src">'
               + "".join(f'<li><a href="{H(url, quote=True)}" target="_blank" rel="noopener noreferrer">{_typo(title)}</a></li>' for title, url in links)
               + "</ol></section>" if links else ""))

    toc = [("main", "01", m["title"])] + [(f"signal-{n}", f"{n:02d}", s["title"]) for n, s in enumerate(signals, 2)]
    toc += [("product", "", L["table"])] + ([("noise", "", L["noise"])] if noise else [])
    toc += ([("limits", "", L["limits"])] if issue["limits"] else []) + ([("sources", "", "Источники")] if links else [])
    nav = ('<nav class="toc" aria-label="Содержание">' + label("Содержание") + "<ol>"
           + "".join(f'<li><a href="#{anchor}"><span class="k">{n}</span><span>{_typo(text)}</span></a></li>' for anchor, n, text in toc) + "</ol></nav>")

    return _page_doc(issue, period, intro, bento, nav, read)


def brand(page_html: str, url: str) -> str:
    """Значки, превью ссылки и og-теги nowater.tech - тем же скриптом, что у всех отчетов."""
    runner = shutil.which("node") or shutil.which("bun")
    if not runner:
        raise IssueError("нужен node или bun: без них не добавить оформление nowater.tech")
    done = subprocess.run([runner, str(ROOT / "scripts" / "brand-publications.mjs"), "--stdin", "--url", url],
                          input=page_html, text=True, capture_output=True, cwd=ROOT, timeout=60)
    if done.returncode != 0 or "NOWATER:BRAND:BEGIN" not in done.stdout:
        raise IssueError("оформление nowater.tech не добавилось: " + (done.stderr.strip() or "пустой ответ"))
    return done.stdout


# ---------- письмо ----------
# Письмо построено по пирамиде Минто и несет первый уровень чтения:
#   суть недели -> карта сути -> сигналы с заголовками-выводами -> вопрос клиенту -> одна кнопка.
# Читатель письма - продажи. Идеи фич, источники, сводная таблица, шум и оговорки читаются на странице.
#
# Оформление - темный вариант nowater.tech, собранный для почты:
#   три цвета текста (светлый, розовый, темный на розовой заливке), серого текста нет;
#   Manrope в почте не загружается, поэтому иерархию держат размер и жирность системного шрифта;
#   подпись блока стоит на своей строке, текст начинается с новой;
#   знаки, которые служили строке в файле, заменяет верстка: двоеточия после подписей, кавычки
#   вокруг вопроса, точка в конце сути и заголовков в письмо не идут.
# Верстка только на таблицах со стилями на самих элементах, без картинок.
# В письмо идет первый абзац каждого поля без ссылок на источники. Слова выпуска не меняются.
# Строка превью идет без хвоста невидимых символов: проверочное письмо с таким хвостом 24.11.2026
# не дошло до ящика на Яндексе, а то же письмо без него дошло. Причина не доказана, риск снят.

BG, PANEL, INK, ACCENT = "#131417", "#1A1C21", "#EEF2F8", "#E4A9CE"
FONT = "Manrope,-apple-system,BlinkMacSystemFont,'Segoe UI','Helvetica Neue',Helvetica,Arial,sans-serif"
TABLE = 'role="presentation" border="0" cellpadding="0" cellspacing="0" width="100%"'
MAIL_WIDTH, MAIL_PAD = 600, 24
SOURCE_BRACKETS = re.compile(r"\s*\((?:\s*\[[^\[\]\n]+\]\(https?://[^\s()<>\"']+\)\s*(?:,|и)?)+\s*\)")
SOURCES_SENTENCE = re.compile(r"(?:^|(?<=[.!?])\s+)Источники?:\s[^\n]*$")
SENTENCE_END = re.compile(r"(?<=[^\s.]{4})[.!?](?=\s+[А-ЯA-Z\"])")
QUOTED = re.compile(r"&quot;((?:[^&<]|&nbsp;|</?span[^>]*>){2,60}?)&quot;")
LETTER_LIMIT = 260  # абзац длиннее этого упаковщик не разбил: в письмо идет его первая фраза
READING_SPEED = 170  # слов в минуту


def _essence(text: str) -> str:
    """Что из поля выпуска идет в письмо: первый абзац без ссылок на источники."""
    parts = _lines(text)
    first = _visible(SOURCE_BRACKETS.sub("", SOURCES_SENTENCE.sub("", parts[0]))).strip()
    if len(parts) == 1 and len(first) > LETTER_LIMIT:
        end = SENTENCE_END.search(first)
        if end:
            first = first[:end.end()]
    return first


def _display(text: str) -> str:
    """Строка, поставленная крупно или отдельным блоком: без кавычек вокруг и без точки в конце."""
    text = text.strip()
    if len(text) > 2 and text[0] == text[-1] == '"':
        text = text[1:-1].strip()
    return text[:-1] if text.endswith(".") and not text.endswith("..") else text


def _soft(text: str, *, tail: bool = False, dash: int = CHAIN_LIMIT, pair: int = CHAIN_LIMIT) -> str:
    """Текст письма в HTML: с типографом, слова в кавычках внутри фразы выделены жирностью вместо кавычек."""
    return QUOTED.sub(r'<strong style="font-weight:700;">\1</strong>', _typo(text, tail=tail, dash=dash, pair=pair))


def _short_period(start: dt.date, end: dt.date) -> str:
    """17-23 ноября, 30 ноября - 6 декабря."""
    if start.month == end.month:
        return f"{start.day}-{end.day} {MONTHS[end.month - 1]}"
    return f"{start.day} {MONTHS[start.month - 1]} - {end.day} {MONTHS[end.month - 1]}"


def _font(size: int, line: int, weight: int = 400, color: str = INK, extra: str = "") -> str:
    return f"font-family:{FONT};font-size:{size}px;line-height:{line}px;font-weight:{weight};color:{color};{extra}"


def _label(text: str, *, top: int = 0, color: str = ACCENT) -> str:
    """Подпись блока: своя строка, обычные буквы, жирная."""
    return f'<p style="margin:{top}px 0 0 0;{_font(13, 18, 700, color)}">{H(text)}</p>'


def _body(text: str, *, top: int = 12) -> str:
    return "".join(f'<p style="margin:{top if i == 0 else 12}px 0 0 0;{_font(17, 27)}">{_soft(part, tail=True, dash=TEXT_DASH_LIMIT)}</p>'
                   for i, part in enumerate(_lines(text)))


def _zone(inner: str, *, top: int = 0, bottom: int = 0) -> str:
    """Зона письма во всю ширину: фон задан на каждой зоне, потому что почта может убрать фон обертки."""
    return (f'<table {TABLE}><tr><td bgcolor="{BG}" style="background-color:{BG};padding:{top}px {MAIL_PAD}px {bottom}px {MAIL_PAD}px;">'
            f"{inner}</td></tr></table>")


def _panel(inner: str, *, top: int) -> str:
    """Отдельный блок на темной плашке с розовой линией слева."""
    return (f'<table {TABLE} style="margin-top:{top}px;"><tr>'
            f'<td width="3" bgcolor="{ACCENT}" style="background-color:{ACCENT};width:3px;font-size:0;line-height:0;">&nbsp;</td>'
            f'<td bgcolor="{PANEL}" style="background-color:{PANEL};padding:20px 22px 22px 22px;">{inner}</td></tr></table>')


def _ask(label: str, question: str, *, top: int, size: int = 17, line: int = 25) -> str:
    """Вопрос клиенту: отдельный блок с розовой линией слева. Это то, что менеджер берет в разговор."""
    return _panel(_label(label) + f'<p style="margin:8px 0 0 0;{_font(size, line, 700)}">{_soft(_display(question), tail=True)}</p>', top=top)


def _mail_head(name: str, facts: list[str]) -> str:
    """Шапка письма: знак, название, строка сведений о выпуске."""
    # Первое сведение стоит по левому краю, последнее по правому: края строки совпадают с краями знака,
    # названия и плиток. Среднее занимает все место между ними, поэтому промежутки слева и справа от него равны.
    last = len(facts) - 1

    def fact(i: int, x: str) -> str:
        width = ' width="100%"'
        side = "left" if i == 0 else "right" if i == last else "center"
        if i in (0, last):
            return f'<td align="{side}" valign="top" style="white-space:nowrap;{_font(13, 18)}">{H(x).replace(" ", NBSP)}</td>'
        # Среднее сведение может перенестись на вторую строку: длинный период ("30 ноября - 6 декабря")
        # иначе выталкивает строку за край телефона шириной 320 px. По той же причине тире в периоде
        # к слову не привязано: связка "28 сентября -" в эту ячейку на таком телефоне не помещается.
        return f'<td{width} align="{side}" valign="top" style="padding:0 8px;{_font(13, 18)}">{_typo(x, dash=0)}</td>'

    cells = "".join(fact(i, x) for i, x in enumerate(facts))
    return _zone(
        f'<table {TABLE}><tr><td style="{_font(13, 18, 700, INK, "letter-spacing:0.02em;")}">NOWATER.TECH</td>'
        f'<td align="right" style="{_font(13, 18)}">{_typo(name)}</td></tr></table>'
        f'<table {TABLE} style="margin-top:8px;"><tr>{cells}</tr></table>', top=24)


def _mail_map(tiles: list[tuple[int, str]]) -> str:
    """Карта сути: по плитке на пункт, по две в ряд."""
    # Фон и розовая линия стоят на самой ячейке: ряд читается как одна плашка с двумя колонками,
    # и плитки одного ряда одной высоты, даже если в одной из них слова перенеслись на вторую строку.
    # На телефоне шириной 320 px строка в плитке - 104 px: связка слова с тире в нее не помещается, тире не привязано.
    def tile(n: int, short: str, span: str) -> str:
        return (f'<td {span} bgcolor="{PANEL}" valign="top" style="background-color:{PANEL};border-top:2px solid {ACCENT};padding:16px 16px 18px 16px;">'
                f'<p style="margin:0;{_font(13, 18, 700, ACCENT)}">{n:02d}</p>'
                f'<p style="margin:6px 0 0 0;{_font(17, 22, 700)}">{_typo(short, dash=0)}</p></td>')

    rows = []
    for i in range(0, len(tiles), 2):
        pair = tiles[i:i + 2]
        rows.append("<tr>" + ("".join(tile(n, short, 'width="50%"') for n, short in pair) if len(pair) == 2
                             else tile(*pair[0], 'colspan="2"')) + "</tr>")
    between = '<tr><td colspan="2" height="8" style="height:8px;font-size:0;line-height:0;">&nbsp;</td></tr>'
    return _zone(f'<table {TABLE}>{between.join(rows)}</table>', top=32) if tiles else ""


def _mail_figure(label: str, f: dict[str, str]) -> str:
    """Цифра: розовая плашка с числом, подписью и одной фразой о том, что оно значит."""
    return (f'<table {TABLE} style="margin-top:32px;"><tr><td bgcolor="{ACCENT}" style="background-color:{ACCENT};padding:22px 20px 24px 20px;">'
            + _label(label, color=BG)
            + f'<p style="margin:8px 0 0 0;{_font(36, 40, 700, BG, "letter-spacing:-0.02em;")}">{DIGIT_GROUPS.sub(NBSP, H(f["value"]))}</p>'
            + f'<p style="margin:8px 0 0 0;{_font(17, 24, 700, BG)}">{_typo(_display(f["caption"]))}</p>'
            + (f'<p style="margin:8px 0 0 0;{_font(17, 25, 400, BG)}">{_typo(_display(f["note"]), tail=True)}</p>' if f["note"] else "")
            + "</td></tr></table>")


def _mail_button(url: str, text: str) -> str:
    """Кнопка на страницу выпуска."""
    return _zone(
        f'<table {TABLE}><tr><td align="center" bgcolor="{ACCENT}" style="background-color:{ACCENT};mso-padding-alt:19px 20px;">'
        f'<a href="{url}" target="_blank" style="display:block;padding:19px 20px;{_font(17, 22, 700, BG)}text-decoration:none;mso-padding-alt:0;">'
        f"{text} &rarr;</a></td></tr></table>", top=56)


def _mail_sign() -> str:
    return _zone(f'<p style="margin:0;{_font(13, 18, 700)}">{SIGNATURE}</p><p style="margin:2px 0 0 0;{_font(13, 18)}">NOWATER.TECH</p>', top=40, bottom=48)


def _mail_doc(subject: str, preheader: str, inner: str) -> str:
    """Письмо целиком: строка превью и колонка шириной до 600 px."""
    hidden = (f'<div style="display:none;max-height:0;max-width:0;overflow:hidden;opacity:0;font-size:1px;line-height:1px;color:{BG};mso-hide:all;" '
              f'aria-hidden="true">{H(preheader)}</div>')
    return (
        f'<!doctype html><html lang="ru" dir="ltr" xmlns:o="urn:schemas-microsoft-com:office:office"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="dark">'
        f'<meta name="supported-color-schemes" content="dark"><title>{H(subject)}</title>'
        f'<!--[if mso]><xml><o:OfficeDocumentSettings><o:AllowPNG/><o:PixelsPerInch>96</o:PixelsPerInch></o:OfficeDocumentSettings></xml><![endif]-->'
        f'<style>body{{margin:0;padding:0;background-color:{BG};}}h1,h2,p{{mso-line-height-rule:exactly;}}</style></head>'
        f'<body style="margin:0;padding:0;background-color:{BG};"><div lang="ru" dir="ltr" style="margin:0;padding:0;background-color:{BG};">{hidden}'
        f'<!--[if mso]><table role="presentation" border="0" cellpadding="0" cellspacing="0" align="center" width="{MAIL_WIDTH}"><tr><td><![endif]-->'
        f'<div style="max-width:{MAIL_WIDTH}px;margin:0 auto;background-color:{BG};">'
        + inner
        + "</div><!--[if mso]></td></tr></table><![endif]--></div></body></html>")


def _letter(issue: dict[str, Any]) -> dict[str, Any]:
    """Содержание письма: какие слова выпуска в него идут. Верстка и текстовая версия берут их отсюда."""
    m, signals, table = issue["main"], issue["signals"], issue["table"]
    # Строки сводной таблицы идут в том же порядке, что и сигналы: первая - главный сигнал.
    rows = table if len(table) == 1 + len(signals) else None
    shorts = [m["short"]] + [s["short"] for s in signals]
    figure = issue["figure"]
    return {
        "essence": _essence(issue["summary"]),
        # Карта сути: по два-три слова на сигнал. Есть, только если слова даны у каждого сигнала.
        "map": [(n, short) for n, short in enumerate(shorts, 1)] if all(shorts) else [],
        "main": {"title": m["title"], "what": _essence(m["what"]), "why": _essence(m["why"]), "question": _essence(m["question"])},
        "signals": [{"n": n, "title": s["title"], "text": _essence(s["text"]), "question": _essence(q) if q else ""}
                    for n, s in enumerate(signals, 2)
                    # Свой вопрос сигнала важнее порядка строк таблицы.
                    for q in [s["question"] or (rows[n - 1]["question"] if rows else "")]],
        "figure": {"value": figure["value"], "caption": figure["caption"], "note": _essence(figure["note"]) if figure["note"] else ""} if figure else None,
    }


def mail(issue: dict[str, Any]) -> dict[str, str]:
    url, L, c = issue["url"], issue["labels"], _letter(issue)
    m, signals = c["main"], c["signals"]
    period = _short_period(issue["start"], issue["end"])
    preheader = issue["preheader"] or c["essence"]
    signals_label = _signals_label(issue)
    number = issue["edition"][len(issue["name"]) + 2:]  # "Выпуск 6" или пусто

    # --- шапка: знак, название, строка из трех сведений о выпуске ---
    def head(minutes: int) -> str:
        return _mail_head(issue["name"], [x for x in (number, period, _reading(minutes)) if x])

    # --- суть: одна фраза, самая крупная в письме ---
    essence = _zone(
        _label(L["summary"])
        + f'<p style="margin:8px 0 0 0;{_font(26, 33, 700, INK, "letter-spacing:-0.01em;")}">{_soft(_display(c["essence"]), tail=True)}</p>', top=48)

    # --- карта сути: по плитке на сигнал, по две в ряд ---
    tiles = c["map"]
    card_map = _mail_map(tiles)

    # --- главный сигнал: заголовок-вывод, что произошло, почему это важно, цифра, вопрос клиенту ---
    figure = _mail_figure(L["figure"], c["figure"]) if c["figure"] else ""
    main = _zone(
        f'<p style="margin:0;{_font(13, 18, 700, ACCENT)}">01</p>'
        f'<h1 style="margin:8px 0 0 0;{_font(26, 32, 700, INK, "letter-spacing:-0.01em;")}">{_typo(_display(m["title"]), tail=True)}</h1>'
        + _body(m["what"]) + _label(L["why"], top=24) + _body(m["why"], top=8)
        + figure + _ask(L["question"], m["question"], top=8 if figure else 24, size=20, line=28), top=56)

    # --- остальные сигналы: заголовок-вывод, одна фраза, вопрос клиенту ---
    def row(s: dict[str, Any]) -> str:
        return (f'<p style="margin:{24 if s["n"] == 2 else 48}px 0 0 0;{_font(13, 18, 700, ACCENT)}">{s["n"]:02d}</p>'
                f'<h2 style="margin:8px 0 0 0;{_font(20, 26, 700)}">{_typo(_display(s["title"]), tail=True)}</h2>'
                + _body(s["text"]) + (_ask(L["question"], s["question"], top=24) if s["question"] else ""))

    signal_list = _zone(_label(signals_label) + "".join(row(s) for s in signals), top=56) if signals else ""

    # --- одна кнопка на весь выпуск и подпись ---
    button = _mail_button(url, "Весь выпуск на сайте")
    sign = _mail_sign()

    # Время чтения - по словам готового письма.
    rest = essence + card_map + main + signal_list + button + sign
    minutes = _minutes(head(1) + rest)
    body = _mail_doc(issue["subject"], preheader, head(minutes) + rest)

    # Текстовая версия повторяет письмо: подпись на своей строке, под ней текст.
    text = [" / ".join(x for x in ("NOWATER.TECH", issue["name"], number, period, _reading(minutes)) if x), "",
            L["summary"], _display(c["essence"]), ""]
    text += [f"{n:02d} {short}" for n, short in tiles] + ([""] if tiles else [])
    text += [f"01 {_display(m['title'])}", m["what"], "", L["why"], m["why"]]
    if c["figure"]:
        f = c["figure"]
        text += ["", L["figure"], f["value"], _display(f["caption"])] + ([_display(f["note"])] if f["note"] else [])
    text += ["", L["question"], _display(m["question"])]
    if signals:
        text += ["", signals_label]
        for s in signals:
            text += ["", f"{s['n']:02d} {_display(s['title'])}", s["text"]]
            text += ["", L["question"], _display(s["question"])] if s["question"] else []
    text += ["", "Весь выпуск на сайте", url, "", SIGNATURE, "NOWATER.TECH"]
    return {"period": issue["slug"], "url": url, "subject": issue["subject"], "html": body, "text": "\n".join(text) + "\n"}

# ---------- внеочередной выпуск ----------
# Поздравление, обзор года, письмо по особому поводу: выпуск вне недельного ритма, в файле стоит "kind": "special".
# Путь тот же, что у еженедельного: ветка radar-issue/ПЕРИОД, контрольная копия, слияние, отправка.
# Чем отличается:
#   период любой, кроме ровно семи дней: адрес страницы не должен совпасть с адресом выпуска недели.
#     Наблюдатель на сервере берет в работу выпуск, у которого конец периода - сегодня или не раньше 10 дней назад;
#   вместо сигналов - приветствие (greeting), вступление (summary) и пункты (items) с источниками в тексте;
#   в конце слово автора (closing) и приглашение со ссылкой (invite). Поэтому ссылок в письме две:
#     кнопка на страницу выпуска и ссылка приглашения. Идей фич, вопросов клиенту и сводной таблицы нет;
#   верстка своя. Акцент один - розовая открытка с приветствием, остальное держат темные плитки и крупные
#     цифры. Страница симметрична: открытка, карта пунктов плитками и справочная часть занимают всю ширину
#     сайта, текст стоит между ними по центру колонкой до 720 px, сбоку от текста ничего нет. Письмо:
#     открытка во всю ширину, вступление, пункты плитками, кнопка. Цвета и размеры шрифта письма те же,
#     что у еженедельного. В письмо идет первый абзац вступления и каждого пункта, слово автора и приглашение
#     идут целиком. Страница несет выпуск слово в слово.
# Формат - radar/example-special.json.
SPECIAL_LABELS = {
    "items": "Главное",
    "closing": "Слово автора",
    "invite": "Приглашение",
    "limits": "Ограничения",
    "button": "Весь выпуск на сайте",
}
SPECIAL_CSS = (
    "body{font-size:18px}"
    "h1{margin:0;font-size:clamp(32px,7.4vw,96px);line-height:1.03;font-weight:400;overflow-wrap:break-word;text-wrap:balance}"
    "h2{margin:0;font-size:clamp(26px,3.6vw,40px);line-height:1.1;font-weight:400;text-wrap:balance}"
    # Открытка: приветствие - главное в выпуске и единственное розовое поле страницы. Первая строка - заголовок
    # страницы, остальные - строки под ней. Без приветствия на этом месте стоит заголовок обзора на темном фоне.
    ".hello{margin:clamp(16px,3vw,40px) 0 0;padding:clamp(52px,8vw,108px) clamp(20px,5vw,72px);background:#E4A9CE;color:#131417;text-align:center}"
    ".hello.plain{padding-bottom:0;background:none;color:inherit}.plain h1{font-size:clamp(32px,5vw,64px);line-height:1.06}"
    ".wish{margin:8px 0 0;font-size:clamp(19px,2.4vw,30px);line-height:1.3;text-wrap:balance}h1+.wish{margin-top:clamp(20px,2.8vw,36px)}"
    ".heart{display:inline-block;width:.8em;height:.8em;vertical-align:-.06em;fill:currentColor;transform-box:fill-box;transform-origin:center}"
    # Единственное движение страницы: сердце бьется три раза после загрузки. Только если человек не просил меньше движения.
    "@media (prefers-reduced-motion:no-preference){.heart{animation:beat 1.6s ease-in-out .8s 3}}"
    "@keyframes beat{0%,40%,100%{transform:scale(1)}14%{transform:scale(1.24)}27%{transform:scale(.95)}}"
    # Вступление: одна крупная фраза по центру под открыткой. Заголовок обзора стоит над ней, если он дан вместе с приветствием.
    ".lead{max-width:820px;margin:0 auto;padding:clamp(48px,7vw,96px) 0 0;text-align:center}"
    ".lead p{margin:14px 0 0}.lead p:first-of-type{margin:0;font-size:clamp(19px,2.1vw,25px);line-height:1.5;text-wrap:balance}"
    ".lead h2{margin:0 0 24px}"
    # Карта пунктов: плитка на пункт, она же оглавление. Соседние пункты с одной меткой стоят колонкой под этой
    # меткой, у единственной плитки колонки заголовок крупнее. Колонки объявлены только на широком экране.
    ".map{padding:clamp(56px,8vw,112px) 0 0}.map h2{text-align:center;font-size:clamp(28px,4.6vw,56px);line-height:1.05}.map .num{color:#E4A9CE}"
    ".groups,.flat{display:grid;grid-template-columns:1fr;gap:32px 12px;margin:clamp(28px,4vw,56px) 0 0}"
    ".flat{grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:12px}"
    ".group{display:grid;grid-template-rows:auto;grid-auto-rows:1fr;gap:12px;min-width:0}"
    ".tile{display:flex;flex-direction:column;justify-content:space-between;gap:36px;min-width:0;min-height:156px;padding:22px 24px 26px;"
    "background:#1A1C21;color:#EEF2F8;text-decoration:none}.tile:hover{background:#21242B}"
    ".tile .k{font-size:13px;line-height:18px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:#E4A9CE}"
    ".tile .t{font-size:clamp(19px,1.8vw,22px);line-height:1.25;overflow-wrap:anywhere;text-wrap:balance}"
    "@media (min-width:860px){.groups{grid-template-columns:repeat(var(--n),minmax(0,1fr));gap:12px}"
    ".group .tile:first-of-type:last-of-type .t{font-size:clamp(24px,2.5vw,30px);line-height:1.15}}"
    # Текст выпуска: колонка по центру. У пункта крупный номер, линия и метка, заголовок-вывод, первый абзац
    # крупнее остальных, под ним цифры пункта плитками.
    ".read{max-width:720px;margin:0 auto;padding:clamp(72px,10vw,136px) 0 0}"
    ".part{scroll-margin-top:84px;margin:0 0 clamp(64px,9vw,112px)}"
    ".kick{display:flex;align-items:center;gap:18px;margin:0}.kick .line{flex:1;height:1px;background:" + RULE + "}"
    ".kick .k{font-size:clamp(40px,5.4vw,60px);line-height:1;color:#E4A9CE}"
    ".part h2{margin-top:24px}.part h2+p{margin-top:24px;font-size:clamp(18px,2vw,20px);line-height:1.6}"
    ".part>.label+h2{margin-top:10px}.part>.label+p{margin-top:10px}"
    ".stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,250px),1fr));gap:12px;margin:32px 0 30px}"
    ".stat{min-width:0;padding:22px 24px 24px;background:#1A1C21}.stat p{margin:0}"
    ".stat .value{font-size:clamp(30px,4vw,38px);line-height:1.1;color:#E4A9CE}"
    ".stat .caption{margin-top:10px;font-size:16px;line-height:1.45;text-wrap:balance}.stat .note{margin-top:10px;font-size:13px;line-height:1.4}"
    ".say{padding:clamp(24px,4vw,40px);background:#1A1C21}"
    ".cta{display:inline-block;margin-top:6px;border:1px solid #E4A9CE;padding:12px 20px;font-size:16px;line-height:22px;font-weight:700;text-decoration:none}"
    # Справочная часть - ограничения и источники: шрифт на ступень меньше, на широком экране две колонки во всю ширину.
    ".refs{display:grid;grid-template-columns:1fr;gap:48px;max-width:720px;margin:0 auto;padding:40px 0 72px;border-top:1px solid " + RULE + "}"
    ".note{scroll-margin-top:84px;min-width:0}.note p:not(.label),.src li{font-size:15px;line-height:24px}.note p:not(.label){margin-top:10px}"
    ".src{margin:10px 0 0;padding-left:22px}.src li{margin-top:6px;overflow-wrap:anywhere}.src li::marker{color:#E4A9CE}"
    "@media (min-width:960px){.refs{max-width:none;grid-template-columns:minmax(0,5fr) minmax(0,6fr);gap:72px}"
    ".refs>.note:only-child{grid-column:1/-1;width:100%;max-width:720px;margin:0 auto}}"
    "footer{border-top:1px solid " + RULE + ";padding:24px 0 56px;font-size:14px;line-height:20px}footer p{margin:0}footer strong{font-weight:700}"
    "button{margin-top:20px;font:inherit;font-size:14px;line-height:20px;font-weight:700;background:none;border:1px solid #E4A9CE;color:#E4A9CE;padding:10px 18px;cursor:pointer}"
    "@media (max-width:639px){body{font-size:17px}.top-in,.wrap{padding-left:16px;padding-right:16px}.top-in{font-size:13px}"
    ".lead,.map h2{text-align:left}}"
    "@media (max-width:859px){.tile{min-height:0;gap:18px}}"
    "@media print{.progress,.map,button{display:none}.top{position:static}body{background:#fff;color:#000}"
    "a,.label,.kick .k,.stat .value{color:#333}.hello{background:none;border:1px solid #999;color:#000}.stat,.say{background:#f5f5f5}.cta{border-color:#999}"
    "a[href^=\"http\"]:after{content:\" (\" attr(href) \")\";font-size:9px;word-break:break-all}}"
)
MAX_ITEMS = 6
# Приветствие стоит в письме крупнее всего. На телефоне шириной 320 px строка письма - 272 px: слово первой
# строки (36 px) длиннее 12 знаков и слово остальных строк (20 px) длиннее 22 знаков в нее не помещаются.
HELLO_WORD_LIMIT = 12
WISH_WORD_LIMIT = 22
# Строки открытки стоят по центру. Два последних слова такой строки связаны, только если в них вместе до 12 знаков:
# длинная связка на телефоне оставляет слово перед ней одно на строке.
WISH_PAIR_LIMIT = 12
WISH_WIDTH = 380  # ширина строк под заголовком открытки в письме: фраза делится на строки близкой длины
# Конец первой фразы приветствия: восклицательный или вопросительный знак, либо точка после слова от трех букв.
GREETING_END = re.compile(r"(?:[!?]|(?<=[^\s.]{3})\.)(?=\s+[А-ЯA-Z\"])")
# Сердце - единственный знак-рисунок, который можно поставить в выпуск, и только в приветствие: эмодзи в остальном
# тексте запрещены. Оно стоит на розовой открытке цветом ее текста: в письме это знак текста, на странице - рисунок.
# После знака в письме идет указание показывать его буквой, а не цветной картинкой (U+FE0E).
HEART = "♥"
HEART_MAIL = f'<span style="color:{BG};">&#9829;&#65038;</span>'
HEART_PAGE = ('<svg class="heart" viewBox="0 0 24 24" role="img" aria-label="сердце">'
              '<path d="M12 20.5 3.6 12.1A5.23 5.23 0 0 1 11 4.7l1 1 1-1a5.23 5.23 0 0 1 7.4 7.4z"/></svg>')
# Название выпуска стоит в шапке письма одной строкой после названия рассылки. На телефоне шириной 320 px
# строка шапки - 272 px: название длиннее 20 знаков в нее не помещается.
EDITION_LIMIT = 20
# Цифры пункта стоят на странице плитками по две в ряд: больше двух и число длиннее 16 знаков в плитку не помещаются.
MAX_FIGURES = 2
FIGURE_VALUE_LIMIT = 16
NUMBER = re.compile(r"(?<![&#\w])\d+(?![\w;])")


def _greeting(text: str) -> list[str]:
    """Приветствие по строкам: первая стоит заголовком, остальные - строками под ней. Слова не меняются.

    Строки задает автор переводом строки. Приветствие, записанное одной строкой, делится по фразам."""
    lines = _lines(text)
    if len(lines) != 1:
        return lines
    parts, start = [], 0
    for end in GREETING_END.finditer(lines[0]):
        parts.append(lines[0][start:end.end()].strip())
        start = end.end()
    return [part for part in parts + [lines[0][start:].strip()] if part]


def check_special(issue: Any) -> dict[str, Any]:
    """Проверенный внеочередной выпуск или IssueError со всеми нарушениями сразу."""
    problems: list[str] = []
    if not isinstance(issue, dict):
        raise IssueError("выпуск должен быть объектом JSON, как в radar/example-special.json")
    period = issue.get("period") if isinstance(issue.get("period"), dict) else {}
    start = _date(period.get("start"), "period.start", problems)
    end = _date(period.get("end"), "period.end", problems)
    if start and end and end < start:
        problems.append("period: конец периода раньше начала")
    if start and end and (end - start).days == 6:
        problems.append("period: у внеочередного выпуска период не равен неделе, иначе адрес его страницы совпадет с выпуском недели")
    subject = _text(issue.get("subject"), "subject", problems)
    if subject and len(subject.split()) > 10:
        problems.append("subject: тема длиннее 10 слов")
    name = _text(issue.get("name") or "AI-радар", "name", problems)
    edition = _text(issue.get("edition"), "edition", problems, heading=True)
    if len(edition) > EDITION_LIMIT:
        problems.append(f"edition: название выпуска длиннее {EDITION_LIMIT} знаков не помещается в шапку письма на телефоне")
    # Правила текста проверяются на приветствии без сердца: сердце - единственный разрешенный в нем знак-рисунок.
    greeting = issue.get("greeting")
    hearty = isinstance(greeting, str) and HEART in greeting
    greeting = _text(greeting.replace(HEART, " ") if hearty else greeting, "greeting", problems, required=False, heading=True) and str(issue["greeting"])
    clean: dict[str, Any] = {
        "kind": "special",
        "name": name,
        "edition": f"{name}. {edition}",
        "labels": _labels(issue.get("labels"), SPECIAL_LABELS, problems),
        "audience": _text(issue.get("audience") or "Авито Товары", "audience", problems),
        "subject": subject,
        # Заголовок обзора. Без приветствия он стоит заголовком страницы, и если его нет, там стоит тема письма.
        # С приветствием заголовок страницы - первая строка приветствия, а заголовок обзора идет над вступлением.
        "title": _text(issue.get("title"), "title", problems, required=False),
        "preheader": _text(issue.get("preheader"), "preheader", problems, required=False),
        "period_label": _text(issue.get("period_label"), "period_label", problems, required=False, heading=True),
        "greeting": _greeting(greeting),
        "summary": _text(issue.get("summary"), "summary", problems),
        "limits": _text(issue.get("limits"), "limits", problems, required=False),
        "items": [],
        "closing": None,
        "invite": None,
    }
    for n, line in enumerate(clean["greeting"]):
        limit, size = (HELLO_WORD_LIMIT, 36) if n == 0 else (WISH_WORD_LIMIT, 20)
        longest = max((word.strip('.,!?:"()' + HEART) for word in line.split()), key=len, default="")
        if len(longest) > limit:
            problems.append(f'greeting: слово "{longest}" длиннее {limit} знаков, на телефоне шириной 320 px '
                            f"оно не поместится в строку шрифтом {size} px")
    items = issue.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        problems.append(f"items: от 1 до {MAX_ITEMS} пунктов")
        items = []
    for n, item in enumerate(items, 1):
        item = item if isinstance(item, dict) else {}
        place = f"items[{n}]"
        text = _text(item.get("text"), f"{place}.text", problems)
        if text and not LINK.search(text):
            problems.append(f"{place}.text: нужен источник ссылкой [текст](https://адрес) в тексте")
        # Цифры пункта: одна записью или до двух списком. Они стоят только на странице, под первым абзацем пункта.
        given = item.get("figure")
        given = [] if given is None else given if isinstance(given, list) else [given]
        if len(given) > MAX_FIGURES:
            problems.append(f"{place}.figure: у пункта не больше {MAX_FIGURES} цифр")
        figures = []
        for k, figure in enumerate(given[:MAX_FIGURES], 1):
            figure = figure if isinstance(figure, dict) else {}
            where = f"{place}.figure" + (f"[{k}]" if len(given) > 1 else "")
            value = _text(figure.get("value"), f"{where}.value", problems, heading=True)
            if len(value) > FIGURE_VALUE_LIMIT:
                problems.append(f"{where}.value: число длиннее {FIGURE_VALUE_LIMIT} знаков не помещается в плитку")
            figures.append({"value": value,
                            "caption": _text(figure.get("caption"), f"{where}.caption", problems, heading=True),
                            "note": _text(figure.get("note"), f"{where}.note", problems, required=False)})
        clean["items"].append({
            "title": _text(item.get("title"), f"{place}.title", problems),
            "text": text,
            "badge": _text(item.get("badge"), f"{place}.badge", problems, required=False),
            "figures": figures,
        })
    closing = issue.get("closing")
    if closing is not None:
        closing = closing if isinstance(closing, dict) else {}
        clean["closing"] = {"title": _text(closing.get("title"), "closing.title", problems, required=False),
                            "text": _text(closing.get("text"), "closing.text", problems)}
    invite = issue.get("invite")
    if invite is not None:
        invite = invite if isinstance(invite, dict) else {}
        url = str(invite.get("url") or "").strip()
        if not re.fullmatch(r"https://[^\s\"'<>]+", url):
            problems.append("invite.url: нужна ссылка, начинающаяся с https://")
        clean["invite"] = {"text": _text(invite.get("text"), "invite.text", problems), "url": url,
                           "button": _text(invite.get("button"), "invite.button", problems, heading=True)}
    if problems:
        raise IssueError("Выпуск не собран, поправьте:\n- " + "\n- ".join(problems))
    assert start and end
    clean["start"], clean["end"] = start, end
    clean["slug"] = f"{start:%d.%m}-{end:%d.%m.%y}"
    clean["url"] = BASE_URL + clean["slug"]
    clean["period_text"] = f"{_human_date(start, year=start.year != end.year)} - {_human_date(end)}"
    return clean


def _special_links(issue: dict[str, Any]) -> list[tuple[str, str]]:
    """Источники внеочередного выпуска без повторов, в порядке появления на странице."""
    found = LINK.findall(issue["summary"])
    for item in issue["items"]:
        found += LINK.findall(item["text"])
        for figure in item["figures"]:
            found += LINK.findall(figure["note"])
    for part in (issue["closing"], issue["invite"]):
        found += LINK.findall(part["text"]) if part else []
    found += LINK.findall(issue["limits"])
    seen: set[str] = set()
    return [(title, url) for title, url in found if not (url in seen or seen.add(url))]


def _special_period(issue: dict[str, Any], *, year: bool) -> str:
    return issue["period_label"] or (_short_period(issue["start"], issue["end"]) + (f" {issue['end'].year}" if year else ""))


def _kick(n: int, badge: str, between: str) -> str:
    """Строка над заголовком пункта: номер и метка, если она есть."""
    return f"{n:02d}" + (f"{between}{badge}" if badge else "")


def _hello(markup: str) -> str:
    """Первая строка приветствия на открытке: обращение до запятой стоит своей строкой. Слова не меняются."""
    return re.sub(r",(?:\s|&nbsp;)+", ",<br>", markup, count=1)


def _groups(items: list[dict[str, Any]]) -> list[tuple[str, list[tuple[int, dict[str, Any]]]]]:
    """Соседние пункты с одной меткой: так карта пунктов показывает, о ком каждая часть выпуска."""
    groups: list[tuple[str, list[tuple[int, dict[str, Any]]]]] = []
    for n, item in enumerate(items, 1):
        if groups and groups[-1][0] == item["badge"]:
            groups[-1][1].append((n, item))
        else:
            groups.append((item["badge"], [(n, item)]))
    return groups


def page_special(issue: dict[str, Any]) -> str:
    L, items, closing, invite = issue["labels"], issue["items"], issue["closing"], issue["invite"]
    edition = issue["edition"][len(issue["name"]) + 2:]

    def label(text: str) -> str:
        return f'<p class="label">{H(text)}</p>'

    # Открытка и вступление. Приветствие - главное в выпуске: первая строка стоит заголовком страницы, остальные -
    # строками под ней, каждая своим абзацем. Без приветствия заголовок страницы - заголовок обзора или тема письма.
    hello, *wishes = issue["greeting"] or [""]
    about = ""
    if hello:
        hero = ('<div class="hello">' + f"<h1>{_hello(_typo(hello, tail=True, dash=H1_DASH_LIMIT))}</h1>"
                + "".join(f'<p class="wish">{_typo(wish, tail=True, pair=WISH_PAIR_LIMIT)}</p>' for wish in wishes) + "</div>").replace(HEART, HEART_PAGE)
        about = f'<h2>{_typo(issue["title"], tail=True)}</h2>' if issue["title"] else ""
    else:
        hero = f'<div class="hello plain"><h1>{_typo(issue["title"] or issue["subject"], tail=True, dash=H1_DASH_LIMIT)}</h1></div>'
    intro = f'{hero}\n<div class="lead">{about}{_p(issue["summary"])}</div>'

    # Карта пунктов под своей подписью, она же оглавление. Две-три группы соседних пунктов с одной меткой стоят
    # колонками под этой меткой. Иначе плитки идут подряд, и метка стоит в самой плитке.
    def tile(n: int, item: dict[str, Any], badge: str = "") -> str:
        return (f'<a class="tile" href="#item-{n}"><span class="k">{H(_kick(n, badge, " · "))}</span>'
                f'<span class="t">{_typo(item["title"])}</span></a>')

    groups = _groups(items)
    if 2 <= len(groups) <= 3 and all(badge for badge, _ in groups):
        tiles = (f'<div class="groups" style="--n:{len(groups)}">'
                 + "".join(f'<div class="group">{label(badge)}' + "".join(tile(n, item) for n, item in members) + "</div>"
                           for badge, members in groups) + "</div>")
    else:
        tiles = '<div class="flat">' + "".join(tile(n, item, item["badge"]) for n, item in enumerate(items, 1)) + "</div>"
    heading = NUMBER.sub(r'<span class="num">\g<0></span>', _typo(L["items"], tail=True))
    nav = f'<nav class="map" aria-label="Содержание"><h2>{heading}</h2>{tiles}</nav>'

    def part(n: int, item: dict[str, Any]) -> str:
        first, *rest = _lines(item["text"])
        stats = ""
        if item["figures"]:
            stats = '<div class="stats">' + "".join(
                f'<div class="stat"><p class="value">{DIGIT_GROUPS.sub(NBSP, _typo(f["value"]))}</p><p class="caption">{_typo(f["caption"])}</p>'
                + (f'<p class="note">{_rich(f["note"])}</p>' if f["note"] else "") + "</div>" for f in item["figures"]) + "</div>"
        kick = (f'<p class="kick"><span class="k">{n:02d}</span><span class="line"></span>'
                + (f'<span class="label">{H(item["badge"])}</span>' if item["badge"] else "") + "</p>")
        return (f'<section class="part" id="item-{n}">{kick}<h2>{_typo(item["title"], tail=True)}</h2>'
                f'{_p(first)}{stats}{"".join(_p(x) for x in rest)}</section>')

    links = _special_links(issue)
    read = "".join(part(n, item) for n, item in enumerate(items, 1))
    if closing:
        read += (f'<section class="part say" id="closing">{label(L["closing"])}'
                 + (f'<h2>{_typo(closing["title"], tail=True)}</h2>' if closing["title"] else "") + _p(closing["text"]) + "</section>")
    if invite:
        read += (f'<section class="part" id="invite">{label(L["invite"])}{_p(invite["text"])}'
                 f'<p><a class="cta" href="{H(invite["url"], quote=True)}" target="_blank" rel="noopener noreferrer">{_typo(invite["button"])} &rarr;</a></p></section>')
    refs = ""
    if issue["limits"]:
        refs += f'<div class="note" id="limits">{label(L["limits"])}{_p(issue["limits"])}</div>'
    if links:
        refs += (f'<div class="note" id="sources">{label("Источники")}<ol class="src">'
                 + "".join(f'<li><a href="{H(url, quote=True)}" target="_blank" rel="noopener noreferrer">{_typo(title)}</a></li>' for title, url in links)
                 + "</ol></div>")
    refs = f'\n<section class="refs">{refs}</section>' if refs else ""

    # В шапке страницы - знак слева, название рассылки, название выпуска и период справа.
    meta = " ".join(f"<span>{H(x)}</span>" for x in (issue["name"], edition, _special_period(issue, year=True)) if x)
    return _page_shell(issue, meta, f'{intro}\n{nav}\n<article class="read">{read}</article>{refs}', BASE_CSS + SPECIAL_CSS)


def mail_special(issue: dict[str, Any]) -> dict[str, str]:
    url, L, closing, invite = issue["url"], issue["labels"], issue["closing"], issue["invite"]
    edition = issue["edition"][len(issue["name"]) + 2:]
    lead = _essence(issue["summary"])
    preheader = issue["preheader"] or lead
    # В письмо идет первый абзац каждого пункта без ссылок на источники. Слова выпуска не меняются.
    items = [{"kick": _kick(n, item["badge"], " "), "title": item["title"], "text": _essence(item["text"])}
             for n, item in enumerate(issue["items"], 1)]

    # --- шапка: знак и название выпуска двумя строками ---
    head = _zone(f'<p style="margin:0;{_font(13, 18, 700, INK, "letter-spacing:0.02em;")}">NOWATER.TECH</p>'
                 f'<p style="margin:2px 0 0 0;{_font(13, 18)}">{_typo(issue["edition"])}</p>', top=24, bottom=24)

    # --- открытка и вступление. Приветствие - главное в письме: розовое поле во всю ширину письма, первая строка
    # стоит самым крупным шрифтом, остальные под ней по центру. Вступление с приветствием - обычный абзац,
    # без приветствия - самая крупная фраза письма. Блоки письма идут во всю его ширину, а текст в них и между
    # ними стоит на одной левой линии. ---
    balance = "text-wrap:balance;"
    hello, *wishes = issue["greeting"] or [""]
    if hello:
        center = "text-align:center;" + balance
        card = (f'<table {TABLE}><tr><td align="center" bgcolor="{ACCENT}" style="background-color:{ACCENT};padding:44px {MAIL_PAD}px 46px {MAIL_PAD}px;">'
                f'<h1 style="margin:0;{_font(36, 42, 700, BG, "letter-spacing:-0.02em;" + center)}">{_hello(_soft(hello, tail=True))}</h1>'
                + "".join(f'<p style="margin:{18 if i == 0 else 6}px auto 0 auto;max-width:{WISH_WIDTH}px;{_font(20, 28, 400, BG, center)}">'
                          f"{_soft(wish, tail=True, pair=WISH_PAIR_LIMIT)}</p>" for i, wish in enumerate(wishes))
                + "</td></tr></table>").replace(HEART, HEART_MAIL)
        opening = card + _zone(f'<p style="margin:0;{_font(17, 27)}">{_soft(lead, tail=True, dash=TEXT_DASH_LIMIT)}</p>', top=36)
    else:
        opening = _zone(f'<p style="margin:0;{_font(26, 33, 700, INK, "letter-spacing:-0.01em;")}">{_soft(_display(lead), tail=True)}</p>', top=24)

    # --- пункты под своей подписью, каждый своей плиткой: номер и метка, заголовок-вывод, первый абзац ---
    def tile(item: dict[str, Any]) -> str:
        return (f'<tr><td bgcolor="{PANEL}" style="background-color:{PANEL};padding:22px {MAIL_PAD}px 26px {MAIL_PAD}px;">'
                f'<p style="margin:0;{_font(13, 18, 700, ACCENT)}">{H(item["kick"]).replace(" ", NBSP, 1)}</p>'
                f'<h2 style="margin:6px 0 0 0;{_font(20, 26, 700, INK, balance)}">{_typo(_display(item["title"]), tail=True)}</h2>'
                + _body(item["text"]) + "</td></tr>")

    def gap(height: int) -> str:
        return f'<tr><td height="{height}" bgcolor="{BG}" style="height:{height}px;background-color:{BG};font-size:0;line-height:0;">&nbsp;</td></tr>'

    item_list = (_zone(f'<h2 style="margin:0;{_font(26, 33, 700, INK, "letter-spacing:-0.01em;")}">{_typo(L["items"], tail=True)}</h2>', top=44)
                 + f'<table {TABLE}>{gap(20)}{gap(12).join(tile(item) for item in items)}</table>')

    # --- слово автора: отдельный блок с линией слева, идет в письмо целиком ---
    closing_block = ""
    if closing:
        inner = _label(L["closing"])
        if closing["title"]:
            inner += f'<p style="margin:8px 0 0 0;{_font(20, 28, 700)}">{_soft(_display(closing["title"]), tail=True)}</p>'
        inner += _body(_visible(closing["text"]))
        closing_block = _zone(_panel(inner, top=0), top=56)

    button = _mail_button(url, _typo(L["button"]))

    # --- приглашение: текст и вторая ссылка письма, кнопка с рамкой, чтобы не спорить с кнопкой на страницу ---
    invite_block = ""
    if invite:
        invite_block = _zone(
            _label(L["invite"]) + _body(_visible(invite["text"]), top=8)
            + f'<table {TABLE} style="margin-top:20px;"><tr><td align="center" style="border:1px solid {ACCENT};mso-padding-alt:17px 20px;">'
            f'<a href="{H(invite["url"], quote=True)}" target="_blank" style="display:block;padding:17px 20px;{_font(17, 22, 700, ACCENT)}text-decoration:none;mso-padding-alt:0;">'
            f'{_typo(invite["button"])} &rarr;</a></td></tr></table>', top=48)

    body = _mail_doc(issue["subject"], preheader, head + opening + item_list + closing_block + button + invite_block + _mail_sign())

    # Текстовая версия повторяет письмо: те же строки в том же порядке.
    text = [" / ".join(("NOWATER.TECH", issue["name"], edition, _special_period(issue, year=False))), ""]
    text += [hello, *wishes, "", lead] if hello else [_display(lead)]
    text += ["", L["items"]]
    for item in items:
        text += ["", item["kick"], _display(item["title"]), item["text"]]
    if closing:
        text += ["", L["closing"]] + ([_display(closing["title"])] if closing["title"] else []) + _lines(_visible(closing["text"]))
    text += ["", L["button"], url]
    if invite:
        text += ["", L["invite"]] + _lines(_visible(invite["text"])) + [invite["button"], invite["url"]]
    text += ["", SIGNATURE, "NOWATER.TECH"]
    return {"period": issue["slug"], "url": url, "subject": issue["subject"], "html": body, "text": "\n".join(text) + "\n"}


def build(data: Any) -> tuple[dict[str, Any], str, dict[str, str]]:
    """Проверенный выпуск, его страница и письмо. Вид выпуска стоит в поле kind: без него выпуск еженедельный."""
    kind = data.get("kind") if isinstance(data, dict) else None
    if kind not in (None, "special"):
        raise IssueError(f"kind: такого вида выпуска нет (\"{kind}\"), есть special - внеочередной выпуск")
    if kind == "special":
        issue = check_special(data)
        return issue, page_special(issue), mail_special(issue)
    issue = check(data)
    return issue, page(issue), mail(issue)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Страница и письмо AI-радара из JSON выпуска")
    parser.add_argument("issue", type=Path, help="файл выпуска в формате radar/example-issue.json или radar/example-special.json")
    parser.add_argument("--out", type=Path, required=True, help="папка для page.html, mail.json и mail-preview.html")
    args = parser.parse_args(argv)
    try:
        issue, page_html, letter = build(json.loads(args.issue.read_text(encoding="utf-8")))
        page_html = brand(page_html, issue["url"])
    except (IssueError, OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "page.html").write_text(page_html, encoding="utf-8")
    (args.out / "mail.json").write_text(json.dumps(letter, ensure_ascii=False, indent=1), encoding="utf-8")
    (args.out / "mail-preview.html").write_text(letter["html"], encoding="utf-8")
    print(json.dumps({"period": issue["slug"], "url": issue["url"], "subject": issue["subject"],
                      "files": ["page.html", "mail.json", "mail-preview.html"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
