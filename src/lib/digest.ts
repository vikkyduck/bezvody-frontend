/**
 * "Дайджест ИИ": правила подписки. Без node-модулей: файл читают и страницы, и сервер.
 *
 * Список подписчиков ведет сайт, письма отправляет шлюз nowater-digest
 * (deploy/digest_gateway.py). Шлюз читает файл базы, поэтому форма записи -
 * адрес, статус, ключ, время подтверждения - меняется только вместе с ним.
 *
 * В базе рассылки лежат только адреса, которые человек сам подтвердил по ссылке из письма:
 * решение Виктории от 01.01.2027. Заявка ждет подтверждения в отдельном файле и в базу
 * не попадает. Порядок работы - digest/README.md.
 */

export const DIGEST_NAME = "Дайджест ИИ";

/** Оператор данных и адрес для обращений: стоят в согласии и политике. */
export const OPERATOR = "ИП Уткина Виктория Викторовна, ИНН 771586055972";
export const CONTACT_EMAIL = "vu@withoutwater.ru";

/** Версия текста согласия. Записывается к каждому адресу вместе со временем и адресом сети. */
export const CONSENT_VERSION = "2026-12-31";
export const CONSENT_LABEL =
  'Даю согласие на обработку адреса электронной почты для рассылки "Дайджест ИИ"';

/** Неподтвержденный адрес живет 7 дней: столько же действует ссылка из письма. */
export const PENDING_DAYS = 7;
/** Писем подтверждения на один адрес, пока он не подтвержден. */
export const MAX_LETTERS = 3;
/** Часов между письмами подтверждения на один адрес. */
export const LETTER_GAP_HOURS = 24;
/** Писем подтверждения за сутки на всех: столько же держит шлюз. Лимит бережет ящик отправителя. */
export const LETTERS_PER_DAY = 40;
/** Запросов в час с одного адреса сети. */
export const REQUESTS_PER_HOUR = 5;
/** Резервные копии списка хранятся столько дней. */
export const BACKUP_DAYS = 14;
/** Столько дней журнал отправки на сервере хранит адрес, который не принял почтовый сервер: LOG_DAYS в deploy/digest_gateway.py. */
export const JOURNAL_DAYS = 30;

export type Subscriber = {
  email: string;
  status: "pending" | "confirmed";
  /** Личный ключ: стоит в ссылках подтверждения и отписки */
  key: string;
  createdAt: string;
  confirmedAt?: string;
  /** Факт согласия: когда, с какого адреса сети, какая версия текста */
  consent: { at: string; ip: string; version: string };
  /** Когда уходили письма подтверждения */
  letters: string[];
};

export type Store = {
  version: 1;
  items: Subscriber[];
  /** Счет писем подтверждения за текущие сутки по Москве */
  day: { date: string; letters: number };
};

export const emptyStore = (): Store => ({ version: 1, items: [], day: { date: "", letters: 0 } });

/** База рассылки: только подтвержденные адреса. В файл, который читает шлюз, попадает только она. */
export const baseOf = (store: Store): Subscriber[] =>
  store.items.filter((item) => item.status === "confirmed");

/** Заявки: адреса, которые ждут подтверждения. Лежат в своем файле не дольше PENDING_DAYS дней. */
export const waitingOf = (store: Store): Subscriber[] =>
  store.items.filter((item) => item.status !== "confirmed");

/**
 * Список в памяти из двух файлов: базы и заявок. Запись из файла заявок подписчиком не
 * считается, что бы в ней ни стояло. Адрес, который есть в обоих файлах, берется из базы:
 * так бывает, если запись оборвалась между двумя файлами.
 */
export function joinStore(
  base: Subscriber[],
  waiting: Subscriber[],
  day: Store["day"] = { date: "", letters: 0 },
): Store {
  const known = new Set(base.map((item) => item.email));
  const rest = waiting
    .filter((item) => !known.has(item.email))
    .map((item) => (item.status === "pending" ? item : { ...item, status: "pending" as const }));
  return { version: 1, items: [...base, ...rest], day };
}

// То же правило, что в deploy/digest_gateway.py: адрес, который принял сайт, примет и шлюз.
// Только латиница: до знака @ буквы, цифры и знаки _ % + -, точка стоит только между ними.
// Домен - метки из букв, цифр и дефиса. Адрес с другими буквами почта шлюза не отправляет.
const EMAIL =
  /^[a-z0-9_%+-]+(?:\.[a-z0-9_%+-]+)*@(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,24}|xn--[a-z0-9-]{2,59})$/;
const KEY = /^[A-Za-z0-9_-]{20,64}$/;

export function cleanEmail(raw: unknown): string | null {
  const value = String(raw ?? "")
    .trim()
    .toLowerCase();
  // 254 знака на весь адрес и 64 до знака @: длины из RFC 5321.
  return value.length <= 254 && value.indexOf("@") <= 64 && EMAIL.test(value) ? value : null;
}

