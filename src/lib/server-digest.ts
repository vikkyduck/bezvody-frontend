/**
 * Подписка на "ЖЖ ИИ": серверные функции для страниц /digest и кабинета администратора.
 *
 * Работа с диском - в server-digest-store.ts, правила - в digest.ts. Здесь только
 * вход с сайта: откуда пришел запрос и кому что можно. Формы открыты всем, список
 * подписчиков - только администратору.
 */
import { createServerFn } from "@tanstack/react-start";

import type { DigestAnswer, DigestList, OffAnswer } from "./server-digest-store";

export type { DigestAnswer, DigestList, OffAnswer };

/** Адрес сети ставит nginx. Приложение слушает только петлю, поэтому заголовку можно верить. */
async function requestIp(): Promise<string> {
  const { getRequestHeader } = await import("@tanstack/react-start/server");
  return String(getRequestHeader("x-real-ip") ?? "")
    .trim()
    .slice(0, 64);
}

export const subscribeDigestServer = createServerFn({ method: "POST" })
  .validator((data: { email: string; consent: boolean; mailing: boolean; trap: string }) => data)
  .handler(async ({ data }): Promise<DigestAnswer> => {
    const store = await import("./server-digest-store");
    return store.subscribeRequest(data, await requestIp());
  });

export const confirmDigestServer = createServerFn({ method: "POST" })
  .validator((data: { key: string }) => data)
  .handler(async ({ data }): Promise<DigestAnswer> => {
    const store = await import("./server-digest-store");
    return store.confirmRequest(data.key);
  });

export const unsubscribeDigestServer = createServerFn({ method: "POST" })
  .validator((data: { key?: string; email?: string }) => data)
  .handler(async ({ data }): Promise<DigestAnswer> => {
    const store = await import("./server-digest-store");
    return data.key
      ? store.unsubscribeByKey(data.key)
      : store.unsubscribeByEmail(data.email, await requestIp());
  });

/**
 * Отписка самим открытием личной ссылки из письма. Заявку без подтверждения так не удалить:
 * для нее ответ просит кнопку.
 */
export const unsubscribeAtOnceDigestServer = createServerFn({ method: "POST" })
  .validator((data: { key: string }) => data)
  .handler(async ({ data }): Promise<OffAnswer> => {
    const store = await import("./server-digest-store");
    return store.unsubscribeAtOnce(data.key);
  });

// ── Администратор ─────────────────────────────────────────────────────────────

export const listDigestServer = createServerFn({ method: "POST" })
  .validator((data: { code: string }) => data)
  .handler(async ({ data }): Promise<DigestList> => {
    const d = await import("./server-data");
    const { me } = await d.whoIs(String(data.code ?? ""));
    if (!me || me.role !== "admin") return { ok: false, open: true, rows: [] };
    const store = await import("./server-digest-store");
    return store.list();
  });

export const removeDigestServer = createServerFn({ method: "POST" })
  .validator((data: { code: string; email: string }) => data)
  .handler(async ({ data }): Promise<DigestAnswer> => {
    const d = await import("./server-data");
    const { me } = await d.whoIs(String(data.code ?? ""));
    if (!me || me.role !== "admin")
      return { ok: false, error: "Список открыт только администратору" };
    const store = await import("./server-digest-store");
    return store.remove(data.email);
  });
