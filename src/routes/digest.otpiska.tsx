import { Link, createFileRoute } from "@tanstack/react-router";
import { useState, type FormEvent } from "react";

import {
  DigestAct,
  DigestFrame,
  digestButton,
  digestInput,
  digestLabel,
  digestText,
} from "@/components/DigestFrame";
import { looksLikeKey } from "@/lib/digest";
import { unsubscribeDigestServer } from "@/lib/server-digest";

const TITLE = "Отписка от рассылки | NOWATER.TECH";

export const Route = createFileRoute("/digest/otpiska")({
  // Личный ключ стоит в ссылке из письма. Без ключа страница спрашивает адрес.
  validateSearch: (search: Record<string, unknown>): { k?: string } =>
    typeof search["k"] === "string" ? { k: search["k"] } : {},
  head: () => ({
    meta: [
      { title: TITLE },
      { name: "description", content: "Отписка от рассылки Дайджест ИИ." },
      { property: "og:title", content: TITLE },
      { name: "robots", content: "noindex" },
    ],
  }),
  component: Unsubscribe,
});

function Unsubscribe() {
  const { k } = Route.useSearch();
  const byLink = looksLikeKey(k);
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function send(data: { key: string } | { email: string }) {
    setBusy(true);
    setError(null);
    try {
      const answer = await unsubscribeDigestServer({ data });
      if (answer.ok) setDone(true);
      else setError(answer.error);
    } catch {
      setError("Сайт не ответил. Попробуйте, пожалуйста, еще раз");
    } finally {
      setBusy(false);
    }
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    if (!email.trim()) return setError("Впишите, пожалуйста, адрес почты");
    void send({ email });
  }

  const problem = error ? (
    <p role="alert" className="mt-4 text-sm leading-relaxed text-[color:var(--color-accent)]">
      {error}
    </p>
  ) : null;

  if (done)
    return (
      <DigestFrame>
        <DigestAct title="Рассылка" muted="отключена">
          <p className={digestText} role="status">
            {byLink
              ? "Письма Дайджеста ИИ на этот адрес больше не придут."
              : "Если этот адрес был в списке, письма Дайджеста ИИ на него больше не придут."}
          </p>
          <Link to="/digest" className={`${digestButton} mt-8`}>
            Подписаться снова
          </Link>
        </DigestAct>
      </DigestFrame>
    );

  return (
    <DigestFrame>
      <DigestAct title="Отписка" muted="от рассылки">
        {byLink ? (
          <>
            <p className={digestText}>
              После отписки адрес удаляется из списка рассылки Дайджеста ИИ.
            </p>
            {problem}
            <button
              type="button"
              onClick={() => void send({ key: k })}
              disabled={busy}
              className={`${digestButton} mt-8`}
            >
              {busy ? "Отключаем" : "Отписаться"}
            </button>
          </>
        ) : (
          <form onSubmit={submit} noValidate>
            <label htmlFor="digest-off-email" className={digestLabel}>
              Адрес, на который приходит рассылка
            </label>
            <input
              id="digest-off-email"
              type="email"
              name="email"
              inputMode="email"
              autoComplete="email"
              autoCapitalize="none"
              spellCheck={false}
              value={email}
              onChange={(e) => {
                setEmail(e.target.value);
                if (error) setError(null);
              }}
              placeholder="name@company.ru"
              aria-invalid={error ? true : undefined}
              className={digestInput}
            />
            {problem}
            <button type="submit" disabled={busy} className={`${digestButton} mt-8`}>
              {busy ? "Отключаем" : "Отписаться"}
            </button>
          </form>
        )}
      </DigestAct>
    </DigestFrame>
  );
}
