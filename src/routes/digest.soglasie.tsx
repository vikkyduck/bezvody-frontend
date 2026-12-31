import { Link, createFileRoute } from "@tanstack/react-router";
import type { ReactNode } from "react";

import { DigestFrame, digestLabel } from "@/components/DigestFrame";
import {
  BACKUP_DAYS,
  CONSENT_VERSION,
  CONTACT_EMAIL,
  JOURNAL_DAYS,
  OPERATOR,
  PENDING_DAYS,
} from "@/lib/digest";

const TITLE = "Согласие и политика рассылки | NOWATER.TECH";

export const Route = createFileRoute("/digest/soglasie")({
  head: () => ({
    meta: [
      { title: TITLE },
      {
        name: "description",
        content:
          "Согласие на обработку адреса почты и политика обработки данных рассылки Дайджест ИИ.",
      },
      { property: "og:title", content: TITLE },
      { name: "robots", content: "noindex" },
    ],
  }),
  component: Documents,
});

/**
 * Тексты составлены по типовым шаблонам для формы с одним полем - адресом почты.
 * Это рабочие черновики, а не заключение юриста. Версия согласия записывается
 * к каждому адресу: при правке текста согласия меняется CONSENT_VERSION в digest.ts.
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
  return (
    <DigestFrame>
      <div className="mx-auto w-full max-w-[1600px] flex-1 px-6 pb-16 pt-[9vh] sm:px-10 md:px-[4.1vw]">
        <h1 className="rise rise-1 text-[clamp(2.25rem,5vw,4.25rem)] font-normal leading-[1.02]">
          Согласие
          <br />
          <span className="text-[color:var(--color-text-muted)]">и политика рассылки</span>
        </h1>
        <p className={`rise rise-1 mt-6 ${digestLabel}`}>Редакция от {edition}</p>

        <div className="rise rise-2 mt-12 grid gap-x-20 gap-y-14 lg:grid-cols-2">
          <article id="soglasie" className="max-w-[640px]">
            <h2 className="ui-h2 pb-6">Согласие на обработку персональных данных</h2>
            <Part title="Кому и на что дается согласие">
              <p>
                Отмечая согласие в форме подписки, я разрешаю оператору обрабатывать мои
                персональные данные на условиях этого документа. Оператор - {OPERATOR}.
              </p>
            </Part>
            <Part title="Какие данные">
              <p>
                Адрес электронной почты. Вместе с ним записываются дата и время согласия, адрес сети
                (IP) и редакция этого текста.
              </p>
            </Part>
            <Part title="Цель">
              <p>
                Отправка еженедельной рассылки "Дайджест ИИ" и письма со ссылкой подтверждения
                адреса.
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

          <article id="politika" className="max-w-[640px]">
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
                Данные нужны для одной цели - отправлять рассылку "Дайджест ИИ" раз в неделю.
                Основание обработки - согласие подписчика по Федеральному закону N 152-ФЗ "О
                персональных данных".
              </p>
            </Part>
            <Part title="Как подтверждается адрес">
              <p>
                После заявки на адрес приходит письмо со ссылкой. Рассылка начинается только после
                подтверждения по этой ссылке.
              </p>
            </Part>
            <Part title="Где хранятся данные и кто их видит">
              <p>
                Список адресов хранится на сервере в России. Доступ к нему есть только у оператора.
              </p>
              <p>
                Письма отправляются через сервис Яндекс Почта: для доставки ему передается адрес
                получателя. Другим лицам адреса не передаются.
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
