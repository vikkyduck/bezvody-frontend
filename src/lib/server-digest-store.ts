/**
 * Список подписчиков "ЖЖ ИИ" на диске. Только сервер: модуль подключается
 * динамически изнутри серверных функций, иначе node:fs поедет в браузерный бандл.
 *
 * Список лежит не в BV_DATA_DIR и не в PostgreSQL, а в своей папке: его читает
 * шлюз рассылки (пользователь radar), которому остальные данные платформы закрыты.
 * Папку на сервере создает deploy/setup-digest.sh с нужными правами. Письма сайт
 * не отправляет и пароля почты не знает: он кладет в очередь outbox адрес и ключ,
 * а письмо подтверждения и приветственное письмо с постоянным текстом отправляет шлюз.
 *
 * Файлов два. subscribers.json - база рассылки: в ней только адреса, которые человек сам
 * подтвердил по ссылке из письма (решение Виктории от 01.01.2027). Ее читает шлюз.
 * pending.json - заявки, которые ждут подтверждения, и суточный счет писем со ссылкой.
 * Шлюзу этот файл закрыт, копий у него нет, заявка живет в нем не дольше PENDING_DAYS дней.
 */
import {
  BACKUP_DAYS,
  NEED_DATA_CONSENT,
  NEED_MAIL_CONSENT,
  PENDING_DAYS,
  REQUESTS_PER_HOUR,
  addressHint,
  baseOf,
  cleanEmail,
  confirm,
  joinStore,
  looksLikeKey,
  moscowDay,
  ownerOf,
  rows,
  subscribe,
  tidy,
  unsubscribe,
  waitingOf,
  type Store,
  type SubscriberRow,
} from "./digest";

const production = () => process.env["NODE_ENV"] === "production";
const dir = () =>
  process.env["BV_DIGEST_DIR"]?.trim() ||
  (production() ? "/var/lib/nowater-digest/site" : ".data/digest");
const baseFile = () => `${dir()}/subscribers.json`;
const waitingFile = () => `${dir()}/pending.json`;

/** Подписка не настроена: на сервере нет папки, которую создает deploy/setup-digest.sh. */
export class DigestClosed extends Error {}

/**
 * На сервере папку не создаем: без прав, которые ставит установка, шлюз не
 * прочитает список, и письма подтверждения не уйдут. Лучше честно закрыть форму.
 */
async function ready(): Promise<void> {
  const { mkdir, stat } = await import("node:fs/promises");
  if (!production()) {
    await mkdir(`${dir()}/outbox`, { recursive: true });
    return;
  }
  try {
    if ((await stat(`${dir()}/outbox`)).isDirectory()) return;
  } catch {
    /* папки нет */
  }
  throw new DigestClosed("digest directory is not set up");
}

/** Список в памяти и текст обоих файлов, каким он был при чтении: по нему видно, какой файл изменился. */
type Loaded = { store: Store; base: string | null; waiting: string | null };

const baseText = (store: Store): string =>
  JSON.stringify({ version: 1, items: baseOf(store) }, null, 1);
const waitingText = (store: Store): string =>
  JSON.stringify({ version: 1, items: waitingOf(store), day: store.day }, null, 1);

async function textOf(file: string): Promise<string | null> {
  const { readFile } = await import("node:fs/promises");
  try {
    return await readFile(file, "utf8");
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return null;
    throw error;
  }
}

function parsed(text: string | null, name: string): Partial<Store> {
  if (text === null) return {};
  const raw = JSON.parse(text) as Partial<Store>;
  if (!Array.isArray(raw.items)) throw new Error(`${name}: items is not a list`);
  return raw;
}

/**
 * Нет файла - эта часть списка пуста. Файл есть, но не читается - это сбой, а не пустой
 * список: записать поверх него нового подписчика значило бы стереть остальных.
 *
 * До 01.01.2027 заявки лежали в одном файле с подписчиками. Такой файл делится при первом
 * же чтении: сначала заявки переходят в свой файл, потом уходят из базы. Обрыв между двумя
 * записями ничего не теряет: адрес остается в обоих файлах, и деление повторяется.
 * Копией за этот день становится прежний файл без заявок: заявка живет 7 дней, копия - 14.
 */
