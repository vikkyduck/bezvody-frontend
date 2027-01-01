import { Link, createFileRoute } from "@tanstack/react-router";
import { useEffect, useRef, useState, type FormEvent } from "react";

import {
  DigestAct,
  DigestFrame,
  digestButton,
  digestInput,
  digestLabel,
  digestText,
} from "@/components/DigestFrame";
import { DIGEST_NAME, looksLikeKey, openedByPerson } from "@/lib/digest";
import { unsubscribeAtOnceDigestServer, unsubscribeDigestServer } from "@/lib/server-digest";

const TITLE = "Отписка от рассылки | NOWATER.TECH";

export const Route = createFileRoute("/digest/otpiska")({
  // Личный ключ стоит в ссылке из письма. Без ключа страница спрашивает адрес.
  validateSearch: (search: Record<string, unknown>): { k?: string } =>
    typeof search["k"] === "string" ? { k: search["k"] } : {},
  head: () => ({
    meta: [
      { title: TITLE },
      { name: "description", content: `Отписка от рассылки ${DIGEST_NAME}.` },
      { property: "og:title", content: TITLE },
      { name: "robots", content: "noindex" },
    ],
  }),
  component: Unsubscribe,
});

/**
 * Личная ссылка из письма отписывает одним нажатием: страница делает это сама, как только ее
 * открыл человек. Кнопка остается для трех случаев: ключ принадлежит заявке без подтверждения,
 * страницу открыл робот или она открыта в фоне, сайт не ответил. Без ключа страница спрашивает
 * адрес.
 */
function Unsubscribe() {
  const { k } = Route.useSearch();
  const byLink = looksLikeKey(k);
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const tried = useRef(false);

  useEffect(() => {
    if (!looksLikeKey(k)) return;
    const key = k;
    async function atOnce() {
      if (tried.current) return;
      const page = { webdriver: navigator.webdriver, visibility: document.visibilityState };
      if (!openedByPerson(page)) return;
      tried.current = true;
      setBusy(true);
      try {
        const answer = await unsubscribeAtOnceDigestServer({ data: { key } });
        if (!answer.ok) setError(answer.error);
        else if (!("ask" in answer)) setDone(true);
      } catch {
        setError("Сайт не ответил. Попробуйте, пожалуйста, еще раз");
      } finally {
        setBusy(false);
      }
    }
    void atOnce();
    // Вкладку открыли в фоне: отписка сработает, когда человек на нее перейдет.
    const shown = () => void atOnce();
    document.addEventListener("visibilitychange", shown);
    return () => document.removeEventListener("visibilitychange", shown);
  }, [k]);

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
              ? `Письма ${DIGEST_NAME} на этот адрес больше не придут.`
              : `Если этот адрес был в списке, письма ${DIGEST_NAME} на него больше не придут.`}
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
          // Форма с адресом отправки работает и без скриптов страницы: тот же адрес принимает
          // отписку из почтовой программы (src/server.ts).
          <form
            method="post"
            action={`/digest/otpiska?k=${k}`}
            onSubmit={(e) => {
              e.preventDefault();
              void send({ key: k });
            }}
          >
            <p className={digestText}>
              После отписки адрес удаляется из списка рассылки {DIGEST_NAME}.
            </p>
            {problem}
            <button type="submit" disabled={busy} className={`${digestButton} mt-8`}>
              {busy ? "Отключаем" : "Отписаться"}
            </button>
          </form>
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
