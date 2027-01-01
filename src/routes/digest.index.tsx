import { Link, createFileRoute } from "@tanstack/react-router";
import { useState, type FormEvent } from "react";

import {
  DigestFrame,
  digestButton,
  digestInput,
  digestLabel,
  digestText,
} from "@/components/DigestFrame";
import {
  DIGEST_FULL_NAME,
  DIGEST_NAME,
  NEED_DATA_CONSENT,
  NEED_MAIL_CONSENT,
  SAMPLE_ISSUE,
} from "@/lib/digest";
import { subscribeDigestServer } from "@/lib/server-digest";

const HEADLINE = `${DIGEST_NAME} - ${DIGEST_FULL_NAME}`;
const TITLE = `${HEADLINE} | NOWATER.TECH`;
const DESCRIPTION =
  "Личный дневник о применении ИИ для руководителей. Одно письмо в месяц, 28-го числа.";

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

/**
 * Текст страницы - слова Виктории от 01.01.2027. Порядок блоков на телефоне тот же,
 * что в ее тексте: имя, пять фактов, состав выпуска, автор, форма.
 */
const FACTS: ReadonlyArray<readonly [string, string]> = [
  ["1", "письмо в месяц"],
  ["7", "минут на чтение"],
  ["0", "рекламы"],
  ["0", "рублей"],
  ["1", "клик на отписку"],
];

const INSIDE = [
  "Готовые инструкции для ИИ под управленческие задачи",
  "Защита от выдумок ИИ в расчетах, сводках и документах",
  "Список рабочих и нерабочих ИИ-сервисов за месяц",
];

/** Расшифровка имени: заглавные буквы светлее остальных и складываются в "ЖЖ ИИ". */
function FullName() {
  return (
    <>
      {DIGEST_FULL_NAME.split(" ").map((word, index) => {
        const first = word.charAt(0);
        const capital = first !== first.toLowerCase();
        return (
          <span key={`${index}-${word}`}>
            {index ? " " : null}
            {capital ? (
              <>
                <span className="text-[color:var(--color-text-primary)]">{first}</span>
                {word.slice(1)}
              </>
            ) : (
              word
            )}
          </span>
        );
      })}
    </>
  );
}

const consentRow =
  "flex cursor-pointer items-start gap-3 py-2 text-[13px] leading-[1.55] text-[color:var(--color-text-secondary)]";
const consentBox = "mt-[1px] h-5 w-5 flex-none cursor-pointer accent-[color:var(--color-accent)]";
const documentLink = "text-[color:var(--color-text-primary)] underline underline-offset-4";

