import { useCallback, useEffect, useMemo, useState } from "react";

import type { SubscriberRow } from "@/lib/digest";
import { listDigestServer, removeDigestServer } from "@/lib/server-digest";
import { useSession } from "@/lib/session";

/**
 * Подписчики "Дайджеста ИИ" глазами администратора.
 *
 * Список ведет сам сайт: человек подписывается и отписывается без участия
 * администратора. Удаление здесь нужно для двух случаев: почтовый сервер
 * сообщил, что такого ящика нет, или человек попросил убрать адрес письмом.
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

  const confirmed = rows.filter((row) => row.status === "confirmed").length;
  const pending = rows.length - confirmed;

  return (
    <div className="space-y-6">
      <section>
        <h2 className="ui-h2 mb-1">
          Подписчики дайджеста <span className="text-muted-foreground">· {confirmed}</span>
        </h2>
        <p className="measure ui-support">
          Письмо получают только подтвержденные адреса.
          {pending ? ` Ждут подтверждения: ${pending}.` : ""} Форма подписки открыта по адресу{" "}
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

      {shown.length ? (
        <ul className="space-y-2.5">
          {shown.map((row) => (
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
          ))}
        </ul>
      ) : (
        <p className="ui-support">
          {rows.length ? "По этому запросу адресов нет" : "Пока никто не подписался"}
        </p>
      )}
    </div>
  );
}

function day(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleDateString("ru-RU");
}
