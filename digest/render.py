#!/usr/bin/env python3
"""Страница и письмо выпуска рассылки "ЖЖ ИИ" из JSON выпуска.

    python3 -I digest/render.py issue.json --out digest/issues/7

Пишет в папку три файла: page.html - страница выпуска для https://nowater.tech/digest/7,
mail.json - письмо подписчикам для шлюза (deploy/digest_gateway.py), mail-preview.html - то же письмо
для просмотра в браузере. Формат выпуска - digest/example-issue.json, порядок работы - digest/README.md.

Выпуск построен по пирамиде Минто. Письмо - короткий отчет: суть, карта выпуска, главная возможность
с цифрой и запросом для пробы, остальные возможности по одной фразе, акции со сроком. Оно берет из
каждого поля первый абзац без ссылок на источники и своих слов в текст выпуска не добавляет. Страница
несет выпуск целиком: шаги, запросы, ограничения, короткие строки и источники.

Типограф, правила текста, цвета и детали верстки письма общие с AI-радаром: они берутся из
radar/render.py, чтобы утвержденное оформление не расходилось между двумя рассылками.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def _radar():
    spec = importlib.util.spec_from_file_location("radar_render_for_digest", ROOT / "radar" / "render.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


R = _radar()
H, IssueError = R.H, R.IssueError

# До 01.01.2027 рассылка называлась "Дайджест ИИ" и выходила раз в неделю. Разделы выпуска ниже остались
# от дайджеста новостей: под дневник "ЖЖ ИИ" формат выпуска еще не переделан, см. digest/README.md.
NAME = "ЖЖ ИИ"
# Выпуск выходит раз в месяц, 28-го числа: период - с 28-го числа прошлого месяца по 27-е число этого.
MAX_PERIOD_DAYS = 31
BASE_URL = "https://nowater.tech/digest/"
SUBSCRIBE_URL = "https://nowater.tech/digest"
UNSUBSCRIBE_URL = "https://nowater.tech/digest/otpiska"
MSK = dt.timezone(dt.timedelta(hours=3))
NO_RUSSIAN = "За период новых возможностей у российских сервисов мы не нашли"
# Подписи разделов - те же, что в выпуске PDF.
L = {
    "summary": "Суть", "main": "Главная возможность", "what": "Что изменилось", "steps": "Как попробовать",
    "prompt": "Запрос для пробы", "figure": "Цифра выпуска", "where": "Где работает", "active": "Действует сейчас",
    "russian": "Российские сервисы", "brief": "Коротко", "developers": "Для партнеров и программистов", "sources": "Источники",
    "card_where": "Где", "card_how": "Как попробовать", "card_prompt": "Запрос", "card_limit": "Ограничение",
}
# Пределы шире редакционных из инструкции выпуска: сборщик останавливает то, что ломает верстку, а не лишнее слово.
MAX_SUBJECT_WORDS, MAX_SUMMARY, MAX_CARDS, MAX_BRIEF, MAX_STEPS, MAX_CAPTION = 12, 220, 6, 8, 5, 80


# ---------- проверка ----------

def check(issue: Any) -> dict[str, Any]:
    """Проверяет выпуск и приводит его к виду, с которым работают страница и письмо."""
    if not isinstance(issue, dict):
        raise IssueError("выпуск должен быть объектом JSON, как в digest/example-issue.json")
    problems: list[str] = []

    def text(value: Any, where: str, *, required: bool = True, heading: bool = False) -> str:
        out = R._text(value, where, problems, required=required, heading=heading)
        if "](http://" in out:
            problems.append(f"{where}: ссылка должна начинаться с https://")
        return out

    def texts(value: Any, where: str, limit: int) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list) or len(value) > limit:
            problems.append(f"{where}: нужен список до {limit} строк")
            return []
        return [text(item, f"{where}[{i}]") for i, item in enumerate(value, 1)]

    def linked(value: str, where: str) -> str:
        if value and not R.LINK.search(value):
            problems.append(f"{where}: нет ссылки на первоисточник в виде [название, дата](https://адрес)")
        return value

    def card(raw: Any, where: str, *, main: bool) -> dict[str, Any]:
        if not isinstance(raw, dict):
            problems.append(f"{where}: нужен объект")
            raw = {}
        out: dict[str, Any] = {
            "service": text(raw.get("service"), f"{where}.service", heading=True),
            "plan": text(raw.get("plan"), f"{where}.plan", required=False, heading=True),
            "date": R._date(raw.get("date"), f"{where}.date", problems),
            "short": text(raw.get("short"), f"{where}.short", heading=True),
            "title": text(raw.get("title"), f"{where}.title", heading=True),
            "what": linked(text(raw.get("what"), f"{where}.what"), f"{where}.what"),
            "where": text(raw.get("where"), f"{where}.where"),
            "prompt": text(raw.get("prompt"), f"{where}.prompt", required=main),
        }
        if main:
            out["source_kind"] = text(raw.get("source_kind"), f"{where}.source_kind", required=False, heading=True)
            out["steps"] = texts(raw.get("steps"), f"{where}.steps", MAX_STEPS)
            if not out["steps"]:
                problems.append(f"{where}.steps: нужен хотя бы один шаг")
            figure = raw.get("figure")
            out["figure"] = None
            if figure is not None:
                if not isinstance(figure, dict):
                    problems.append(f"{where}.figure: нужен объект с value, caption и note или null")
                    figure = {}
                out["figure"] = {"value": text(figure.get("value"), f"{where}.figure.value", heading=True),
                                 "caption": text(figure.get("caption"), f"{where}.figure.caption", heading=True),
                                 "note": text(figure.get("note"), f"{where}.figure.note", required=False)}
                if len(out["figure"]["caption"]) > MAX_CAPTION:
                    problems.append(f"{where}.figure.caption: подпись длиннее {MAX_CAPTION} знаков")
        else:
            out["how"] = text(raw.get("how"), f"{where}.how", required=False)
            out["limit"] = text(raw.get("limit"), f"{where}.limit", required=False)
        return out

    def cards(value: Any, where: str) -> list[dict[str, Any]]:
        if value is None:
            return []
        if not isinstance(value, list) or len(value) > MAX_CARDS:
            problems.append(f"{where}: нужен список до {MAX_CARDS} карточек")
            return []
        return [card(item, f"{where}[{i}]", main=False) for i, item in enumerate(value, 1)]

    number = issue.get("number")
    if not isinstance(number, int) or isinstance(number, bool) or not 1 <= number <= 9999:
        problems.append("number: номер выпуска - целое число от 1 до 9999")
        number = 0
    period = issue.get("period") if isinstance(issue.get("period"), dict) else {}
    start, end = R._date(period.get("from"), "period.from", problems), R._date(period.get("to"), "period.to", problems)
    if start and end and not dt.timedelta(0) <= end - start <= dt.timedelta(days=MAX_PERIOD_DAYS):
        problems.append(f"period: конец периода раньше начала или период длиннее {MAX_PERIOD_DAYS} дня")

    # Письмо уходит на следующий день после конца периода в 12:00 по Москве, если выпуск не назвал другое время.
    send_at = issue.get("send_at")
    if send_at is None and end:
        send_at = dt.datetime.combine(end + dt.timedelta(days=1), dt.time(12, 0), MSK).isoformat()
    try:
        moment = dt.datetime.fromisoformat(str(send_at))
        if moment.tzinfo is None or (end and moment.astimezone(MSK).date() <= end):
            raise ValueError
    except ValueError:
        problems.append("send_at: время отправки нужно в виде 2027-01-09T12:00:00+03:00, позже конца периода")

    subject = text(issue.get("subject"), "subject", heading=True)
    if len(subject.split()) > MAX_SUBJECT_WORDS:
        problems.append(f"subject: тема длиннее {MAX_SUBJECT_WORDS} слов")
    summary = text(issue.get("summary"), "summary", heading=True)
    if len(summary) > MAX_SUMMARY or "\n" in summary:
        problems.append(f"summary: суть - одна фраза до {MAX_SUMMARY} знаков")

    active = []
    for i, raw in enumerate(issue.get("active") or [], 1):
        raw = raw if isinstance(raw, dict) else {}
        active.append({"service": text(raw.get("service"), f"active[{i}].service", heading=True),
                       "until": R._date(raw.get("until"), f"active[{i}].until", problems),
                       "text": linked(text(raw.get("text"), f"active[{i}].text"), f"active[{i}].text")})

    sources = []
    for i, raw in enumerate(issue.get("sources") or [], 1):
        raw = raw if isinstance(raw, dict) else {}
        url = str(raw.get("url", ""))
        if not re.fullmatch(r"https://[^\s<>\"']+", url):
            problems.append(f"sources[{i}].url: нужна ссылка, которая начинается с https://")
        sources.append({"title": text(raw.get("title"), f"sources[{i}].title", heading=True), "url": url,
                        "date": R._date(raw.get("date"), f"sources[{i}].date", problems)})
    if not sources:
        problems.append("sources: нужен хотя бы один источник")

    out = {
        "number": number, "start": start, "end": end, "send_at": str(send_at), "subject": subject, "summary": summary,
        "main": card(issue.get("main"), "main", main=True), "cards": cards(issue.get("cards"), "cards"),
        "russian": cards(issue.get("russian"), "russian"), "active": active,
        "brief": [linked(line, f"brief[{i}]") for i, line in enumerate(texts(issue.get("brief"), "brief", MAX_BRIEF), 1)],
        "developers": [linked(line, f"developers[{i}]") for i, line in enumerate(texts(issue.get("developers"), "developers", MAX_BRIEF), 1)],
        "sources": sources, "url": f"{BASE_URL}{number}",
    }
    if len(out["cards"]) + len(out["russian"]) > MAX_CARDS:
        problems.append(f"cards и russian: вместе не больше {MAX_CARDS} карточек")
    if problems:
        raise IssueError("Выпуск не собран:\n- " + "\n- ".join(problems))
    out["period_text"] = f"{R._short_period(start, end)} {end.year}"
    out["edition"] = f"Выпуск {number}"
    return out


def _day(day: dt.date) -> str:
    return day.strftime("%d.%m.%Y")


def _numbered(issue: dict[str, Any]) -> list[tuple[int, dict[str, Any], str]]:
    """Карточки после главной: номер, карточка, раздел. Номера сквозные, российские продолжают общий счет."""
    rest = [(c, "cards") for c in issue["cards"]] + [(c, "russian") for c in issue["russian"]]
    return [(n, c, part) for n, (c, part) in enumerate(rest, 2)]


def _reading(markup: str) -> str:
    words = len(re.findall(r"[^\W\d_]{2,}", html.unescape(re.sub(r"<[^>]+>", " ", markup))))
    minutes = max(1, round(words / R.READING_SPEED))
    return f"{minutes} {R._count(minutes, 'минута', 'минуты', 'минут')} чтения"


# ---------- страница ----------

EXTRA_CSS = (
    ".row .label+h3{margin-top:8px}.row dl{grid-template-columns:150px 1fr}.steps li{margin-top:10px}"
    ".note{font-size:15px;line-height:22px}footer a{color:#E4A9CE}"
    "@media (max-width:639px){.row dl{grid-template-columns:1fr}}"
)


def page(issue: dict[str, Any]) -> str:
    fonts = "".join(re.findall(r"@font-face\{[^}]*\}", R.FONTS_FROM.read_text(encoding="utf-8")))
    if not fonts:
        raise IssueError(f"в {R.FONTS_FROM.name} не нашлись шрифты Manrope для страницы")
    m, rest, period = issue["main"], _numbered(issue), issue["period_text"]

    def label(text: str, tag: str = "p") -> str:
        return f'<{tag} class="label">{H(text)}</{tag}>'

    def tag(*parts: str) -> str:
        return f'<span class="tag">{H(" · ".join(p for p in parts if p))}</span>'

    def quoted(prompt: str) -> str:
        return f'"{prompt}"'

    def row(n: int, c: dict[str, Any]) -> str:
        pairs = [("card_where", c["where"]), ("card_how", c["how"]), ("card_prompt", quoted(c["prompt"]) if c["prompt"] else ""), ("card_limit", c["limit"])]
        facts = "".join(f"<dt>{H(L[key])}</dt><dd>{R._rich(value)}</dd>" for key, value in pairs if value)
        return (f'<article class="row" id="card-{n}">{label(" · ".join((f"{n:02d}", c["service"], _day(c["date"]))))}'
                f'<h3>{R._typo(c["title"], dash=R.TEXT_DASH_LIMIT)}</h3>{R._p(c["what"])}<dl>{facts}</dl></article>')

    def lines(items: list[str]) -> str:
        return "<ul>" + "".join(f"<li>{R._rich(item)}</li>" for item in items) + "</ul>"

    intro = (f'<section class="intro">{label(issue["edition"] + " · " + period)}'
             f'<h1>{R._typo(issue["subject"], dash=R.H1_DASH_LIMIT)}</h1>{label(L["summary"])}'
             f'<p class="essence">{R._typo(issue["summary"], tail=True)}</p></section>')
    tiles = (f'<a class="tile tile-hero" href="#main"><span class="tags">{tag(m["service"], m["plan"], _day(m["date"]))}</span>'
             f'<span class="t">{R._typo(m["short"], dash=0)}</span><span class="n">{H(L["main"])}</span></a>')
    tiles += "".join(f'<a class="tile" href="#card-{n}"><span class="tags">{tag(c["service"], c["plan"])}</span>'
                     f'<span class="t">{R._typo(c["short"], dash=0)}</span><span class="n">{n:02d}</span></a>' for n, c, _ in rest)
    bento = f'<nav class="bento" aria-label="Карта выпуска">{tiles}</nav>'

    f = m["figure"]
    figure = (f'<div class="figure">{label(L["figure"])}<p class="value">{R.DIGIT_GROUPS.sub(R.NBSP, H(f["value"]))}</p>'
              f'<p class="caption">{R._typo(f["caption"])}</p>{R._p(f["note"]) if f["note"] else ""}</div>') if f else ""
    parts = [("main", "01", m["short"],
              f'{label("01 · " + L["main"])}<p class="tags">{tag(m["service"], _day(m["date"]), m["source_kind"])}</p>'
              f'<h2>{R._typo(m["title"], dash=R.TEXT_DASH_LIMIT)}</h2>{label(L["what"], "h3")}'
              + "".join(("<p class=\"thesis\">" if i == 0 else "<p>") + R._rich(part) + "</p>" for i, part in enumerate(R._lines(m["what"])))
              + f'{label(L["steps"], "h3")}<ol class="steps">' + "".join(f"<li>{R._rich(step)}</li>" for step in m["steps"]) + "</ol>"
              + f'<div class="panel ask">{label(L["prompt"])}{R._p(quoted(m["prompt"]))}</div>{figure}'
              + f'<div class="panel">{label(L["where"])}{R._p(m["where"])}</div>')]
    cards = [(n, c) for n, c, part in rest if part == "cards"]
    russian = [(n, c) for n, c, part in rest if part == "russian"]
    if cards:
        parts.append(("more", f"{cards[0][0]:02d}", f"Еще за {period}", label(f"Еще за {period}") + "".join(row(n, c) for n, c in cards)))
    if issue["active"]:
        items = "".join(f'<li><strong>{H(a["service"])} до {H(R._human_date(a["until"], year=a["until"].year != issue["end"].year))}.</strong> {R._rich(a["text"])}</li>'
                        for a in issue["active"])
        parts.append(("active", "", L["active"], label(L["active"]) + f"<ul>{items}</ul>"))
    parts.append(("russian", f"{russian[0][0]:02d}" if russian else "", L["russian"],
                  label(L["russian"]) + ("".join(row(n, c) for n, c in russian) if russian else f"<p>{R._typo(NO_RUSSIAN)}</p>")))
    if issue["brief"]:
        parts.append(("brief", "", L["brief"], label(L["brief"]) + lines(issue["brief"])))
    if issue["developers"]:
        parts.append(("developers", "", L["developers"], label(L["developers"]) + lines(issue["developers"])))
    sources = "".join(f'<li><a href="{H(s["url"], quote=True)}" target="_blank" rel="noopener noreferrer">{H(s["title"])}, {_day(s["date"])}</a></li>'
                      for s in issue["sources"])
    parts.append(("sources", "", L["sources"], label(L["sources"]) + f'<ol class="src">{sources}</ol>'))

    read = "".join(f'<section class="part" id="{anchor}">{body}</section>' for anchor, _, _, body in parts)
    nav = ('<nav class="toc" aria-label="Содержание">' + label("Содержание") + "<ol>"
           + "".join(f'<li><a href="#{anchor}"><span class="k">{n}</span><span>{R._typo(text)}</span></a></li>' for anchor, n, text, _ in parts)
           + "</ol></nav>")
    meta = " ".join(f"<span>{H(x)}</span>" for x in (NAME, issue["edition"], period, _reading(intro + read)))
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{H(f"{NAME}. {issue['edition']} | {period}")}</title><meta name="description" content="{H(issue['summary'], quote=True)}"><meta name="robots" content="noindex, nofollow">
<style>{fonts}{R.CSS}{EXTRA_CSS}</style></head><body>
<div class="progress" aria-hidden="true"></div>
<header class="top"><div class="top-in"><a class="brand" href="#top">NOWATER.TECH</a> <span class="meta">{meta}</span></div></header>
<main class="wrap" id="top">
{intro}
{bento}
<div class="layout">{nav}<article class="read">{read}</article></div>
<footer><p><strong>{R.SIGNATURE}</strong></p><p>NOWATER.TECH</p><p>{H(issue['edition'])} за {H(period)}. Собран автоматически, источники указаны в конце</p>
<p class="note"><a href="{SUBSCRIBE_URL}">Подписка на {NAME}</a></p><button id="print">Печать / PDF</button></footer></main>
<script>document.querySelector('#print').addEventListener('click',()=>window.print())</script></body></html>
"""


