import { Link, createFileRoute } from "@tanstack/react-router";
import { useEffect, type ReactNode } from "react";

import { DigestFrame, digestLabel } from "@/components/DigestFrame";
import {
  BACKUP_DAYS,
  CONSENT_VERSION,
  CONTACT_EMAIL,
  DIGEST_NAME,
  ISSUE_DAY,
  JOURNAL_DAYS,
  OPERATOR,
  PENDING_DAYS,
} from "@/lib/digest";

const TITLE = "Согласия и политика рассылки | NOWATER.TECH";

export const Route = createFileRoute("/digest/soglasie")({
  head: () => ({
    meta: [
      { title: TITLE },
      {
        name: "description",
        content: `Согласие на обработку персональных данных, согласие на получение рассылки и политика обработки данных рассылки ${DIGEST_NAME}.`,
      },
      { property: "og:title", content: TITLE },
      { name: "robots", content: "noindex" },
    ],
  }),
  component: Documents,
});

/**
 * Тексты составлены по типовым шаблонам для формы с одним полем - адресом почты.
 * Это рабочие черновики, а не заключение юриста. Версия согласий записывается
 * к каждому адресу: при правке любого из трех текстов меняется CONSENT_VERSION в digest.ts.
 *
 * Согласий два, у каждого своя отметка в форме и свой текст: на обработку персональных
 * данных (якорь soglasie) и на получение рассылки (якорь rassylka). Согласие на обработку
 * данных оформляется отдельно от других документов, которые подтверждает человек.
 */

const edition = CONSENT_VERSION.split("-").reverse().join(".");

function Part({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="border-t border-[color:var(--color-line)] py-7">
      <h3 className="text-[17px] font-semibold leading-[1.35]">{title}</h3>
      <div className="mt-3 space-y-3 text-[15px] leading-[1.65] text-[color:var(--color-text-secondary)]">
        {children}
      </div>
    </section>
  );
}

const mail = (
  <a
    href={`mailto:${CONTACT_EMAIL}`}
    className="text-[color:var(--color-text-primary)] underline underline-offset-4"
  >
    {CONTACT_EMAIL}
  </a>
);

const off = (
  <Link
    to="/digest/otpiska"
    className="text-[color:var(--color-text-primary)] underline underline-offset-4"
  >
    странице отписки
  </Link>
);

