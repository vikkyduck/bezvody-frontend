/**
 * Список подписчиков "Дайджеста ИИ" на диске. Только сервер: модуль подключается
 * динамически изнутри серверных функций, иначе node:fs поедет в браузерный бандл.
 *
 * Список лежит не в BV_DATA_DIR и не в PostgreSQL, а в своей папке: его читает
 * шлюз рассылки (пользователь radar), которому остальные данные платформы закрыты.
 * Папку на сервере создает deploy/setup-digest.sh с нужными правами. Письма сайт
 * не отправляет и пароля почты не знает: он кладет в очередь outbox адрес и ключ,
 * а письмо подтверждения с постоянным текстом отправляет шлюз.
 */
import {
  BACKUP_DAYS,
  PENDING_DAYS,
  REQUESTS_PER_HOUR,
  addressHint,
  cleanEmail,
  confirm,
  emptyStore,
  looksLikeKey,
  moscowDay,
  rows,
  subscribe,
  tidy,
  unsubscribe,
  type Store,
  type SubscriberRow,
} from "./digest";

const production = () => process.env["NODE_ENV"] === "production";
const dir = () =>
  process.env["BV_DIGEST_DIR"]?.trim() ||
  (production() ? "/var/lib/nowater-digest/site" : ".data/digest");
const storeFile = () => `${dir()}/subscribers.json`;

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

/**
 * Нет файла - список пуст. Файл есть, но не читается - это сбой, а не пустой
 * список: записать поверх него нового подписчика значило бы стереть остальных.
 */
async function read(): Promise<Store> {
  const { readFile } = await import("node:fs/promises");
  let text: string;
  try {
    text = await readFile(storeFile(), "utf8");
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return emptyStore();
    throw error;
  }
  const raw = JSON.parse(text) as Partial<Store>;
  if (!Array.isArray(raw.items)) throw new Error("subscribers.json: items is not a list");
  return { version: 1, items: raw.items, day: raw.day ?? { date: "", letters: 0 } };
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

async function write(store: Store, now: number): Promise<void> {
  const { copyFile, mkdir, rename, writeFile } = await import("node:fs/promises");
  // Раз в сутки перед первой записью - копия вчерашнего списка. Другой копии у него нет:
  // deploy/backup.sh архивирует только BV_DATA_DIR.
  const backups = `${dir()}/backup`;
  const copy = `${backups}/subscribers-${moscowDay(now)}.json`;
  try {
    await mkdir(backups, { recursive: true, mode: 0o750 });
    await copyFile(storeFile(), copy, (await import("node:fs")).constants.COPYFILE_EXCL);
  } catch {
    /* копия за сегодня уже есть или списка еще нет */
  }
  await dropOldBackups(now);
  // Через временный файл: шлюз и обрыв записи никогда не увидят половину списка.
  const tmp = `${storeFile()}.${crypto.randomUUID()}.tmp`;
  await writeFile(tmp, JSON.stringify(store, null, 1), { encoding: "utf8", mode: 0o640 });
  await rename(tmp, storeFile());
}

/** Заявки идут по одной: сайт - один процесс, и очереди внутри него достаточно. */
let queue: Promise<unknown> = Promise.resolve();
function locked<T>(work: () => Promise<T>): Promise<T> {
  const next = queue.then(work, work);
  queue = next.catch(() => undefined);
  return next;
}

/** Адрес и ключ для письма подтверждения. Файл появляется целиком: шлюз читает только *.json. */
async function enqueue(letter: { to: string; key: string }, now: number): Promise<string> {
  const { rename, writeFile } = await import("node:fs/promises");
  const name = `${dir()}/outbox/${now}-${crypto.randomUUID()}`;
  await writeFile(`${name}.tmp`, JSON.stringify(letter), { encoding: "utf8", mode: 0o640 });
  await rename(`${name}.tmp`, `${name}.json`);
  return `${name}.json`;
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
  data: { email?: unknown; consent?: unknown; trap?: unknown },
  ip: string,
  now = Date.now(),
): Promise<DigestAnswer> {
  // Поле-ловушка: человек его не видит, а робот заполняет. Роботу отвечаем как всем.
  if (String(data.trap ?? "").trim()) return { ok: true };
  const email = cleanEmail(data.email);
  if (!email) return { ok: false, error: addressHint(data.email) };
  if (data.consent !== true)
    return { ok: false, error: "Для подписки нужно согласие на обработку адреса" };
  if (!allowed("subscribe", ip, now)) return { ok: false, error: TOO_OFTEN };

  try {
    return await locked(async () => {
      await ready();
      const next = subscribe(await read(), email, ip, now, `d${randomKey()}`);
      if (next.result === "full")
        return {
          ok: false as const,
          error: "Сегодня заявок больше, чем писем подтверждения. Попробуйте, пожалуйста, завтра",
        };
      if (!next.letter) return { ok: true as const };
      // Сначала письмо в очередь, потом запись: адрес без письма остался бы ждать сутки.
      const queued = await enqueue(next.letter, now);
      try {
        await write(next.store, now);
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

/** Подтверждение по ссылке из письма. */
export async function confirmRequest(key: unknown, now = Date.now()): Promise<DigestAnswer> {
  const stale = "Ссылка уже не действует. Подписку можно оформить заново";
  if (!looksLikeKey(key)) return { ok: false, error: stale };
  try {
    return await locked(async () => {
      await ready();
      const before = await read();
      const next = confirm(before, key, now);
      if (next.store !== before) await write(next.store, now);
      return next.ok ? { ok: true as const } : { ok: false as const, error: stale };
    });
  } catch (error) {
    return failure(error);
  }
}

/** Отписка по личной ссылке из письма. Повторная отписка - тоже успех. */
export async function unsubscribeByKey(key: unknown, now = Date.now()): Promise<DigestAnswer> {
  if (!looksLikeKey(key)) return { ok: false, error: "Ссылка отписки повреждена" };
  try {
    return await locked(async () => {
      await ready();
      const next = unsubscribe(await read(), { key });
      if (next.removed) await write(next.store, now);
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
      const next = unsubscribe(await read(), { email });
      if (next.removed) await write(next.store, now);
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
    const queuedAt = Number(/^(\d+)-.+\.(?:json|tmp)$/.exec(name)?.[1]);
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
    if (!/^subscribers\.json\..+\.tmp$/.test(name)) continue;
    const info = await stat(`${dir()}/${name}`).catch(() => null);
    if (info && info.mtimeMs <= now - 3600 * 1000)
      await unlink(`${dir()}/${name}`).catch(() => undefined);
  }
}

/**
 * Уборка по расписанию из src/server.ts. Адрес, который не подтвердили за 7 дней, заявка в
 * очереди писем старше 7 дней и копии списка старше 14 дней удаляются, даже если на форму
 * никто не заходит: сроки названы в политике. Пока списка нет, уборка ничего не создает.
 */
export async function sweep(now = Date.now()): Promise<void> {
  try {
    await locked(async () => {
      const { stat } = await import("node:fs/promises");
      await dropOldRequests(now);
      await dropStrayCopies(now);
      if (!(await stat(storeFile()).catch(() => null))) return;
      const before = await read();
      const next = tidy(before, now);
      if (next.items.length !== before.items.length) await write(next, now);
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
    return { ok: true, open: true, rows: rows(tidy(await locked(read), now)) };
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
      const next = unsubscribe(await read(), { email });
      if (next.removed) await write(next.store, now);
      return { ok: true as const };
    });
  } catch (error) {
    return failure(error);
  }
}
