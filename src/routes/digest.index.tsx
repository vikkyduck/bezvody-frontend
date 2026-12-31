import { Link, createFileRoute } from "@tanstack/react-router";
import { useState, type FormEvent } from "react";

import {
  DigestFrame,
  digestButton,
  digestInput,
  digestLabel,
  digestText,
} from "@/components/DigestFrame";
import { CONSENT_LABEL } from "@/lib/digest";
import { subscribeDigestServer } from "@/lib/server-digest";

const TITLE = "Дайджест ИИ | NOWATER.TECH";
const DESCRIPTION =
  "Письмо раз в неделю о новых возможностях нейросетей: ИИ-модели и сервисы американских и китайских разработчиков.";

export const Route = createFileRoute("/digest/")({
  head: () => ({
    meta: [
      { title: TITLE },
      { name: "description", content: DESCRIPTION },
      { property: "og:title", content: TITLE },
      { property: "og:description", content: DESCRIPTION },
      { property: "og:type", content: "website" },
      // Сайт закрыт от поиска целиком (см. __root.tsx). Открыть эту страницу - решение
      // владельца: тогда здесь нужен content "index, follow".
      { name: "robots", content: "noindex" },
    ],
  }),
  component: Subscribe,
});

/** Нижняя метка, как на витрине: одна строка факта под служебным словом. */
function Meta({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className={digestLabel}>{label}</div>
      <div className="mt-2 text-[12px] leading-none">{value}</div>
    </div>
  );
}

function Subscribe() {
  const [email, setEmail] = useState("");
  const [consent, setConsent] = useState(false);
  // Поле-ловушка для роботов: человек его не видит и не заполняет.
  const [trap, setTrap] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!email.trim()) return setError("Впишите, пожалуйста, адрес почты");
    // Без согласия форма не уходит: галочку ставит только сам человек.
    if (!consent) return setError("Для подписки нужно согласие на обработку адреса");
    setBusy(true);
    setError(null);
    try {
      const answer = await subscribeDigestServer({ data: { email, consent, trap } });
      if (answer.ok) setDone(true);
      else setError(answer.error);
    } catch {
      setError("Сайт не ответил. Попробуйте, пожалуйста, еще раз");
    } finally {
      setBusy(false);
    }
  }

  return (
    <DigestFrame>
      <div className="mx-auto grid w-full max-w-[1600px] flex-1 items-center gap-14 px-6 pb-12 pt-[9vh] sm:px-10 md:px-[4.1vw] lg:grid-cols-[minmax(0,1fr)_minmax(0,440px)] lg:gap-20 lg:pt-[11vh]">
        <section className="rise rise-1 max-w-[700px]">
          <h1 className="text-[clamp(2.25rem,5.2vw,5rem)] font-normal leading-[1.02]">
            Дайджест ИИ
            <br />
            <span className="text-[color:var(--color-text-muted)]">раз в неделю</span>
          </h1>
          <p className={`${digestText} mt-10 max-w-[46ch]`}>
            Письмо о том, что нового появилось в нейросетях за неделю. Новые возможности, новые
            ИИ-модели и новые сервисы американских и китайских разработчиков.
          </p>
          <p className={`${digestText} mt-5 max-w-[46ch]`}>
            В каждом выпуске три ответа: что теперь можно сделать, где это работает и на каком
            тарифе, как попробовать сегодня.
          </p>
        </section>

        {/* Форма не в карточке, как и на входе: одно действие рамки не требует. */}
        <section className="rise rise-2 w-full">
          {done ? (
            <div role="status">
              <div className={digestLabel}>Остался один шаг</div>
              <p className="mt-4 text-2xl font-normal leading-[1.2] sm:text-3xl">Заявка принята</p>
              <p className="mt-5 text-sm leading-relaxed text-[color:var(--color-text-secondary)]">
                Если этот адрес еще не подписан, на него придет письмо со ссылкой подтверждения.
                Подписка начнется после подтверждения по ссылке, ссылка действует 7 дней.
              </p>
            </div>
          ) : (
            <form onSubmit={submit} noValidate>
              <label htmlFor="digest-email" className={digestLabel}>
                Адрес почты
              </label>
              <input
                id="digest-email"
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
                aria-describedby={error ? "digest-error" : undefined}
                className={digestInput}
              />
              <input
                type="text"
                name="digest-extra"
                tabIndex={-1}
                autoComplete="off"
                aria-hidden="true"
                value={trap}
                onChange={(e) => setTrap(e.target.value)}
                className="absolute left-[-9999px] h-px w-px opacity-0"
              />

              <label className="mt-7 flex cursor-pointer items-start gap-3 py-1 text-[13px] leading-[1.55] text-[color:var(--color-text-secondary)]">
                <input
                  type="checkbox"
                  name="consent"
                  checked={consent}
                  onChange={(e) => {
                    setConsent(e.target.checked);
                    if (error) setError(null);
                  }}
                  className="mt-[2px] h-[18px] w-[18px] flex-none cursor-pointer accent-[color:var(--color-accent)]"
                />
                <span>
                  {CONSENT_LABEL}.{" "}
                  <Link
                    to="/digest/soglasie"
                    className="text-[color:var(--color-text-primary)] underline underline-offset-4"
                  >
                    Текст согласия и политика
                  </Link>
                </span>
              </label>

              {error ? (
                <p
                  id="digest-error"
                  role="alert"
                  className="mt-4 text-sm leading-relaxed text-[color:var(--color-accent)]"
                >
                  {error}
                </p>
              ) : null}

              <button type="submit" disabled={busy} className={`${digestButton} mt-8`}>
                {busy ? "Записываем" : "Подписаться"}
              </button>
            </form>
          )}
        </section>

        <div className="rise rise-3 border-t border-[color:var(--color-line)] pt-6 lg:col-span-2">
          <div className="flex flex-wrap gap-x-16 gap-y-6">
            <Meta label="Выходит" value="По субботам в 12:00 мск" />
            <Meta label="Чтение" value="3-5 минут" />
            <Meta label="Отписка" value="Ссылка в каждом письме" />
          </div>
        </div>
      </div>
    </DigestFrame>
  );
}