async function read(now: number): Promise<Loaded> {
  const base = await textOf(baseFile());
  const waiting = await textOf(waitingFile());
  const old = parsed(base, "subscribers.json");
  const asked = parsed(waiting, "pending.json");
  const store = joinStore(old.items ?? [], asked.items ?? [], asked.day ?? old.day);
  const mixed =
    old.day !== undefined || (old.items ?? []).some((item) => item.status !== "confirmed");
  if (!mixed) return { store, base, waiting };
  await put(waitingFile(), waitingText(store), 0o600);
  const confirmed = (old.items ?? []).filter((item) => item.status === "confirmed");
  await putBase(store, now, JSON.stringify({ version: 1, items: confirmed }, null, 1));
  return { store, base: baseText(store), waiting: waitingText(store) };
}

/**
 * Копии списка старше BACKUP_DAYS дней удаляются. Счет идет по дате в имени, а не по
 * числу файлов: записи бывают не каждый день, а срок хранения копий назван в политике.
 */
async function dropOldBackups(now: number): Promise<void> {
  const { readdir, unlink } = await import("node:fs/promises");
  const backups = `${dir()}/backup`;
  const edge = moscowDay(now - BACKUP_DAYS * 24 * 3600 * 1000);
  for (const name of await readdir(backups).catch(() => [] as string[])) {
    const day = /^subscribers-(\d{4}-\d{2}-\d{2})\.json$/.exec(name)?.[1];
    if (day && day <= edge) await unlink(`${backups}/${name}`).catch(() => undefined);
  }
}

/** Через временный файл: шлюз и обрыв записи никогда не увидят половину списка. */
async function put(file: string, text: string, mode: number): Promise<void> {
  const { rename, writeFile } = await import("node:fs/promises");
  const tmp = `${file}.${crypto.randomUUID()}.tmp`;
  await writeFile(tmp, text, { encoding: "utf8", mode });
  await rename(tmp, file);
}

/**
 * before - текст для копии, когда прежний файл нельзя копировать как есть: при делении общего
 * файла в нем лежат и заявки.
 */
async function putBase(store: Store, now: number, before?: string): Promise<void> {
  const { copyFile, mkdir, writeFile } = await import("node:fs/promises");
  // Раз в сутки перед первой записью - копия вчерашней базы. Другой копии у нее нет:
  // deploy/backup.sh архивирует только BV_DATA_DIR. Заявки в копии не попадают.
  const backups = `${dir()}/backup`;
  const copy = `${backups}/subscribers-${moscowDay(now)}.json`;
  try {
    await mkdir(backups, { recursive: true, mode: 0o750 });
    if (before === undefined)
      await copyFile(baseFile(), copy, (await import("node:fs")).constants.COPYFILE_EXCL);
    else await writeFile(copy, before, { encoding: "utf8", mode: 0o640, flag: "wx" });
  } catch {
    /* копия за сегодня уже есть или базы еще нет */
  }
  await dropOldBackups(now);
  await put(baseFile(), baseText(store), 0o640);
}

/**
 * Записывает только ту часть списка, которая изменилась: заявка базу не трогает.
 * Сначала база, потом заявки. При подтверждении адрес сперва появляется в базе и лишь затем
 * уходит из заявок: обрыв между записями оставит его в обоих файлах, и верной считается база.
 * Пустой файл не создается.
 */
async function save(next: Store, before: Loaded, now: number): Promise<void> {
  const base = baseText(next);
  const waiting = waitingText(next);
  if (base !== before.base && !(before.base === null && !baseOf(next).length))
    await putBase(next, now);
  const idle = !waitingOf(next).length && !next.day.letters;
  if (waiting !== before.waiting && !(before.waiting === null && idle))
    await put(waitingFile(), waiting, 0o600);
}

/** Заявки идут по одной: сайт - один процесс, и очереди внутри него достаточно. */
let queue: Promise<unknown> = Promise.resolve();
function locked<T>(work: () => Promise<T>): Promise<T> {
  const next = queue.then(work, work);
  queue = next.catch(() => undefined);
  return next;
}

