// Запуск TS-тестов обычным Node без сборщика:
//   node --import ./tests/ts-resolve.mjs --test tests/digest.test.ts
// Node сам убирает типы, но не дописывает расширение к импортам вида "./digest".
// Этот файл дописывает ".ts" там, где модуль без расширения не нашелся.
import { registerHooks } from "node:module";

registerHooks({
  resolve(specifier, context, nextResolve) {
    try {
      return nextResolve(specifier, context);
    } catch (error) {
      if (!/^\.{1,2}\//.test(specifier) || /\.[cm]?[jt]sx?$/.test(specifier)) throw error;
      return nextResolve(`${specifier}.ts`, context);
    }
  },
});
