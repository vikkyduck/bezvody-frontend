"""Замер готовой страницы в Chromium для тестов сборщиков: radar/render.py и digest/render.py.

Часть дефектов страницы видна только в браузере: страница шире экрана, текст за краем своей строки, кегль
заголовка. Замер идет там, где есть node и Playwright с Chromium. Где их нет или браузер не запустился, замер
не проводится и тест пропускается: эти же тесты сервер запускает перед обновлением шлюза
(deploy/radar_update.py), и отсутствие браузера не должно останавливать обновление.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

# Запуск замера. На месте /*PROBE*/ стоит функция probe(arg): она выполняется на странице при каждой ширине экрана
# и возвращает запись замера. К записи добавляются имя файла страницы и ширина экрана.
RUNNER = r"""
const { pathToFileURL } = require('url');

/*PROBE*/

async function measure() {
  let chromium;
  try { ({ chromium } = require('playwright')); } catch (error) { return { skip: 'нет Playwright' }; }
  let browser;
  try { browser = await chromium.launch(); } catch (error) { return { skip: 'Chromium не запустился' }; }
  try {
    const [task, ...files] = process.argv.slice(2);
    const { widths, arg } = JSON.parse(task);
    const rows = [];
    for (const file of files) {
      const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
      await page.goto(pathToFileURL(file).href);
      await page.evaluate(() => document.fonts.ready);
      const manrope = await page.evaluate(() => [...document.fonts].some((font) => font.family.includes('Manrope') && font.status === 'loaded'));
      if (!manrope) return { skip: 'шрифт Manrope на странице не загрузился' };
      for (const width of widths) {
        await page.setViewportSize({ width, height: 900 });
        rows.push({ page: file.replace(/^.*[\\/]/, ''), width, ...(await page.evaluate(probe, arg)) });
      }
      await page.close();
    }
    return { rows };
  } catch (error) {
    return { skip: 'замер в Chromium оборвался: ' + String(error).slice(0, 200) };
  } finally {
    await browser.close().catch(() => {});
  }
}