/**
 * Адрес и ключ для письма из очереди. Файл появляется целиком: шлюз читает только готовые имена.
 * У заявки на письмо подтверждения окончание json, у заявки на приветственное письмо - welcome.
 * Прежний шлюз читает только *.json: приветствие он не примет за заявку и не отправит по нему
 * письмо подтверждения второй раз.
 */
async function enqueue(
  letter: { to: string; key: string },
  now: number,
  kind: "json" | "welcome" = "json",
): Promise<string> {
  const { rename, writeFile } = await import("node:fs/promises");
  const name = `${dir()}/outbox/${now}-${crypto.randomUUID()}`;
  await writeFile(`${name}.tmp`, JSON.stringify(letter), { encoding: "utf8", mode: 0o640 });
  await rename(`${name}.tmp`, `${name}.${kind}`);
  return `${name}.${kind}`;
}

// ── Ограничение частоты ───────────────────────────────────────────────────────
// В памяти процесса: после перезапуска счет начинается заново, этого достаточно.

const hits = new Map<string, number[]>();

function allowed(bucket: string, ip: string, now: number): boolean {
  const key = `${bucket}:${ip || "local"}`;
  const recent = (hits.get(key) ?? []).filter((at) => now - at < 3600 * 1000);
  if (recent.length >= REQUESTS_PER_HOUR) {
    hits.set(key, recent);
    return false;
  }
  recent.push(now);
  hits.set(key, recent);
  if (hits.size > 5000)
    for (const [name, list] of hits)
      if (!list.some((at) => now - at < 3600 * 1000)) hits.delete(name);
  return true;
}

// ── Действия ──────────────────────────────────────────────────────────────────

export type DigestAnswer = { ok: true } | { ok: false; error: string };

const TOO_OFTEN = "С этого адреса сети пришло много запросов. Форма снова откроется через час";
const CLOSED = "Подписка пока не открыта. Загляните, пожалуйста, позже";
const BROKEN = "Не получилось записать адрес. Попробуйте, пожалуйста, еще раз";

function failure(error: unknown): DigestAnswer {
  if (error instanceof DigestClosed) return { ok: false, error: CLOSED };
  console.error(error);
  return { ok: false, error: BROKEN };
}

/**
 * Заявка с формы. Ответ одинаковый для нового, уже подписанного и ожидающего
 * адреса: по форме нельзя узнать, есть ли чужой адрес в списке.
 */
export async function subscribeRequest(
  data: { email?: unknown; consent?: unknown; mailing?: unknown; trap?: unknown },
  ip: string,
  now = Date.now(),
): Promise<DigestAnswer> {
  // Поле-ловушка: человек его не видит, а робот заполняет. Роботу отвечаем как всем.
  if (String(data.trap ?? "").trim()) return { ok: true };
  const email = cleanEmail(data.email);
  if (!email) return { ok: false, error: addressHint(data.email) };
  // Две отметки формы, обе ставит сам человек: без любой из них заявка не записывается.
  if (data.consent !== true) return { ok: false, error: NEED_DATA_CONSENT };
  if (data.mailing !== true) return { ok: false, error: NEED_MAIL_CONSENT };
  if (!allowed("subscribe", ip, now)) return { ok: false, error: TOO_OFTEN };

  try {
    return await locked(async () => {
      await ready();
      const before = await read(now);
      const next = subscribe(before.store, email, ip, now, `d${randomKey()}`);
      if (next.result === "full")
        return {
          ok: false as const,
          error: "Сегодня заявок больше, чем писем подтверждения. Попробуйте, пожалуйста, завтра",
        };
      if (!next.letter) return { ok: true as const };
      // Сначала письмо в очередь, потом запись: адрес без письма остался бы ждать сутки.
      const queued = await enqueue(next.letter, now);
      try {
        await save(next.store, before, now);
      } catch (error) {
        await (await import("node:fs/promises")).unlink(queued).catch(() => undefined);
        throw error;
      }
      return { ok: true as const };
    });
  } catch (error) {
    return failure(error);
  }
}