function Subscribe() {
  const [email, setEmail] = useState("");
  // Две отметки, обе заранее не стоят: их ставит только сам человек.
  const [consent, setConsent] = useState(false);
  const [mailing, setMailing] = useState(false);
  // Поле-ловушка для роботов: человек его не видит и не заполняет.
  const [trap, setTrap] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!email.trim()) return setError("Впишите, пожалуйста, адрес почты");
    if (!consent) return setError(NEED_DATA_CONSENT);
    if (!mailing) return setError(NEED_MAIL_CONSENT);
    setBusy(true);
    setError(null);
    try {
      const answer = await subscribeDigestServer({ data: { email, consent, mailing, trap } });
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
      <div className="mx-auto grid w-full max-w-[1600px] flex-1 items-start gap-14 px-6 pb-14 pt-[7vh] sm:px-10 md:px-[4.1vw] lg:grid-cols-[minmax(0,1fr)_minmax(0,440px)] lg:gap-20 lg:pt-[9vh]">
        <div className="max-w-[720px]">
          <section className="rise rise-1">
            <h1 className="font-normal">
              {/* Для чтения вслух и поиска имя стоит одной строкой, как в тексте Виктории. */}
              <span className="sr-only">{HEADLINE}</span>
              <span
                aria-hidden="true"
                className="block text-[clamp(3.25rem,7.2vw,6.75rem)] leading-[0.96]"
              >
                {DIGEST_NAME}
              </span>
              <span
                aria-hidden="true"
                className="mt-5 block max-w-[27ch] text-[clamp(1.5rem,2.7vw,2.5rem)] leading-[1.1] text-[color:var(--color-text-muted)]"
              >
                <FullName />
              </span>
            </h1>
            <p className={`${digestText} mt-8 max-w-[46ch]`}>
              Личный дневник как в нулевых, только про нейросети и для руководителей
            </p>
          </section>

          <ul className="rise rise-2 mt-12 grid grid-cols-2 gap-x-6 gap-y-9 border-t border-[color:var(--color-line)] pt-8 sm:grid-cols-5">
            {FACTS.map(([number, words]) => (
              <li key={words}>
                <span className="block text-[clamp(2.75rem,4.4vw,4rem)] font-normal leading-none">
                  {number}
                </span>{" "}
                <span className="mt-3 block text-[12px] leading-[1.4] text-[color:var(--color-text-secondary)]">
                  {words}
                </span>
              </li>
            ))}
          </ul>

          <section className="rise rise-2 mt-12">
            <p className="max-w-[52ch] text-lg leading-[1.55] sm:text-xl">
              Каждое 28-е число присылаю рабочую сводку по ИИ: что сработало в моих продуктах и
              проектах с командами, что сломалось и что не оправдало затрат
            </p>
            <h2 className={`${digestLabel} mt-10`}>В каждом выпуске</h2>
            <ul className="mt-4 border-t border-[color:var(--color-line)]">
              {INSIDE.map((line) => (
                <li
                  key={line}
                  className="border-b border-[color:var(--color-line)] py-4 text-base leading-[1.5] text-[color:var(--color-text-secondary)] sm:text-lg"
                >
                  {line}
                </li>
              ))}
            </ul>
          </section>

          <section className="rise rise-3 mt-12">
            <p className="text-[17px] font-semibold leading-[1.35]">Виктория Уткина</p>
            <p className="mt-1 text-sm leading-[1.5] text-[color:var(--color-text-secondary)]">
              Владелица бюро "Без Воды"
            </p>
            <p className="mt-4 max-w-[58ch] text-[15px] leading-[1.65] text-[color:var(--color-text-secondary)]">
              Разрабатываю ИИ-продукты для CEO и топ-команд. За 2026 год сделала больше 20
              ИИ-решений для 15 и более команд, в том числе в ИТ, логистике, девелопменте и
              образовании. Веду стратегические сессии и практикумы по ИИ для руководителей.
            </p>
          </section>
        </div>

        {/* Форма не в карточке, как и на входе: одно действие рамки не требует.
            На широком экране она стоит рядом с текстом и не уходит при прокрутке. */}
        <section className="rise rise-2 w-full lg:sticky lg:top-10">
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
              {/* Страницу выпуска отдает nginx, а не приложение, поэтому ссылка обычная. */}
              {SAMPLE_ISSUE > 0 ? (
                <a
                  href={`/digest/${SAMPLE_ISSUE}`}
                  className={`${documentLink} mb-9 inline-flex min-h-11 items-center text-sm font-semibold`}
                >
                  Пример выпуска
                </a>
              ) : null}

              <label htmlFor="digest-email" className={digestLabel}>
                Email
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

              {/* Слова "Согласие на" ставят отметку, подчеркнутая часть открывает текст согласия
                  в соседней вкладке: так адрес, уже вписанный в поле, не пропадает. */}
              <label className={`${consentRow} mt-6`}>
                <input
                  type="checkbox"
                  name="consent"
                  checked={consent}
                  onChange={(e) => {
                    setConsent(e.target.checked);
                    if (error) setError(null);
                  }}
                  className={consentBox}
                />
                <span>
                  Согласие на{" "}
                  <Link
                    to="/digest/soglasie"
                    hash="soglasie"
                    target="_blank"
                    rel="noopener"
                    className={documentLink}
                  >
                    обработку персональных данных
                  </Link>
                </span>
              </label>
              <label className={consentRow}>
                <input
                  type="checkbox"
                  name="mailing"
                  checked={mailing}
                  onChange={(e) => {
                    setMailing(e.target.checked);
                    if (error) setError(null);
                  }}
                  className={consentBox}
                />
                <span>
                  Согласие на{" "}
                  <Link
                    to="/digest/soglasie"
                    hash="rassylka"
                    target="_blank"
                    rel="noopener"
                    className={documentLink}
                  >
                    получение рассылки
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
      </div>
    </DigestFrame>
  );
}
