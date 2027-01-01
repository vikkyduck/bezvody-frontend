import { useCallback, useEffect, useMemo, useState } from "react";

import { PENDING_DAYS, type SubscriberRow } from "@/lib/digest";
import { listDigestServer, removeDigestServer } from "@/lib/server-digest";
import { useSession } from "@/lib/session";

/**
 * Подписчики "Дайджеста ИИ" глазами администратора.
 *
 * Список ведет сам сайт: человек подписывается и отписывается без участия
 * администратора. Удаление здесь нужно для двух случаев: почтовый сервер
 * сообщил, что такого ящика нет, или человек попросил убрать адрес письмом.
 *
 * В базе рассылки только адреса, которые человек сам подтвердил по ссылке из письма.
 * Заявки без подтверждения показаны отдельно: в базу они не входят. Добавить адрес
 * в базу отсюда нельзя.
 */
export function DigestSubscribers() {
  const { code } = useSession();
  const [rows, setRows] = useState<SubscriberRow[] | null>(null);
  const [open, setOpen] = useState(true);
  const [failed, setFailed] = useState(false);
  const [query, setQuery] = useState("");
  // Удаление в два нажатия: адрес из списка не вернуть, человеку пришлось бы подписываться заново.
  const [asking, setAsking] = useState("");
  const [busy, setBusy] = useState("");

  const load = useCallback(() => {
    if (!code) return;
    listDigestServer({ data: { code } })
      .then((answer) => {
        setRows(answer.rows);
        setOpen(answer.open);
        setFailed(!answer.ok);
      })
      .catch(() => {
        setRows([]);
        setFailed(true);
      });
  }, [code]);

  useEffect(load, [load]);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (rows ?? []).filter((row) => !q || row.email.includes(q));
  }, [rows, query]);

  async function remove(email: string) {
    if (!code) return;
    setBusy(email);
    try {
      const answer = await removeDigestServer({ data: { code, email } });
      if (!answer.ok) setFailed(true);
    } finally {
      setBusy("");
      setAsking("");
      load();
    }
  }

  if (!rows) return <p className="ui-support">Загружаю…</p>;

  const total = rows.filter((row) => row.status === "confirmed").length;
  const asked = rows.length - total;
  const confirmed = shown.filter((row) => row.status === "confirmed");
  const waiting = shown.filter((row) => row.status !== "confirmed");

  const line = (row: SubscriberRow) => (
    <li key={row.email} className="card-flat px-5 py-4">
      <div className="flex flex-wrap items-center gap-4">
        <div className="min-w-0 flex-1">
          <span className="ui-title break-all">{row.email}</span>
          <p className="ui-meta mt-1">
            {row.status === "confirmed"
              ? `Подтвержден ${day(row.confirmedAt)}`
              : `Ждет подтверждения с ${day(row.createdAt)}`}
          </p>
        </div>
        {asking === row.email ? (
          <span className="flex gap-2">
            <button
              onClick={() => void remove(row.email)}
              disabled={busy === row.email}
              className="btn btn-glass ui-meta disabled:opacity-50"
            >
              {busy === row.email ? "Удаляю" : "Да, удалить"}
            </button>
            <button onClick={() => setAsking("")} className="btn btn-ghost ui-meta">
              Оставить
            </button>
          </span>
        ) : (
          <button onClick={() => setAsking(row.email)} className="btn btn-ghost ui-meta">
            Удалить
          </button>
        )}
      </div>
    </li>
  );

  return (
    <div className="space-y-6">
      <section>
        <h2 className="ui-h2 mb-1">
          Подписчики дайджеста <span className="text-muted-foreground">· {total}</span>
        </h2>
        <p className="measure ui-support">
          В базе рассылки только адреса, которые подтвердили подписку по ссылке из письма. Форма
          подписки открыта по адресу{" "}
          <a href="/digest" className="underline underline-offset-4">
            nowater.tech/digest
          </a>
        </p>
        {!open ? (
          <p className="measure ui-support mt-3 text-[color:var(--color-accent)]">
            Подписка на сервере еще не установлена: форма отвечает, что подписка пока не открыта.
            Установка описана в digest/README.md
          </p>
        ) : null}
        {failed ? (
          <p className="measure ui-support mt-3 text-[color:var(--color-accent)]">
            Список не прочитался или не записался. Причина - в журнале сервера
          </p>
        ) : null}
        {rows.length > 8 ? (
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Адрес почты"
            className="ui-body mt-4 w-full max-w-[420px] rounded-[10px] border border-[color:var(--color-line)] bg-transparent px-3 py-2 outline-none transition-colors focus:border-[color:var(--color-text-primary)]/40"
          />
        ) : null}
      </section>

      {confirmed.length ? (
        <ul className="space-y-2.5">{confirmed.map(line)}</ul>
      ) : (
        <p className="ui-support">
          {total ? "По этому запросу адресов нет" : "Пока никто не подтвердил подписку"}
        </p>
      )}

      {asked ? (
        <section>
          <h2 className="ui-h2 mb-1">
            Заявки без подтверждения <span className="text-muted-foreground">· {asked}</span>
          </h2>
          <p className="measure ui-support">
            Эти адреса в базу не входят и писем выпуска не получают. Заявка удаляется через{" "}
            {PENDING_DAYS} дней, если человек не подтвердил адрес
          </p>
        </section>
      ) : null}
      {waiting.length ? (
        <ul className="space-y-2.5">{waiting.map(line)}</ul>
      ) : asked ? (
        <p className="ui-support">По этому запросу адресов нет</p>
      ) : null}
    </div>
  );
}

function day(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleDateString("ru-RU");
}