function randomKey(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(24));
  return Buffer.from(bytes).toString("base64url");
}

/**
 * Подтверждение по ссылке из письма. После первого подтверждения в очередь встает приветственное
 * письмо. Сначала база, потом письмо: шлюз отправляет приветствие только адресу, который уже
 * есть в базе. Если заявка на приветствие не записалась, подписка все равно оформлена.
 */
export async function confirmRequest(key: unknown, now = Date.now()): Promise<DigestAnswer> {
  const stale = "Ссылка уже не действует. Подписку можно оформить заново";
  if (!looksLikeKey(key)) return { ok: false, error: stale };
  try {
    return await locked(async () => {
      await ready();
      const before = await read(now);
      const next = confirm(before.store, key, now);
      if (next.store !== before.store) await save(next.store, before, now);
      if (next.welcome) await enqueue(next.welcome, now, "welcome").catch(console.error);
      return next.ok ? { ok: true as const } : { ok: false as const, error: stale };
    });
  } catch (error) {
    return failure(error);
  }
}

/** Ответ страницы отписки по ссылке: ask - отписывает кнопка, а не сам переход. */
export type OffAnswer = DigestAnswer | { ok: true; ask: true };

/**
 * Отписка самим переходом по ссылке из письма: одно нажатие, как обещано на странице подписки.
 * Так отписывается только подтвержденный адрес. Заявку, которая ждет подтверждения, переход не
 * удаляет: ссылки из письма подтверждения открывают и почтовые роботы, а удаленную заявку
 * человек уже не подтвердит. Для заявки страница оставляет кнопку.
 */
export async function unsubscribeAtOnce(key: unknown, now = Date.now()): Promise<OffAnswer> {
  if (!looksLikeKey(key)) return { ok: false, error: "Ссылка отписки повреждена" };
  try {
    return await locked(async () => {
      await ready();
      const before = await read(now);
      if (ownerOf(before.store, key) === "pending")
        return { ok: true as const, ask: true as const };
      const next = unsubscribe(before.store, { key });
      if (next.removed) await save(next.store, before, now);
      return { ok: true as const };
    });
  } catch (error) {
    return failure(error);
  }
}

/** Отписка кнопкой на странице по личной ссылке из письма. Повторная отписка - тоже успех. */
export async function unsubscribeByKey(key: unknown, now = Date.now()): Promise<DigestAnswer> {
  if (!looksLikeKey(key)) return { ok: false, error: "Ссылка отписки повреждена" };
  try {
    return await locked(async () => {
      await ready();
      const before = await read(now);
      const next = unsubscribe(before.store, { key });
      if (next.removed) await save(next.store, before, now);
      return { ok: true as const };
    });
  } catch (error) {
    return failure(error);
  }
}

/**
 * Адрес, который удаляют из списка. Правило формы к нему не применяется: запись в списке
 * могла появиться при другом правиле, а убрать ее человек и администратор должны всегда.
 */
function addressToRemove(raw: unknown): string | null {
  const value = String(raw ?? "")
    .trim()
    .toLowerCase();
  return value.length <= 254 && /^\S+@\S+$/.test(value) ? value : null;
}

/** Отписка по адресу, без ссылки. Ответ один и тот же, был адрес в списке или нет. */
export async function unsubscribeByEmail(
  raw: unknown,
  ip: string,
  now = Date.now(),
): Promise<DigestAnswer> {
  const email = addressToRemove(raw);
  if (!email) return { ok: false, error: "Проверьте, пожалуйста, адрес почты" };
  if (!allowed("unsubscribe", ip, now)) return { ok: false, error: TOO_OFTEN };
  try {
    return await locked(async () => {
      await ready();
      const before = await read(now);
      const next = unsubscribe(before.store, { email });
      if (next.removed) await save(next.store, before, now);
      return { ok: true as const };
    });
  } catch (error) {
    return failure(error);
  }
}

/**
 * Отписка в одно нажатие из почтовой программы (RFC 8058): она сама шлет POST
 * на ссылку из заголовка List-Unsubscribe. Страницы у такого запроса нет.
 */