# ---------- письмо ----------
# Оформление письма утверждено для AI-радара 24.11.2026 и здесь то же: три цвета текста без серого, пять
# размеров шрифта, подпись блока на своей строке, без двоеточий после подписей, без кавычек вокруг запроса,
# без точки у сути и заголовков, верстка на таблицах. Ссылок в письме две: кнопка на страницу выпуска
# и отписка. Ссылку отписки шлюз заменяет личной для каждого подписчика.

FOOT_WHY = "Вы получили это письмо, потому что подписались на ЖЖ ИИ на сайте nowater.tech"
FOOT_LINK = "Отписаться от рассылки"
BUTTON = "Весь выпуск на сайте"


def _letter(issue: dict[str, Any]) -> dict[str, Any]:
    """Содержание письма: какие слова выпуска в него идут. Верстка и текстовая версия берут их отсюда."""
    m, f = issue["main"], issue["main"]["figure"]
    return {
        "essence": issue["summary"],
        "map": [(1, m["short"])] + [(n, c["short"]) for n, c, _ in _numbered(issue)],
        "main": {"title": m["title"], "what": R._essence(m["what"]), "where": R._essence(m["where"]), "prompt": m["prompt"]},
        "figure": {"value": f["value"], "caption": f["caption"], "note": R._essence(f["note"]) if f["note"] else ""} if f else None,
        "cards": [{"n": n, "title": c["title"], "what": R._essence(c["what"]), "where": R._essence(c["where"])} for n, c, _ in _numbered(issue)],
        "active": [{"head": f'{a["service"]} до {R._human_date(a["until"], year=a["until"].year != issue["end"].year)}', "text": R._essence(a["text"])}
                   for a in issue["active"]],
    }


