import { Link } from "@tanstack/react-router";
import type { ReactNode } from "react";

import { DIGEST_NAME } from "@/lib/digest";

/**
 * Общая рамка страниц рассылки "ЖЖ ИИ": та же сцена и та же шапка, что на витрине
 * и на входе. Человек приходит сюда по ссылке из письма и должен видеть тот же сайт.
 */

export const digestLabel =
  "text-[9px] font-semibold uppercase tracking-[0.2em] text-[color:var(--color-text-muted)]";
const quietLink = `${digestLabel} inline-flex min-h-11 items-center transition-colors hover:text-[color:var(--color-text-primary)]`;

export function DigestFrame({ children }: { children: ReactNode }) {
  return (
    <main className="stage flex min-h-screen flex-col">
      <header className="rise flex flex-none items-center justify-between px-6 pt-7 sm:px-10 md:px-[4.1vw] md:pt-10">
        <Link to="/" className="text-[12px] font-extrabold tracking-[0.02em]">
          NOWATER.TECH
        </Link>
        <Link to="/digest" className={quietLink}>
          {DIGEST_NAME}
        </Link>
      </header>

      {children}

      <footer className="rise rise-3 mx-auto flex w-full max-w-[1600px] flex-wrap items-center gap-x-8 gap-y-1 border-t border-[color:var(--color-line)] px-6 py-4 sm:px-10 md:px-[4.1vw]">
        <span className="mr-auto py-2 text-[12px] leading-relaxed text-[color:var(--color-text-muted)]">
          Адреса хранятся на серверах в России по требованиям 152-ФЗ
        </span>
        <Link to="/digest/soglasie" className={quietLink}>
          Согласия и политика
        </Link>
        <Link to="/digest/otpiska" className={quietLink}>
          Отписка
        </Link>
      </footer>
    </main>
  );
}

/** Экран одного действия: заголовок в две строки, пояснение и кнопка под ним. */
export function DigestAct({
  title,
  muted,
  children,
}: {
  title: string;
  muted?: string;
  children: ReactNode;
}) {
  return (
    <div className="mx-auto flex w-full max-w-[1600px] flex-1 flex-col justify-center px-6 pb-16 pt-[10vh] sm:px-10 md:px-[4.1vw]">
      <h1 className="rise rise-1 text-[clamp(2.5rem,6vw,5.25rem)] font-normal leading-[0.98]">
        {title}
        {muted ? (
          <>
            <br />
            <span className="text-[color:var(--color-text-muted)]">{muted}</span>
          </>
        ) : null}
      </h1>
      <div className="rise rise-2 mt-10 w-full max-w-[440px]">{children}</div>
    </div>
  );
}

export const digestText =
  "text-base leading-[1.6] text-[color:var(--color-text-secondary)] sm:text-lg";
export const digestButton =
  "btn btn-primary w-full text-[10px] font-bold uppercase tracking-[0.2em] disabled:opacity-40";
export const digestInput =
  "mt-4 w-full border-0 border-b border-[color:var(--color-line)] bg-transparent px-0 py-4 text-xl font-normal outline-none transition-[border-color,box-shadow] placeholder:text-[color:var(--color-text-muted)]/60 focus:border-[color:var(--color-text-primary)] focus:shadow-[inset_0_-1px_0_0_var(--color-text-primary)] focus-visible:outline-none sm:text-2xl";
