// Подписка на "Дайджест ИИ": правила (src/lib/digest.ts) и запись на диск (src/lib/server-digest-store.ts).
//   node --import ./tests/ts-resolve.mjs --test tests/digest.test.ts
import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import {
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  readdirSync,
  statSync,
  utimesSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import {
  JOURNAL_DAYS,
  LETTERS_PER_DAY,
  MAX_LETTERS,
  PENDING_DAYS,
  REQUESTS_PER_HOUR,
  addressHint,
  baseOf,
  cleanEmail,
  confirm,
  emptyStore,
  joinStore,
  looksLikeKey,
  moscowDay,
  rows,
  subscribe,
  tidy,
  unsubscribe,
  waitingOf,
  type Store,
} from "../src/lib/digest";
import * as site from "../src/lib/server-digest-store";

const NOON = Date.parse("2027-01-09T12:00:00+03:00");
const HOUR = 3600 * 1000;
const KEY = "dAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA";
const OTHER = "dBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB";

/** Своя папка на каждый тест: список, очередь писем и копии. */
function folder(): string {
  const dir = mkdtempSync(join(tmpdir(), "digest-"));
  process.env["BV_DIGEST_DIR"] = dir;
  delete process.env["NODE_ENV"];
  return dir;
}

/** База рассылки: ее читает шлюз, в ней только подтвержденные адреса. */
const stored = (dir: string): Store =>
  JSON.parse(readFileSync(join(dir, "subscribers.json"), "utf8")) as Store;
/** Заявки, которые ждут подтверждения: свой файл, в базу они не входят. */
const asked = (dir: string): Store =>
  JSON.parse(readFileSync(join(dir, "pending.json"), "utf8")) as Store;
/** Личный ключ адреса: он стоит в ссылках из писем. */
const keyOf = (dir: string, email: string): string =>
  [
    ...(existsSync(join(dir, "subscribers.json")) ? stored(dir).items : []),
    ...(existsSync(join(dir, "pending.json")) ? asked(dir).items : []),
  ].find((item) => item.email === email)!.key;
const queued = (dir: string): { to: string; key: string }[] =>
  readdirSync(join(dir, "outbox"))
    .filter((name) => name.endsWith(".json"))
    .sort()
    .map((name) => JSON.parse(readFileSync(join(dir, "outbox", name), "utf8")));

let visitor = 0;
/** Новый адрес сети на каждую заявку: ограничение частоты проверяет отдельный тест. */
const ip = () => `203.0.113.${++visitor}`;

/** Адреса, которые сайт и шлюз принимают, и адреса, которые оба отклоняют. */
const GOOD_ADDRESSES = [
  "reader@example.com",
  "o.k+tag_1%x-y@sub.example-domain.com",
  "user@xn--80akhbyknj4f.xn--p1ai",
  "a@b.ru",
  `${"a".repeat(64)}@example.com`,
];
const BAD_ADDRESSES = [
  "",
  "reader",
  "reader@example",
  "a b@example.com",
  "<x>@example.com",
  "a@b@c.ru",
  `${"a".repeat(250)}@example.com`,
  // Буквы не на латинице: почта шлюза такой адрес не отправляет.
  "вася@example.com",
  "ivan@пример.com",
  "ivan@пример.рф",
  // Точка в начале, в конце и две подряд, дефис на краю метки домена, цифра в зоне.
  ".a@example.com",
  "a.@example.com",
  "a..b@example.com",
  "a@-bad.com",
  "a@bad-.com",
  "a@example.c0m",
  "a'b@example.com",
  `${"a".repeat(65)}@example.com`,
];

test("address and key are checked before anything is stored", () => {
  assert.equal(cleanEmail("  Reader@Example.COM "), "reader@example.com");
  for (const good of GOOD_ADDRESSES) assert.equal(cleanEmail(good), good, good);
  for (const bad of BAD_ADDRESSES) assert.equal(cleanEmail(bad), null, bad);
  // Подсказка называет причину, если в адресе есть буквы не на латинице.
  assert.match(addressHint("вася@example.com"), /на латинице/);
  assert.equal(addressHint("reader@example"), "Проверьте, пожалуйста, адрес почты");
  assert.ok(looksLikeKey(KEY));
  for (const bad of ["", "short", `${KEY}?`, 12345, undefined]) assert.ok(!looksLikeKey(bad));
});

test("address is cleaned the same way the gateway checks it", (t) => {
  // Тот же список проверяет шлюз: адрес, который принял сайт, шлюз не отбросит, и наоборот.
  const samples = [...GOOD_ADDRESSES, ...BAD_ADDRESSES];
  const ascii = JSON.stringify(samples).replace(
    /[\u0080-\uffff]/g,
    (char) => `\\u${char.charCodeAt(0).toString(16).padStart(4, "0")}`,
  );
  const code = [
    "import importlib.util, json, sys",
    "spec = importlib.util.spec_from_file_location('gateway', 'deploy/digest_gateway.py')",
    "gateway = importlib.util.module_from_spec(spec); sys.modules['gateway'] = gateway; spec.loader.exec_module(gateway)",
    "print(json.dumps([gateway.address_ok(address) for address in json.loads(sys.argv[1])]))",
  ].join("\n");
  let answer: string;
  try {
    answer = execFileSync("python3", ["-I", "-c", code, ascii], { encoding: "utf8" });
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return t.skip("нет python3");
    throw error;
  }
  assert.deepEqual(
    JSON.parse(answer),
    samples.map((address) => cleanEmail(address) !== null),
  );
});

test("one confirmation letter a day and three at most for one address", () => {
  let step = subscribe(emptyStore(), "reader@example.com", "203.0.113.1", NOON, KEY);
  assert.equal(step.result, "queued");
  assert.deepEqual(step.letter, { to: "reader@example.com", key: KEY });
  assert.equal(step.store.items[0]!.status, "pending");
  assert.deepEqual(step.store.items[0]!.consent, {
    at: new Date(NOON).toISOString(),
    ip: "203.0.113.1",
    version: "2026-12-31",
  });

  // Через час письмо не повторяется, через сутки уходит с тем же ключом.
  assert.equal(
    subscribe(step.store, "reader@example.com", "", NOON + HOUR, OTHER).result,
    "waiting",
  );
  step = subscribe(step.store, "reader@example.com", "", NOON + 25 * HOUR, OTHER);
  assert.deepEqual([step.result, step.letter?.key], ["queued", KEY]);
  step = subscribe(step.store, "reader@example.com", "", NOON + 50 * HOUR, OTHER);
  assert.equal(step.store.items[0]!.letters.length, MAX_LETTERS);
  assert.equal(
    subscribe(step.store, "reader@example.com", "", NOON + 75 * HOUR, OTHER).result,
    "waiting",
  );

  const done = confirm(step.store, KEY, NOON + 76 * HOUR);
  assert.ok(done.ok);
  assert.equal(
    subscribe(done.store, "reader@example.com", "", NOON + 200 * HOUR, OTHER).result,
    "known",
  );
});

test("daily limit of confirmation letters is shared and starts again next Moscow day", () => {
  let store = emptyStore();
  for (let i = 0; i < LETTERS_PER_DAY; i++)
    store = subscribe(
      store,
      `reader${i}@example.com`,
      "",
      NOON,
      `d${String(i).padStart(32, "0")}`,
    ).store;
  const late = subscribe(store, "late@example.com", "", NOON + HOUR, KEY);
  assert.deepEqual(
    [late.result, late.letter, late.store.items.length],
    ["full", null, LETTERS_PER_DAY],
  );
  // В такой день ответ один и для нового адреса, и для того, что уже в списке.
  assert.equal(subscribe(store, "reader0@example.com", "", NOON + HOUR, KEY).result, "full");
  // 23:59 по Москве - те же сутки, 00:01 - новые.
  assert.equal(moscowDay(Date.parse("2027-01-09T23:59:00+03:00")), "2027-01-09");
  assert.equal(
    subscribe(store, "late@example.com", "", Date.parse("2027-01-10T00:01:00+03:00"), KEY).result,
    "queued",
  );
});

test("unconfirmed address is removed after seven days, confirmed one stays", () => {
  let store = subscribe(emptyStore(), "pending@example.com", "", NOON, KEY).store;
  store = subscribe(store, "reader@example.com", "", NOON, OTHER).store;
  store = confirm(store, OTHER, NOON + HOUR).store;
  assert.equal(tidy(store, NOON + 6 * 24 * HOUR).items.length, 2);
  const later = tidy(store, NOON + 7 * 24 * HOUR + 1);
  assert.deepEqual(
    later.items.map((item) => item.email),
    ["reader@example.com"],
  );
  // Ссылка из письма после этого срока не действует.
  assert.equal(confirm(store, KEY, NOON + 8 * 24 * HOUR).ok, false);
});

test("confirmation is repeatable, unsubscribe deletes the record", () => {
  const store = subscribe(emptyStore(), "reader@example.com", "", NOON, KEY).store;
  assert.equal(confirm(store, OTHER, NOON).ok, false);
  const first = confirm(store, KEY, NOON + HOUR);
  const second = confirm(first.store, KEY, NOON + 2 * HOUR);
  assert.ok(first.ok && second.ok);
  assert.equal(second.store.items[0]!.confirmedAt, new Date(NOON + HOUR).toISOString());
  // Администратор не видит ни ключа, ни адреса сети.
  assert.deepEqual(Object.keys(rows(second.store)[0]!).sort(), [
    "confirmedAt",
    "createdAt",
    "email",
    "status",
  ]);
  assert.equal(unsubscribe(second.store, { key: OTHER }).removed, false);
  assert.equal(unsubscribe(second.store, { key: KEY }).store.items.length, 0);
  assert.equal(unsubscribe(second.store, { email: "reader@example.com" }).store.items.length, 0);
});

test("form request queues one letter and the address stays out of the base until confirmed", async () => {
  const dir = folder();
  assert.deepEqual(
    await site.subscribeRequest(
      { email: " Reader@Example.com", consent: true, trap: "" },
      ip(),
      NOON,
    ),
    { ok: true },
  );
  // Заявка лежит в своем файле. Базы рассылки еще нет: в нее попадают только подтвержденные адреса.
  const [item] = asked(dir).items;
  assert.equal(item!.email, "reader@example.com");
  assert.equal(item!.status, "pending");
  assert.ok(looksLikeKey(item!.key));
  assert.deepEqual(queued(dir), [{ to: "reader@example.com", key: item!.key }]);
  assert.ok(!existsSync(join(dir, "subscribers.json")));
  // Заявки читает только сайт: шлюзу и посторонним файл закрыт.
  assert.equal(statSync(join(dir, "pending.json")).mode & 0o077, 0);

  // Повторная заявка и заявка на подписанный адрес отвечают так же и писем не добавляют.
  assert.deepEqual(
    await site.subscribeRequest({ email: "reader@example.com", consent: true }, ip(), NOON + HOUR),
    { ok: true },
  );
  assert.deepEqual(await site.confirmRequest(item!.key, NOON + 2 * HOUR), { ok: true });
  assert.deepEqual(
    await site.subscribeRequest(
      { email: "reader@example.com", consent: true },
      ip(),
      NOON + 30 * HOUR,
    ),
    { ok: true },
  );
  assert.equal(queued(dir).length, 1);
  // После подтверждения адрес переходит в базу и уходит из заявок.
  assert.deepEqual(
    stored(dir).items.map((one) => [one.email, one.status]),
    [["reader@example.com", "confirmed"]],
  );
  assert.deepEqual(asked(dir).items, []);
  // База закрыта для посторонних: читать ее может только владелец и группа шлюза.
  assert.equal(statSync(join(dir, "subscribers.json")).mode & 0o007, 0);
});

test("no consent, bad address and robots leave no trace", async () => {
  const dir = folder();
  const noConsent = await site.subscribeRequest(
    { email: "reader@example.com", consent: false },
    ip(),
    NOON,
  );
  const typo = await site.subscribeRequest({ email: "reader@example", consent: true }, ip(), NOON);
  const cyrillic = await site.subscribeRequest(
    { email: "вася@example.com", consent: true },
    ip(),
    NOON,
  );
  assert.ok(!noConsent.ok && /согласие/.test(noConsent.error));
  assert.ok(!typo.ok && /адрес почты/.test(typo.error));
  assert.ok(!cyrillic.ok && /на латинице/.test(cyrillic.error));
  // Робот заполнил скрытое поле: ему отвечают как всем, адрес не записывается.
  assert.deepEqual(
    await site.subscribeRequest({ email: "bot@example.com", consent: true, trap: "x" }, ip(), NOON),
    { ok: true },
  );
  assert.ok(!existsSync(join(dir, "subscribers.json")));
  assert.ok(!existsSync(join(dir, "pending.json")));
  assert.deepEqual(existsSync(join(dir, "outbox")) ? queued(dir) : [], []);
});

test("one network address gets five requests an hour", async () => {
  folder();
  const from = ip();
  for (let i = 0; i < REQUESTS_PER_HOUR; i++)
    assert.deepEqual(
      await site.subscribeRequest({ email: `r${i}@example.com`, consent: true }, from, NOON),
      { ok: true },
    );
  const sixth = await site.subscribeRequest(
    { email: "r6@example.com", consent: true },
    from,
    NOON + 1000,
  );
  assert.ok(!sixth.ok && /через час/.test(sixth.error));
  assert.deepEqual(
    await site.subscribeRequest({ email: "r6@example.com", consent: true }, from, NOON + HOUR + 1),
    { ok: true },
  );
});

test("unsubscribe by link, by one click from the mail program and by address", async () => {
  const dir = folder();
  for (const email of ["a@example.com", "b@example.com", "c@example.com", "d@example.com"])
    await site.subscribeRequest({ email, consent: true }, ip(), NOON);
  // Трое подтвердили подписку, четвертый остался заявкой.
  for (const email of ["a@example.com", "b@example.com", "c@example.com"])
    assert.deepEqual(await site.confirmRequest(keyOf(dir, email), NOON + HOUR), { ok: true });
  assert.equal(stored(dir).items.length, 3);
  const later = NOON + 2 * HOUR;

  assert.deepEqual(await site.unsubscribeByKey(keyOf(dir, "a@example.com"), later), { ok: true });
  assert.deepEqual(await site.unsubscribeByKey(KEY, later), { ok: true }); // чужой ключ: тот же ответ, список цел
  assert.equal((await site.unsubscribeByKey("?", later)).ok, false);
  assert.equal(stored(dir).items.length, 2);

  const post = (k: string) =>
    site.oneClick(
      new Request(`https://nowater.tech/digest/otpiska?k=${k}`, {
        method: "POST",
        body: "List-Unsubscribe=One-Click",
      }),
    );
  assert.equal((await post(keyOf(dir, "b@example.com"))).status, 200);
  assert.equal((await post("bad")).status, 400);

  // Ссылка отписки стоит и в письме подтверждения: по ней заявка удаляется, не дожидаясь срока.
  assert.deepEqual(await site.unsubscribeByKey(keyOf(dir, "d@example.com"), later), { ok: true });
  assert.deepEqual(asked(dir).items, []);

  // По адресу ответ один, был он в списке или нет.
  assert.deepEqual(await site.unsubscribeByEmail("C@example.com", ip(), later), { ok: true });
  assert.deepEqual(await site.unsubscribeByEmail("nobody@example.com", ip(), later), { ok: true });
  assert.deepEqual(stored(dir).items, []);
});

test("administrator sees the list and removes an address", async () => {
  const dir = folder();
  await site.subscribeRequest({ email: "a@example.com", consent: true }, ip(), NOON);
  await site.subscribeRequest({ email: "b@example.com", consent: true }, ip(), NOON);
  await site.confirmRequest(keyOf(dir, "a@example.com"), NOON + HOUR);
  const before = await site.list(NOON + HOUR);
  // Подписчик и заявка видны отдельно по статусу. Добавить адрес в базу администратор не может.
  assert.deepEqual(
    [before.ok, before.open, before.rows.map((row) => [row.email, row.status]).sort()],
    [
      true,
      true,
      [
        ["a@example.com", "confirmed"],
        ["b@example.com", "pending"],
      ],
    ],
  );
  assert.deepEqual(
    Object.keys(site)
      .filter((name) => /add|insert|import/i.test(name))
      .sort(),
    [],
  );
  assert.deepEqual(await site.remove("A@example.com", NOON + HOUR), { ok: true });
  assert.deepEqual(await site.remove("b@example.com", NOON + HOUR), { ok: true });
  assert.deepEqual((await site.list(NOON + HOUR)).rows, []);
});

test("broken list is never overwritten", async () => {
  const dir = folder();
  mkdirSync(join(dir, "outbox"));
  writeFileSync(join(dir, "subscribers.json"), "{не json");
  const answer = await site.subscribeRequest(
    { email: "reader@example.com", consent: true },
    ip(),
    NOON,
  );
  assert.ok(!answer.ok && /еще раз/.test(answer.error));
  assert.equal(readFileSync(join(dir, "subscribers.json"), "utf8"), "{не json");
  assert.deepEqual(queued(dir), []);
  assert.equal((await site.list(NOON)).ok, false);

  // То же с файлом заявок: поверх испорченного файла сайт не пишет.
  const other = folder();
  mkdirSync(join(other, "outbox"));
  writeFileSync(join(other, "pending.json"), '{"items":"не список"}');
  const again = await site.subscribeRequest(
    { email: "reader@example.com", consent: true },
    ip(),
    NOON,
  );
  assert.ok(!again.ok && /еще раз/.test(again.error));
  assert.equal(readFileSync(join(other, "pending.json"), "utf8"), '{"items":"не список"}');
  assert.ok(!existsSync(join(other, "subscribers.json")));
  assert.deepEqual(queued(other), []);
});

test("on the server the form stays closed until setup creates the folder", async () => {
  const dir = join(folder(), "missing");
  process.env["BV_DIGEST_DIR"] = dir;
  process.env["NODE_ENV"] = "production";
  try {
    const answer = await site.subscribeRequest(
      { email: "reader@example.com", consent: true },
      ip(),
      NOON,
    );
    assert.ok(!answer.ok && /пока не открыта/.test(answer.error));
    assert.ok(!existsSync(dir));
    assert.deepEqual(await site.list(NOON), { ok: true, open: false, rows: [] });
  } finally {
    delete process.env["NODE_ENV"];
  }
});

test("the base keeps one copy a day and requests never get into a copy", async () => {
  const dir = folder();
  const joined = async (email: string, at: number) => {
    await site.subscribeRequest({ email, consent: true }, ip(), at);
    await site.confirmRequest(keyOf(dir, email), at + 1000);
  };
  await joined("a@example.com", NOON);
  // Заявка базу не трогает: копии от нее не появляется.
  await site.subscribeRequest({ email: "waiting@example.com", consent: true }, ip(), NOON + HOUR);
  assert.deepEqual(readdirSync(join(dir, "backup")), []);
  await joined("b@example.com", NOON + 24 * HOUR);
  await joined("c@example.com", NOON + 24 * HOUR + 5000);
  assert.deepEqual(readdirSync(join(dir, "backup")), ["subscribers-2027-01-10.json"]);
  const copy = JSON.parse(
    readFileSync(join(dir, "backup", "subscribers-2027-01-10.json"), "utf8"),
  ) as Store;
  assert.deepEqual(
    copy.items.map((item) => item.email),
    ["a@example.com"],
  );
});

test("terms from the policy hold without any visitor", async () => {
  const dir = folder();
  const DAY = 24 * HOUR;
  await site.sweep(NOON); // списка еще нет: уборка ничего не создает
  assert.deepEqual(readdirSync(dir), []);

  await site.subscribeRequest({ email: "pending@example.com", consent: true }, ip(), NOON);
  for (const [email, at] of [
    ["reader@example.com", NOON + DAY],
    ["second@example.com", NOON + 2 * DAY],
  ] as const) {
    await site.subscribeRequest({ email, consent: true }, ip(), at);
    await site.confirmRequest(keyOf(dir, email), at + HOUR);
  }
  // Копия базы появляется перед первой записью дня. В первый день копировать было нечего.
  assert.deepEqual(readdirSync(join(dir, "backup")), ["subscribers-2027-01-11.json"]);

  // Через 7 дней заявка без подтверждения удаляется, база остается.
  await site.sweep(NOON + 6 * DAY);
  assert.deepEqual(
    asked(dir).items.map((item) => item.email),
    ["pending@example.com"],
  );
  await site.sweep(NOON + 7 * DAY + 1000);
  assert.deepEqual(asked(dir).items, []);
  assert.deepEqual(
    stored(dir).items.map((item) => item.email),
    ["reader@example.com", "second@example.com"],
  );
  // Копия живет 14 дней по дате в имени, даже если записей в эти дни не было.
  const copies = () => readdirSync(join(dir, "backup"));
  await site.sweep(Date.parse("2027-01-24T12:00:00+03:00"));
  assert.deepEqual(copies(), ["subscribers-2027-01-11.json"]);
  await site.sweep(Date.parse("2027-01-25T12:00:00+03:00"));
  assert.deepEqual(copies(), []);
  assert.equal(stored(dir).items.length, 2);
});

test("old requests leave the letter queue even when the gateway is stopped", async () => {
  const dir = folder();
  const DAY = 24 * HOUR;
  const box = join(dir, "outbox");
  await site.subscribeRequest({ email: "reader@example.com", consent: true }, ip(), NOON);
  await site.subscribeRequest({ email: "late@example.com", consent: true }, ip(), NOON + 3 * DAY);
  // Обрыв записи оставил временный файл с адресом, а чужой файл к очереди не относится.
  writeFileSync(join(box, `${NOON}-broken.tmp`), "{}");
  writeFileSync(join(box, "note.txt"), "");
  assert.equal(readdirSync(box).length, 4);

  // Шлюз очередь не разбирал. Через 7 дней заявку удаляет сайт: столько же живет неподтвержденный адрес.
  await site.sweep(NOON + 7 * DAY - 1000);
  assert.equal(readdirSync(box).length, 4);
  await site.sweep(NOON + 7 * DAY + 1000);
  assert.deepEqual(
    queued(dir).map((letter) => letter.to),
    ["late@example.com"],
  );
  assert.deepEqual(
    readdirSync(box).filter((name) => !name.endsWith(".json")),
    ["note.txt"],
  );
  await site.sweep(NOON + 10 * DAY + 1000);
  assert.deepEqual(readdirSync(box), ["note.txt"]);
});

test("address stored under another rule can still be removed", async () => {
  const dir = folder();
  // Запись появилась при другом правиле проверки: сейчас форма такой адрес не примет.
  const record = (email: string, key: string) => ({
    email,
    status: "confirmed",
    key,
    createdAt: new Date(NOON).toISOString(),
    confirmedAt: new Date(NOON).toISOString(),
    consent: { at: new Date(NOON).toISOString(), ip: "203.0.113.1", version: "2026-12-31" },
    letters: [],
  });
  const items = [record("вася@example.com", KEY), record("a..b@example.com", OTHER)];
  writeFileSync(join(dir, "subscribers.json"), JSON.stringify({ version: 1, items }));
  assert.equal(cleanEmail("вася@example.com"), null);
  assert.deepEqual(await site.unsubscribeByEmail(" Вася@Example.com ", ip(), NOON), { ok: true });
  assert.deepEqual(
    stored(dir).items.map((item) => item.email),
    ["a..b@example.com"],
  );
  assert.deepEqual(await site.remove("a..b@example.com", NOON), { ok: true });
  assert.deepEqual(stored(dir).items, []);
  // Строка без знака @ - не адрес: ответ с подсказкой, список не читается.
  for (const bad of ["", "example.com", "a b@example.com", `${"a".repeat(250)}@example.com`]) {
    assert.equal((await site.unsubscribeByEmail(bad, ip(), NOON)).ok, false, bad);
    assert.equal((await site.remove(bad, NOON)).ok, false, bad);
  }
});

test("a broken write leaves no copy of the list behind", async () => {
  const dir = folder();
  await site.subscribeRequest({ email: "reader@example.com", consent: true }, ip(), NOON);
  // Обрыв записи оставил временную копию списка с адресами. Вторая копия свежая: запись еще идет.
  const stray = join(dir, "subscribers.json.0000.tmp");
  const other = join(dir, "pending.json.2222.tmp");
  const fresh = join(dir, "subscribers.json.1111.tmp");
  writeFileSync(stray, '{"items":[{"email":"gone@example.com"}]}');
  writeFileSync(other, '{"items":[{"email":"asked@example.com"}]}');
  writeFileSync(fresh, "{}");
  utimesSync(stray, new Date(NOON), new Date(NOON));
  utimesSync(other, new Date(NOON), new Date(NOON));
  utimesSync(fresh, new Date(NOON + HOUR), new Date(NOON + HOUR));
  await site.sweep(NOON + HOUR + 60 * 1000);
  assert.ok(!existsSync(stray));
  assert.ok(!existsSync(other));
  assert.ok(existsSync(fresh));
  assert.equal((await site.list(NOON + HOUR)).rows.length, 1);
  await site.sweep(NOON + 3 * HOUR);
  assert.ok(!existsSync(fresh));
});

test("the mail gateway reads the list the site writes", async (t) => {
  const dir = folder();
  for (const email of ["first@example.com", "second@example.com", "pending@example.com"])
    await site.subscribeRequest({ email, consent: true }, ip(), NOON);
  const key = (email: string) => keyOf(dir, email);
  await site.confirmRequest(key("second@example.com"), NOON + 2 * HOUR);
  await site.confirmRequest(key("first@example.com"), NOON + HOUR);
  // Заявки в файле, который читает шлюз, нет совсем.
  assert.ok(!readFileSync(join(dir, "subscribers.json"), "utf8").includes("pending@example.com"));

  const code = [
    "import importlib.util, json, sys",
    "from pathlib import Path",
    "spec = importlib.util.spec_from_file_location('gateway', 'deploy/digest_gateway.py')",
    "gateway = importlib.util.module_from_spec(spec); sys.modules['gateway'] = gateway; spec.loader.exec_module(gateway)",
    "print(json.dumps(gateway.subscribers(gateway.Paths(site=Path(sys.argv[1])))))",
  ].join("\n");
  let answer: string;
  try {
    answer = execFileSync("python3", ["-I", "-c", code, dir], { encoding: "utf8" });
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return t.skip("нет python3");
    throw error;
  }
  // Только подтвержденные, первым идет тот, кто подтвердил раньше.
  assert.deepEqual(JSON.parse(answer), [
    ["first@example.com", key("first@example.com")],
    ["second@example.com", key("second@example.com")],
  ]);
});

test("an old mixed list is split: requests leave the base, the day count stays", async () => {
  const dir = folder();
  const at = new Date(NOON).toISOString();
  const record = (email: string, key: string, status: "pending" | "confirmed") => ({
    email,
    status,
    key,
    createdAt: at,
    ...(status === "confirmed" ? { confirmedAt: at } : {}),
    consent: { at, ip: "203.0.113.1", version: "2026-12-31" },
    letters: status === "confirmed" ? [] : [at],
  });
  // Так список выглядел до 01.01.2027: подписчик, заявка и суточный счет писем в одном файле.
  mkdirSync(join(dir, "outbox"));
  writeFileSync(
    join(dir, "subscribers.json"),
    JSON.stringify({
      version: 1,
      items: [
        record("reader@example.com", KEY, "confirmed"),
        record("waiting@example.com", OTHER, "pending"),
      ],
      day: { date: "2027-01-09", letters: 7 },
    }),
  );
  // Первое же обращение к списку делит файл. Администратор видит обоих, каждого со своим статусом.
  assert.deepEqual(
    (await site.list(NOON + HOUR)).rows.map((row) => [row.email, row.status]).sort(),
    [
      ["reader@example.com", "confirmed"],
      ["waiting@example.com", "pending"],
    ],
  );
  assert.deepEqual(Object.keys(stored(dir)).sort(), ["items", "version"]);
  assert.deepEqual(
    stored(dir).items.map((item) => item.email),
    ["reader@example.com"],
  );
  assert.deepEqual(
    asked(dir).items.map((item) => [item.email, item.key]),
    [["waiting@example.com", OTHER]],
  );
  assert.deepEqual(asked(dir).day, { date: "2027-01-09", letters: 7 });
  // Ссылка из письма, которое ушло до деления, подтверждает адрес как раньше.
  assert.deepEqual(await site.confirmRequest(OTHER, NOON + 2 * HOUR), { ok: true });
  assert.deepEqual(
    stored(dir).items.map((item) => [item.email, item.status]),
    [
      ["reader@example.com", "confirmed"],
      ["waiting@example.com", "confirmed"],
    ],
  );
  assert.deepEqual(asked(dir).items, []);
});

test("an address gets into the base only through its own confirmation", async () => {
  const dir = folder();
  await site.subscribeRequest({ email: "reader@example.com", consent: true }, ip(), NOON);
  // Запись в файле заявок исправили руками: статус "подтвержден". Подписчиком адрес от этого не становится.
  const forged = asked(dir);
  forged.items[0]!.status = "confirmed";
  writeFileSync(join(dir, "pending.json"), JSON.stringify(forged));
  await site.subscribeRequest({ email: "other@example.com", consent: true }, ip(), NOON + HOUR);
  assert.ok(!existsSync(join(dir, "subscribers.json")));
  assert.deepEqual(
    (await site.list(NOON + HOUR)).rows.map((row) => row.status),
    ["pending", "pending"],
  );
  assert.deepEqual(
    asked(dir).items.map((item) => item.status),
    ["pending", "pending"],
  );

  // Запись оборвалась между двумя файлами: адрес уже в базе и еще в заявках. Верна база, дубля нет.
  const before = readFileSync(join(dir, "pending.json"), "utf8");
  assert.deepEqual(await site.confirmRequest(keyOf(dir, "reader@example.com"), NOON + 2 * HOUR), {
    ok: true,
  });
  writeFileSync(join(dir, "pending.json"), before);
  assert.deepEqual(
    (await site.list(NOON + 3 * HOUR)).rows
      .filter((row) => row.email === "reader@example.com")
      .map((row) => row.status),
    ["confirmed"],
  );
  await site.subscribeRequest({ email: "third@example.com", consent: true }, ip(), NOON + 3 * HOUR);
  assert.deepEqual(
    asked(dir)
      .items.map((item) => item.email)
      .sort(),
    ["other@example.com", "third@example.com"],
  );
  assert.deepEqual(
    stored(dir).items.map((item) => item.email),
    ["reader@example.com"],
  );

  // Правило в одной строке: в базу идут только подтвержденные, остальное - заявки.
  const mixed = joinStore(stored(dir).items, asked(dir).items);
  assert.ok(baseOf(mixed).every((item) => item.status === "confirmed" && item.confirmedAt));
  assert.ok(waitingOf(mixed).every((item) => item.status === "pending" && !item.confirmedAt));
});

test("site and gateway agree on limits and terms", () => {
  const gateway = readFileSync("deploy/digest_gateway.py", "utf8");
  const value = (name: string) => Number(new RegExp(`^${name} = (\\d+)`, "m").exec(gateway)?.[1]);
  // Сайт ставит в очередь не больше писем подтверждения, чем шлюз отправит за сутки.
  assert.equal(value("CONFIRM_PER_DAY"), LETTERS_PER_DAY);
  // Политика называет срок журнала отправки: он задан в шлюзе.
  assert.equal(value("LOG_DAYS"), JOURNAL_DAYS);
  // Письмо подтверждения называет срок ссылки словами.
  assert.ok(gateway.includes(`Ссылка действует ${PENDING_DAYS} дней`));
  assert.ok(readFileSync("src/routes/digest.soglasie.tsx", "utf8").includes("{JOURNAL_DAYS} дней"));
});

test("site texts follow the text rules", () => {
  const files = [
    "src/lib/digest.ts",
    "src/lib/server-digest.ts",
    "src/lib/server-digest-store.ts",
    "src/components/DigestFrame.tsx",
    "src/components/DigestSubscribers.tsx",
    ...readdirSync("src/routes")
      .filter((name) => name.startsWith("digest."))
      .map((name) => `src/routes/${name}`),
  ];
  assert.equal(files.length, 9);
  for (const file of files) {
    const text = readFileSync(file, "utf8");
    for (const [pattern, why] of [
      [/[ёЁ]/, "буква е с двумя точками"],
      [/[—–]/, "длинное или среднее тире"],
      [/[«»„“”]/, "кавычки не прямые"],
      [/помога|помощ|способств/i, "слова помогает, способствует и однокоренные"],
    ] as const)
      assert.ok(!pattern.test(text), `${file}: ${why}`);
  }
});