def mail(issue: dict[str, Any]) -> dict[str, Any]:
    url, c = issue["url"], _letter(issue)
    m, cards = c["main"], c["cards"]
    period = R._short_period(issue["start"], issue["end"])
    more = f"Еще {len(cards)} {R._count(len(cards), 'возможность', 'возможности', 'возможностей')}"
    font, label, body, zone, typo, display = R._font, R._label, R._body, R._zone, R._typo, R._display
    INK, ACCENT, BG, PANEL, TABLE = R.INK, R.ACCENT, R.BG, R.PANEL, R.TABLE

    def reading(minutes: int) -> str:
        return f"{minutes} {R._count(minutes, 'минута чтения', 'минуты чтения', 'минут чтения')}"

    def head(minutes: int) -> str:
        facts = [issue["edition"], period, reading(minutes)]
        cells = (f'<td align="left" valign="top" style="white-space:nowrap;{font(13, 18)}">{H(facts[0]).replace(" ", R.NBSP)}</td>'
                 f'<td width="100%" align="center" valign="top" style="padding:0 8px;{font(13, 18)}">{typo(facts[1], dash=0)}</td>'
                 f'<td align="right" valign="top" style="white-space:nowrap;{font(13, 18)}">{H(facts[2]).replace(" ", R.NBSP)}</td>')
        return zone(
            f'<table {TABLE}><tr><td style="{font(13, 18, 700, INK, "letter-spacing:0.02em;")}">NOWATER.TECH</td>'
            f'<td align="right" style="{font(13, 18)}">{typo(NAME)}</td></tr></table>'
            f'<table {TABLE} style="margin-top:8px;"><tr>{cells}</tr></table>', top=24)

    essence = zone(label(L["summary"])
                   + f'<p style="margin:8px 0 0 0;{font(26, 33, 700, INK, "letter-spacing:-0.01em;")}">{R._soft(display(c["essence"]), tail=True)}</p>', top=48)

    def tile(n: int, short: str, span: str) -> str:
        return (f'<td {span} bgcolor="{PANEL}" valign="top" style="background-color:{PANEL};border-top:2px solid {ACCENT};padding:16px 16px 18px 16px;">'
                f'<p style="margin:0;{font(13, 18, 700, ACCENT)}">{n:02d}</p>'
                f'<p style="margin:6px 0 0 0;{font(17, 22, 700)}">{typo(short, dash=0)}</p></td>')

    rows = []
    for i in range(0, len(c["map"]), 2):
        pair = c["map"][i:i + 2]
        rows.append("<tr>" + ("".join(tile(n, short, 'width="50%"') for n, short in pair) if len(pair) == 2 else tile(*pair[0], 'colspan="2"')) + "</tr>")
    between = '<tr><td colspan="2" height="8" style="height:8px;font-size:0;line-height:0;">&nbsp;</td></tr>'
    card_map = zone(f'<table {TABLE}>{between.join(rows)}</table>', top=32)

    figure = ""
    if c["figure"]:
        f = c["figure"]
        figure = (f'<table {TABLE} style="margin-top:32px;"><tr><td bgcolor="{ACCENT}" style="background-color:{ACCENT};padding:22px 20px 24px 20px;">'
                  + label(L["figure"], color=BG)
                  + f'<p style="margin:8px 0 0 0;{font(36, 40, 700, BG, "letter-spacing:-0.02em;")}">{R.DIGIT_GROUPS.sub(R.NBSP, H(f["value"]))}</p>'
                  + f'<p style="margin:8px 0 0 0;{font(17, 24, 700, BG)}">{typo(display(f["caption"]))}</p>'
                  + (f'<p style="margin:8px 0 0 0;{font(17, 25, 400, BG)}">{typo(display(f["note"]), tail=True)}</p>' if f["note"] else "")
                  + "</td></tr></table>")
    main = zone(
        f'<p style="margin:0;{font(13, 18, 700, ACCENT)}">01</p>'
        f'<h1 style="margin:8px 0 0 0;{font(26, 32, 700, INK, "letter-spacing:-0.01em;")}">{typo(display(m["title"]), tail=True)}</h1>'
        + body(m["what"]) + label(L["where"], top=24) + body(m["where"], top=8)
        + figure + R._ask(L["prompt"], m["prompt"], top=8 if figure else 24, size=20, line=28), top=56)

    def row(s: dict[str, Any]) -> str:
        return (f'<p style="margin:{24 if s["n"] == 2 else 48}px 0 0 0;{font(13, 18, 700, ACCENT)}">{s["n"]:02d}</p>'
                f'<h2 style="margin:8px 0 0 0;{font(20, 26, 700)}">{typo(display(s["title"]), tail=True)}</h2>'
                + body(s["what"]) + label(L["card_where"], top=16) + body(s["where"], top=8))

    card_list = zone(label(more) + "".join(row(s) for s in cards), top=56) if cards else ""
    active = zone(label(L["active"]) + "".join(
        f'<p style="margin:{16 if i == 0 else 24}px 0 0 0;{font(17, 24, 700)}">{typo(a["head"])}</p>' + body(a["text"], top=6)
        for i, a in enumerate(c["active"])), top=56) if c["active"] else ""

    button = zone(
        f'<table {TABLE}><tr><td align="center" bgcolor="{ACCENT}" style="background-color:{ACCENT};mso-padding-alt:19px 20px;">'
        f'<a href="{url}" target="_blank" style="display:block;padding:19px 20px;{font(17, 22, 700, BG)}text-decoration:none;mso-padding-alt:0;">'
        f"{BUTTON} &rarr;</a></td></tr></table>", top=56)
    sign = zone(f'<p style="margin:0;{font(13, 18, 700)}">{R.SIGNATURE}</p><p style="margin:2px 0 0 0;{font(13, 18)}">NOWATER.TECH</p>', top=40)
    foot = zone(f'<p style="margin:0;{font(13, 20)}">{typo(FOOT_WHY)}</p>'
                f'<p style="margin:8px 0 0 0;{font(13, 20)}"><a href="{UNSUBSCRIBE_URL}" target="_blank" style="{font(13, 20, 700, ACCENT)}text-decoration:underline;">'
                f"{H(FOOT_LINK)}</a></p>", top=32, bottom=48)

    rest = essence + card_map + main + card_list + active + button + sign + foot
    shown = html.unescape(re.sub(r"<[^>]+>", " ", head(1) + rest))
    minutes = max(1, round(len(re.findall(r"[^\W\d_]{2,}", shown)) / R.READING_SPEED))
    hidden = (f'<div style="display:none;max-height:0;max-width:0;overflow:hidden;opacity:0;font-size:1px;line-height:1px;color:{BG};mso-hide:all;" '
              f'aria-hidden="true">{H(c["essence"])}</div>')
    subject = f"{NAME}: {issue['subject']}"
    markup = (
        f'<!doctype html><html lang="ru" dir="ltr" xmlns:o="urn:schemas-microsoft-com:office:office"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="dark">'
        f'<meta name="supported-color-schemes" content="dark"><title>{H(subject)}</title>'
        f'<!--[if mso]><xml><o:OfficeDocumentSettings><o:AllowPNG/><o:PixelsPerInch>96</o:PixelsPerInch></o:OfficeDocumentSettings></xml><![endif]-->'
        f'<style>body{{margin:0;padding:0;background-color:{BG};}}h1,h2,p{{mso-line-height-rule:exactly;}}</style></head>'
        f'<body style="margin:0;padding:0;background-color:{BG};"><div lang="ru" dir="ltr" style="margin:0;padding:0;background-color:{BG};">{hidden}'
        f'<!--[if mso]><table role="presentation" border="0" cellpadding="0" cellspacing="0" align="center" width="{R.MAIL_WIDTH}"><tr><td><![endif]-->'
        f'<div style="max-width:{R.MAIL_WIDTH}px;margin:0 auto;background-color:{BG};">'
        + head(minutes) + rest
        + "</div><!--[if mso]></td></tr></table><![endif]--></div></body></html>")

    text = [" / ".join(("NOWATER.TECH", NAME, issue["edition"], period, reading(minutes))), "", L["summary"], display(c["essence"]), ""]
    text += [f"{n:02d} {short}" for n, short in c["map"]] + [""]
    text += [f"01 {display(m['title'])}", m["what"], "", L["where"], m["where"]]
    if c["figure"]:
        f = c["figure"]
        text += ["", L["figure"], f["value"], display(f["caption"])] + ([display(f["note"])] if f["note"] else [])
    text += ["", L["prompt"], display(m["prompt"])]
    if cards:
        text += ["", more]
        for s in cards:
            text += ["", f"{s['n']:02d} {display(s['title'])}", s["what"], "", L["card_where"], s["where"]]
    if c["active"]:
        text += ["", L["active"]]
        for a in c["active"]:
            text += ["", a["head"], a["text"]]
    text += ["", BUTTON, url, "", R.SIGNATURE, "NOWATER.TECH", "", FOOT_WHY, FOOT_LINK, UNSUBSCRIBE_URL]
    return {"number": issue["number"], "url": url, "subject": subject, "send_at": issue["send_at"], "html": markup, "text": "\n".join(text) + "\n"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Страница и письмо выпуска ЖЖ ИИ из JSON выпуска")
    parser.add_argument("issue", type=Path, help="файл выпуска в формате digest/example-issue.json")
    parser.add_argument("--out", type=Path, required=True, help="папка для page.html, mail.json и mail-preview.html")
    args = parser.parse_args(argv)
    try:
        issue = check(json.loads(args.issue.read_text(encoding="utf-8")))
        page_html = R.brand(page(issue), issue["url"])
        letter = mail(issue)
    except (IssueError, OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "page.html").write_text(page_html, encoding="utf-8")
    (args.out / "mail.json").write_text(json.dumps(letter, ensure_ascii=False, indent=1), encoding="utf-8")
    (args.out / "mail-preview.html").write_text(letter["html"], encoding="utf-8")
    print(json.dumps({"number": issue["number"], "url": issue["url"], "subject": letter["subject"], "send_at": letter["send_at"],
                      "files": ["page.html", "mail.json", "mail-preview.html"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
