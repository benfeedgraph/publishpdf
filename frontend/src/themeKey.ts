/** A design as text for telling whether two designs are the same: its values, with every object's
 *  keys in one order. A report's saved design comes back from the database with its keys reordered,
 *  so two equal designs can differ as plain JSON.stringify text. */
export function themeKey(theme: unknown): string {
  return JSON.stringify(theme, (_key, value: unknown) =>
    value && typeof value === "object" && !Array.isArray(value)
      ? Object.fromEntries(Object.entries(value).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)))
      : value);
}
