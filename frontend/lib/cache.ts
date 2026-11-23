/**
 * Pamięć podręczna danych na czas sesji karty. Dzięki niej po przejściu między widokami
 * albo kolekcjami od razu widać ostatnie dane (bez pustej strony), a świeże dociągają się w tle.
 * Czyszczona przy wylogowaniu.
 */
const store = new Map<string, unknown>();

export const cache = {
  get: <T>(key: string) => store.get(key) as T | undefined,
  has: (key: string) => store.has(key),
  set: <T>(key: string, value: T) => { store.set(key, value); return value; },
  clear: () => store.clear(),
};
