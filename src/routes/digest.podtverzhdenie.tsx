import { Link, createFileRoute } from "@tanstack/react-router";
import { useState } from "react";

import { DigestAct, DigestFrame, digestButton, digestText } from "@/components/DigestFrame";
import { DIGEST_NAME, ISSUE_DAY, looksLikeKey } from "@/lib/digest";
import { confirmDigestServer } from "@/lib/server-digest";

const TITLE = "Подтверждение подписки | NOWATER.TECH";

export const Route = createFileRoute("/digest/podtverzhdenie")({
  // Ключ приходит из письма. Без него страница показывает путь к форме подписки.
  validateSearch: (search: Record<string, unknown>): { k?: string } =>
    typeof search["k"] === "string" ? { k: search["k"] } : {},
  head: () => ({
    meta: [
      { title: TITLE },
      { name: "description", content: `Подтверждение адреса для рассылки ${DIGEST_NAME}.` },
      { property: "og:title", content: TITLE },
      { name: "robots", content: "noindex" },
    ],
  }),
  component: Confirm,
});

/**
 * Подписка включается кнопкой, а не самим открытием страницы. Почтовые сервисы
 * заранее открывают ссылки из писем для проверки: без кнопки адрес подтверждал
 * бы робот, а не человек.
 */
function Confirm() {
  const { k } = Route.useSearch();
  const [state, setState] = useState<"ask" | "busy" | "done" | "stale">(
    looksLikeKey(k) ? "ask" : "stale",
  );
  const [error, setError] = useState<string | null>(null);

  async function confirm() {
    if (!looksLikeKey(k)) return;
    setState("busy");
    setError(null);
    try {
      const answer = await confirmDigestServer({ data: { key: k } });
      if (answer.ok) return setState("done");
      setError(answer.error);
      setState("stale");
    } catch {
      setError("Сайт не ответил. Попробуйте, пожалуйста, еще раз");
      setState("ask");
    }
  }

  return (
    <DigestFrame>
      {state === "done" ? (
        <DigestAct title="Подписка" muted="оформлена">
          <p className={digestText} role="status">
            {DIGEST_NAME} выходит {ISSUE_DAY}-го числа каждого месяца. Ссылка отписки стоит в конце
            каждого письма.
          </p>
        </DigestAct>
      ) : state === "stale" ? (
        <DigestAct title="Ссылка" muted="уже не действует">
          <p className={digestText} role="alert">
            {error ?? "Ссылка из письма действует 7 дней. Подписку можно оформить заново"}
          </p>
          <Link to="/digest" className={`${digestButton} mt-8`}>
            К форме подписки
          </Link>
        </DigestAct>
      ) : (
        <DigestAct title="Подтверждение" muted="подписки">
          <p className={digestText}>
            После подтверждения на этот адрес раз в месяц будет приходить {DIGEST_NAME}.
          </p>
          {error ? (
            <p
              role="alert"
              className="mt-4 text-sm leading-relaxed text-[color:var(--color-accent)]"
            >
              {error}
            </p>
          ) : null}
          <button
            type="button"
            onClick={() => void confirm()}
            disabled={state === "busy"}
            className={`${digestButton} mt-8`}
          >
            {state === "busy" ? "Записываем" : "Подтвердить подписку"}
          </button>
        </DigestAct>
      )}
    </DigestFrame>
  );
}