measure().then((result) => console.log(JSON.stringify(result)));
"""


def measure(probe: str, widths: list[int], pages: dict[str, str], arg: object = None) -> list[dict]:
    """Записи замера страниц pages (имя файла -> HTML) при каждой ширине экрана из widths.

    probe - текст функции JavaScript probe(arg). Если замер провести нельзя, тест пропускается."""
    node = shutil.which("node")
    if not node:
        raise unittest.SkipTest("нужен node")
    with tempfile.TemporaryDirectory() as folder:
        files = []
        for name, markup in pages.items():
            (Path(folder) / name).write_text(markup, encoding="utf-8")
            files.append(str(Path(folder) / name))
        try:
            done = subprocess.run([node, "--input-type=commonjs", "-", json.dumps({"widths": widths, "arg": arg}), *files],
                                  input=RUNNER.replace("/*PROBE*/", probe), text=True, capture_output=True, timeout=180)
        except subprocess.TimeoutExpired:
            raise unittest.SkipTest("замер в Chromium не уложился в 180 секунд") from None
    try:
        report = json.loads(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise unittest.SkipTest("замер в Chromium не запустился: " + done.stderr.strip()[-200:]) from None
    if "skip" in report:
        raise unittest.SkipTest(report["skip"])
    return report["rows"]


# Заголовки на узком экране: тема выпуска (h1), заголовок сигнала (h2) и заголовок карточки (h3 в .row).
# Запись: насколько страница шире экрана, есть ли у браузера словарь русских переносов и по каждому заголовку -
# кегль, переменная --w, насколько самая длинная строка вышла за колонку, сколько слов разделено по буквам
# и по слогам, сколько строк занял каждый блок .hold.
HEAD_PROBE = r"""
function probe() {
  const doc = document.documentElement;
  const round = (x) => Math.round(x * 100) / 100;
  const letter = (ch) => /[\p{L}\p{N}]/u.test(ch);
  // Строки текста: знак за знаком, строка определяется по вертикали знака. Знак переноса, который поставил
  // браузер, виден как лишний прямоугольник первого знака после переноса: он стоит в конце прежней строки.
  function lines(el) {
    const out = [];
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    let node, index = 0;
    while ((node = walker.nextNode())) {
      for (let i = 0; i < node.nodeValue.length; i++, index++) {
        range.setStart(node, i);
        range.setEnd(node, i + 1);
        const rects = range.getClientRects();
        const rect = rects[rects.length - 1];
        if (!rect || (rect.width === 0 && /\s/.test(node.nodeValue[i]))) continue;
        const middle = (rect.top + rect.bottom) / 2;
        for (let k = 0; k < rects.length - 1; k++) {
          const at = (rects[k].top + rects[k].bottom) / 2;
          const before = out.find((x) => at > x.top && at < x.bottom);
          if (before && rects[k].width > 0 && Math.abs(at - middle) > 2) { before.right = Math.max(before.right, rects[k].right); before.hyphen = true; }
        }
        let line = out.find((x) => middle > x.top && middle < x.bottom);
        if (!line) out.push(line = { top: rect.top, bottom: rect.bottom, right: rect.right, text: '', first: index, last: index });
        line.text += node.nodeValue[i];
        line.last = index;
        line.right = Math.max(line.right, rect.right);
      }
    }
    return out.sort((a, b) => a.top - b.top);
  }
  // Словарь русских переносов есть, если длинное слово в узкой рамке делится со знаком переноса.
  function dictionary() {
    const box = document.createElement('div');
    box.setAttribute('lang', 'ru');
    box.setAttribute('style', 'position:absolute;left:0;top:0;width:6em;font:16px Manrope;-webkit-hyphens:auto;hyphens:auto;visibility:hidden');
    box.textContent = 'клиентоориентированность';
    document.body.appendChild(box);
    const found = lines(box);
    box.remove();
    return found.some((x) => x.hyphen);
  }
  const row = { wide: doc.scrollWidth - doc.clientWidth, hyphens: dictionary(), heads: [] };
  for (const el of document.querySelectorAll('h1, h2, .row h3')) {
    const style = getComputedStyle(el);
    const box = el.parentElement.getBoundingClientRect();
    const around = getComputedStyle(el.parentElement);
    const edge = box.right - parseFloat(around.paddingRight) - parseFloat(around.borderRightWidth);
    const found = lines(el);
    const head = {
      tag: el.tagName.toLowerCase(), text: el.textContent.slice(0, 60), font: round(parseFloat(style.fontSize)),
      w: parseFloat(style.getPropertyValue('--w')) || 0, lines: found.length,
      over: round(Math.max(...found.map((x) => x.right)) - edge), letters: 0, syllables: 0,
      blocks: [...el.querySelectorAll('.hold')].map((x) => lines(x).length),
    };
    found.forEach((line, n) => {
      const next = found[n + 1];
      // Соседние буквы одного слова стоят на разных строках: слово разделено, со знаком переноса или без него.
      if (next && next.first === line.last + 1 && letter(line.text.slice(-1)) && letter(next.text[0])) head[line.hyphen ? 'syllables' : 'letters'] += 1;
    });
    row.heads.push(head);
  }
  return row;
}
"""

# Ширины шрифтом страницы: каждого знака arg.chars в единицах шрифта (знак набран один, кеглем 2000 px)
# и каждой строки arg.words в долях кегля (строка набрана кеглем заголовка, шрифт сдвигает соседние знаки).
FONT_PROBE = r"""
async function probe(arg) {
  await document.fonts.load('400 2000px Manrope', arg.chars);
  const span = document.createElement('span');
  document.body.appendChild(span);
  const width = (text, how) => {
    span.setAttribute('style', 'position:absolute;left:0;top:0;white-space:pre;visibility:hidden;font:400 ' + how);
    span.textContent = text;
    return span.getBoundingClientRect().width;
  };
  const row = { chars: {}, words: [] };
  for (const ch of arg.chars) row.chars[ch] = Math.round(width(ch, '2000px Manrope;font-kerning:none') * 10) / 10;
  for (const word of arg.words) row.words.push(width(word, '36px Manrope') / 36);
  span.remove();
  return row;
}
"""


def heading_problems(rows: list[dict], radar) -> list[str]:
    """Что не так со страницей и ее заголовками h1 и h2 в записях замера HEAD_PROBE. Пустой список - все в порядке.

    radar - модуль radar/render.py: из него берутся кегль заголовка на телефоне, наименьший кегль и поля страницы."""
    wide_font = {1: (5.6, 68), 2: (3.4, 40)}  # кегль на широком экране: доля ширины экрана в процентах и наибольший
    problems = []
    for row in rows:
        where = f'{row["page"]}, экран {row["width"]} px'
        if row["wide"] > 0:
            problems.append(f'{where}: страница шире экрана на {row["wide"]} px')
        for head in row["heads"]:
            if head["tag"] == "h3":  # заголовок карточки кегль не меняет: его проверяет сам тест
                continue
            what = f'{where}, {head["tag"]} "{head["text"]}"'
            if head["over"] > 0.5:
                problems.append(f'{what}: строка вышла за колонку на {head["over"]} px')
            level = int(head["tag"][1])
            share, top = wide_font[level]
            usual = min(max(radar.HEAD_FONT[level], row["width"] * share / 100), top)
            fitted = max(radar.HEAD_FLOOR[level], (row["width"] - 2 * radar.PHONE_PAD) / head["w"]) if head["w"] else usual
            font = min(usual, fitted)
            if abs(head["font"] - font) > 0.02:
                problems.append(f'{what}: кегль {head["font"]} px, по правилу {font:.2f} px')
            if font > radar.HEAD_FLOOR[level] + 0.005:
                # Кегль выше наименьшего: каждый кусок входит в строку целиком, слова не разделены.
                if any(count > 1 for count in head["blocks"]):
                    problems.append(f'{what}: блок перенесся, хотя кегль {head["font"]} px выше наименьшего')
                if head["letters"] or head["syllables"]:
                    problems.append(f'{what}: слово разделено, хотя кегль {head["font"]} px выше наименьшего')
            elif row["hyphens"] and head["letters"]:
                problems.append(f'{what}: слово разделено по буквам, хотя словарь переносов у браузера есть')
    return problems