/** Ответ формы на адрес, который не прошел проверку. У адреса с буквами не на латинице своя подсказка. */
export const addressHint = (raw: unknown): string =>
  /\P{ASCII}/u.test(String(raw ?? "").trim())
    ? "Рассылка работает с адресами на латинице. Проверьте, пожалуйста, адрес почты"
    : "Проверьте, пожалуйста, адрес почты";

export const looksLikeKey = (raw: unknown): raw is string =>
  typeof raw === "string" && KEY.test(raw);

/** Дата по Москве в виде ГГГГ-ММ-ДД: сутки шлюза и сайта считаются одинаково. */
export const moscowDay = (now: number): string =>
  new Date(now + 3 * 3600 * 1000).toISOString().slice(0, 10);

const HOUR = 3600 * 1000;

/** Убирает адреса, которые не подтвердили за 7 дней, и начинает новые сутки счета. */
export function tidy(store: Store, now: number): Store {
  const border = now - PENDING_DAYS * 24 * HOUR;
  const items = store.items.filter(
    (item) => item.status === "confirmed" || Date.parse(item.createdAt) > border,
  );
  const date = moscowDay(now);
  const day = store.day.date === date ? store.day : { date, letters: 0 };
  return items.length === store.items.length && day === store.day
    ? store
    : { ...store, items, day };
}

export type Subscribed = {
  store: Store;
  /** Письмо подтверждения, которое нужно поставить в очередь */
  letter: { to: string; key: string } | null;
  /** queued - письмо уйдет, known - адрес уже подписан, waiting - письмо недавно уходило, full - суточный предел */
  result: "queued" | "known" | "waiting" | "full";
};

/** Заявка на подписку. Новый ключ нужен только новому адресу. */
export function subscribe(
  before: Store,
  email: string,
  ip: string,
  now: number,
  newKey: string,
): Subscribed {
  const store = tidy(before, now);
  const at = new Date(now).toISOString();
  // Суточный лимит проверяется первым: иначе в такой день по ответу формы было бы видно, есть ли адрес в списке.
  if (store.day.letters >= LETTERS_PER_DAY) return { store, letter: null, result: "full" };
  const known = store.items.find((item) => item.email === email);
  if (known?.status === "confirmed") return { store, letter: null, result: "known" };
  if (known) {
    const last = Date.parse(known.letters[known.letters.length - 1] ?? "") || 0;
    if (known.letters.length >= MAX_LETTERS || now - last < LETTER_GAP_HOURS * HOUR)
      return { store, letter: null, result: "waiting" };
  }

  const day = { ...store.day, letters: store.day.letters + 1 };
  if (known) {
    const items = store.items.map((item) =>
      item === known ? { ...item, letters: [...item.letters, at] } : item,
    );
    return {
      store: { ...store, items, day },
      letter: { to: email, key: known.key },
      result: "queued",
    };
  }
  const fresh: Subscriber = {
    email,
    status: "pending",
    key: newKey,
    createdAt: at,
    consent: { at, ip, version: CONSENT_VERSION },
    letters: [at],
  };
  return {
    store: { ...store, items: [...store.items, fresh], day },
    letter: { to: email, key: newKey },
    result: "queued",
  };
}

/** Подтверждение по ключу из письма. Повторное подтверждение ничего не меняет. */
export function confirm(before: Store, key: string, now: number): { store: Store; ok: boolean } {
  const store = tidy(before, now);
  const found = store.items.find((item) => item.key === key);
  if (!found) return { store, ok: false };
  if (found.status === "confirmed") return { store, ok: true };
  const items = store.items.map((item) =>
    item === found
      ? {
          ...item,
          status: "confirmed" as const,
          confirmedAt: new Date(now).toISOString(),
          letters: [],
        }
      : item,
  );
  return { store: { ...store, items }, ok: true };
}

/** Отписка: запись удаляется целиком. */
export function unsubscribe(
  store: Store,
  by: { key?: string; email?: string },
): { store: Store; removed: boolean } {
  const items = store.items.filter(
    (item) => !((by.key && item.key === by.key) || (by.email && item.email === by.email)),
  );
  return items.length === store.items.length
    ? { store, removed: false }
    : { store: { ...store, items }, removed: true };
}

/** Строка списка для администратора: без ключа и без адреса сети. */
export type SubscriberRow = {
  email: string;
  status: Subscriber["status"];
  createdAt: string;
  confirmedAt: string;
};

export const rows = (store: Store): SubscriberRow[] =>
  store.items
    .map((item) => ({
      email: item.email,
      status: item.status,
      createdAt: item.createdAt,
      confirmedAt: item.confirmedAt ?? "",
    }))
    .sort((a, b) => (b.confirmedAt || b.createdAt).localeCompare(a.confirmedAt || a.createdAt));