export async function oneClick(request: Request): Promise<Response> {
  const plain = (status: number, text: string) =>
    new Response(text, { status, headers: { "content-type": "text/plain; charset=utf-8" } });
  const key = new URL(request.url).searchParams.get("k");
  if (!looksLikeKey(key)) return plain(400, "Ссылка отписки повреждена");
  const answer = await unsubscribeByKey(key);
  return answer.ok ? plain(200, "Вы отписаны от рассылки") : plain(503, answer.error);
}

// ── Сроки хранения ────────────────────────────────────────────────────────────

/**
 * Заявки в очереди писем разбирает и удаляет шлюз: негодные и те, что старше двух суток.
 * Сайт на шлюз не полагается: если тот не работает, файлы с адресами остались бы лежать.
 * Поэтому заявку старше срока неподтвержденного адреса сайт удаляет сам. Время заявки
 * стоит в начале имени файла.
 */
async function dropOldRequests(now: number): Promise<void> {
  const { readdir, unlink } = await import("node:fs/promises");
  const box = `${dir()}/outbox`;
  const edge = now - PENDING_DAYS * 24 * 3600 * 1000;
  for (const name of await readdir(box).catch(() => [] as string[])) {
    const queuedAt = Number(/^(\d+)-.+\.(?:json|welcome|tmp)$/.exec(name)?.[1]);
    if (queuedAt && queuedAt <= edge) await unlink(`${box}/${name}`).catch(() => undefined);
  }
}

/**
 * Обрыв записи списка оставляет его временную копию с адресами. Запись занимает доли
 * секунды, поэтому копия старше часа - остаток сбоя.
 */
async function dropStrayCopies(now: number): Promise<void> {
  const { readdir, stat, unlink } = await import("node:fs/promises");
  for (const name of await readdir(dir()).catch(() => [] as string[])) {
    if (!/^(?:subscribers|pending)\.json\..+\.tmp$/.test(name)) continue;
    const info = await stat(`${dir()}/${name}`).catch(() => null);
    if (info && info.mtimeMs <= now - 3600 * 1000)
      await unlink(`${dir()}/${name}`).catch(() => undefined);
  }
}

/**
 * Уборка по расписанию из src/server.ts. Адрес, который не подтвердили за 7 дней, заявка в
 * очереди писем старше 7 дней и копии базы старше 14 дней удаляются, даже если на форму
 * никто не заходит: сроки названы в политике. Прежний общий файл уборка делит на базу и
 * заявки. Пока списка нет, уборка ничего не создает.
 */
export async function sweep(now = Date.now()): Promise<void> {
  try {
    await locked(async () => {
      await dropOldRequests(now);
      await dropStrayCopies(now);
      const before = await read(now);
      if (before.base === null && before.waiting === null) return;
      await save(tidy(before.store, now), before, now);
      await dropOldBackups(now);
    });
  } catch (error) {
    console.error(error);
  }
}

// ── Администратор ─────────────────────────────────────────────────────────────

export type DigestList = { ok: boolean; open: boolean; rows: SubscriberRow[] };

export async function list(now = Date.now()): Promise<DigestList> {
  try {
    await ready();
    const { store } = await locked(() => read(now));
    return { ok: true, open: true, rows: rows(tidy(store, now)) };
  } catch (error) {
    if (error instanceof DigestClosed) return { ok: true, open: false, rows: [] };
    console.error(error);
    return { ok: false, open: true, rows: [] };
  }
}

/** Убрать адрес вручную: почтовый сервер сообщил, что такого ящика нет, или человек попросил письмом. */
export async function remove(raw: unknown, now = Date.now()): Promise<DigestAnswer> {
  const email = addressToRemove(raw);
  if (!email) return { ok: false, error: "Проверьте, пожалуйста, адрес почты" };
  try {
    return await locked(async () => {
      await ready();
      const before = await read(now);
      const next = unsubscribe(before.store, { email });
      if (next.removed) await save(next.store, before, now);
      return { ok: true as const };
    });
  } catch (error) {
    return failure(error);
  }
}
