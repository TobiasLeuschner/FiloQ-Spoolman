/**
 * A server-side name (snake_case) as the last part of a message key.
 *
 * The locale files go through paraglide's i18next plugin, which reads a trailing `_word` as
 * an i18next *context* and folds keys that share a stem into one message (`spool_low` and
 * `spool_empty` became `spool` with two contexts). Message keys therefore use camelCase, and
 * names coming from the server are converted before they are looked up.
 */
export function keyPart(name: string): string {
	return name.replace(/_([a-z0-9])/g, (_, c: string) => c.toUpperCase());
}