function Documents() {
  // Отметка в форме подписки ведет к своему документу по якорю. Страница встает на него сразу,
  // без плавной прокрутки: человек пришел прочитать один текст, а не всю страницу.
  useEffect(() => {
    const id = window.location.hash.slice(1);
    if (id) document.getElementById(id)?.scrollIntoView({ behavior: "instant", block: "start" });
  }, []);

  return (
    <DigestFrame>
      <div className="mx-auto w-full max-w-[1600px] flex-1 px-6 pb-16 pt-[9vh] sm:px-10 md:px-[4.1vw]">
        <h1 className="rise rise-1 text-[clamp(2.25rem,5vw,4.25rem)] font-normal leading-[1.02]">
          Согласия
          <br />
          <span className="text-[color:var(--color-text-muted)]">и политика рассылки</span>
        </h1>
        <p className={`rise rise-1 mt-6 ${digestLabel}`}>Редакция от {edition}</p>

        <div className="rise rise-2 mt-12 grid gap-x-20 gap-y-14 lg:grid-cols-2">
          <div className="max-w-[640px] space-y-14">
            <article id="soglasie" className="scroll-mt-8">
              <h2 className="ui-h2 pb-6">Согласие на обработку персональных данных</h2>
              <Part title="Кому и на что дается согласие">
                <p>
                  Отмечая это согласие в форме подписки, я разрешаю оператору обрабатывать мои
                  персональные данные на условиях этого документа. Оператор - {OPERATOR}.
                </p>
              </Part>
              <Part title="Какие данные">
                <p>
                  Адрес электронной почты. Вместе с ним записываются дата и время согласия, адрес
                  сети (IP) и редакция этого текста.
                </p>
              </Part>
              <Part title="Цель">
                <p>
                  Отправка рассылки "{DIGEST_NAME}" раз в месяц, письма со ссылкой подтверждения
                  адреса и одного приветственного письма после подтверждения.
                </p>
              </Part>
              <Part title="Действия с данными">
                <p>
                  Сбор, запись, хранение, уточнение, использование и удаление. Обработка
                  автоматизированная.
                </p>
              </Part>
              <Part title="Срок">
                <p>
                  Согласие действует до отписки. Адрес, который не подтвердили по ссылке из письма,
                  удаляется через {PENDING_DAYS} дней.
                </p>
              </Part>
              <Part title="Как отозвать согласие">
                <p>
                  Отписаться можно по ссылке в конце любого письма рассылки или на {off}. Третий
                  способ - письмо на {mail}.
                </p>
                <p>
                  После отписки адрес удаляется из списка рассылки сразу, из резервных копий - в
                  течение {BACKUP_DAYS} дней.
                </p>
              </Part>
            </article>

            <article id="rassylka" className="scroll-mt-8">
              <h2 className="ui-h2 pb-6">Согласие на получение рассылки</h2>
              <Part title="На что дается согласие">
                <p>
                  Отмечая это согласие в форме подписки, я соглашаюсь получать от оператора по
                  электронной почте рассылку "{DIGEST_NAME}". Оператор - {OPERATOR}.
                </p>
              </Part>
              <Part title="Что приходит">
                <p>
                  Одно письмо в месяц, {ISSUE_DAY}-го числа: рабочая сводка автора о применении ИИ.
                  В письмах автор рассказывает о своих продуктах и проектах.
                </p>
                <p>
                  До первого письма рассылки приходит письмо со ссылкой подтверждения адреса. После
                  подтверждения приходит одно приветственное письмо.
                </p>
              </Part>
              <Part title="Срок и отказ">
                <p>
                  Согласие действует до отписки. Отписаться можно по ссылке в конце любого письма
                  рассылки или на {off}.
                </p>
              </Part>
            </article>
          </div>

          <article id="politika" className="max-w-[640px] scroll-mt-8">
            <h2 className="ui-h2 pb-6">Политика обработки персональных данных</h2>
            <Part title="Оператор">
              <p>
                {OPERATOR}. Адрес для обращений - {mail}.
              </p>
            </Part>
            <Part title="Какие данные обрабатываются">
              <p>
                Адрес электронной почты, дата и время согласия, адрес сети (IP) и редакция текста
                согласия. Других данных форма подписки не собирает.
              </p>
            </Part>
            <Part title="Цель и основание">
              <p>
                Данные нужны для одной цели - отправлять рассылку "{DIGEST_NAME}" раз в месяц.
                Основание обработки - согласие подписчика по Федеральному закону N 152-ФЗ "О
                персональных данных".
              </p>
            </Part>
            <Part title="Как подтверждается адрес">
              <p>
                После заявки на адрес приходит письмо со ссылкой. Рассылка начинается только после
                подтверждения по этой ссылке. Сразу после подтверждения приходит приветственное
                письмо.
              </p>
            </Part>
            <Part title="Где хранятся данные и кто их видит">
              <p>
                Список адресов хранится на сервере в России. Доступ к нему есть только у оператора.
              </p>
              <p>
                Письма отправляются через сервисы Яндекса: Яндекс Почту или Yandex Cloud Postbox.
                Для доставки сервису передается адрес получателя. Другим лицам адреса не передаются.
              </p>
            </Part>
            <Part title="Срок хранения">
              <p>
                Адрес хранится до отписки. Неподтвержденный адрес удаляется через {PENDING_DAYS}{" "}
                дней, резервные копии списка - через {BACKUP_DAYS} дней.
              </p>
              <p>
                Если почтовый сервер не принял письмо на адрес, запись об этом хранится в журнале
                отправки {JOURNAL_DAYS} дней.
              </p>
            </Part>
            <Part title="Права подписчика">
              <p>
                Подписчик вправе узнать, какие его данные хранятся, исправить адрес, удалить его и
                отозвать согласие. Для этого достаточно письма на {mail}.
              </p>
              <p>Оператор отвечает на обращение в течение 10 рабочих дней.</p>
            </Part>
            <Part title="Файлы cookie и счетчики">
              <p>Страницы подписки не ставят файлы cookie и не используют счетчики посещаемости.</p>
            </Part>
            <Part title="Изменения политики">
              <p>Новая редакция публикуется на этой странице с датой вверху.</p>
            </Part>
          </article>
        </div>
      </div>
    </DigestFrame>
  );
}
