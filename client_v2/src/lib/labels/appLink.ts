import type { Spool, Tag } from '$lib/types';

// QR codes that open the FiloQ phone app.
//
// A spool's app QR code is a random code of its own, linked to the spool as a tag
// of format `qr`, and printed as the link FiloQ's NFC tags carry:
// `https://filoq.de/t/<code>`. The phone's camera opens the FiloQ app through that
// universal link, and the app finds the spool by the code in every library it
// knows, so the label keeps working after a move. The FiloQ app makes the same
// codes (`QrCodeTag` there), so a label printed by either one is the same code.
//
// Only spools get one: the tag table links tags to spools and filaments, and a
// filament or location label keeps the compact `WEB+SPOOLMAN:` form.

/** The tag `format` of a QR code; NFC tags never use it. */
export const QR_TAG_FORMAT = 'qr';

const HOST = 'filoq.de';
const LINK_VERSION = 1;
/** Random bytes per code: a UID length the app accepts, 16 hex digits in the link. */
const CODE_BYTES = 8;
/** UID lengths in bytes the FiloQ app accepts in a tag link (ISO 14443 / 15693). */
const UID_BYTES = new Set([4, 7, 8, 10]);

/** The link a code is printed as. */
export function appLinkUrl(code: string): string {
	return `https://${HOST}/t/${code}?v=${LINK_VERSION}`;
}

/** The link with a placeholder code, for previews before a spool has one. */
export const APP_LINK_PLACEHOLDER = appLinkUrl('0'.repeat(CODE_BYTES * 2));

/**
 * The code (uppercase hex) in a FiloQ tag link, or null if `raw` isn't one. Read
 * the way the app reads it: `https://filoq.de/t/<UID>`, separators allowed in the
 * UID, any `v` of 1 or more. NFC tag links printed as QR codes are read too.
 */
export function parseAppLink(raw: string): string | null {
	let url: URL;
	try {
		url = new URL(raw.trim());
	} catch {
		return null;
	}
	if (!/^https?:$/.test(url.protocol) || url.hostname.toLowerCase() !== HOST) return null;
	const segs = url.pathname.split('/').filter(Boolean);
	if (segs.length !== 2 || segs[0] !== 't') return null;
	const v = url.searchParams.get('v');
	if (v !== null && !(Number(v) >= 1)) return null;
	let raw2: string;
	try {
		raw2 = decodeURIComponent(segs[1]);
	} catch {
		return null;
	}
	const hex = raw2.replace(/[^0-9a-f]/gi, '').toUpperCase();
	if (/[^0-9a-f:\-_ ]/i.test(raw2) || hex.length % 2 !== 0 || !UID_BYTES.has(hex.length / 2)) return null;
	return hex;
}

/** The app QR code linked to a spool, if it has one. */
export function spoolQrCode(tags: Tag[]): string | undefined {
	return tags.find((t) => t.format === QR_TAG_FORMAT)?.uid;
}

/** A new random code. */
export function newQrCode(): string {
	const bytes = new Uint8Array(CODE_BYTES);
	crypto.getRandomValues(bytes);
	return [...bytes]
		.map((b) => b.toString(16).padStart(2, '0'))
		.join('')
		.toUpperCase();
}

/**
 * Give every spool in `spools` an app QR code: an existing one is kept, a spool
 * without one gets a new code linked through `link`. Returns the spools with
 * their codes in `tags`, and how many couldn't be linked (their labels fall back
 * to the `WEB+SPOOLMAN:` form).
 */
export async function ensureQrCodes(
	spools: Spool[],
	link: (spoolId: number, code: string) => Promise<Tag>
): Promise<{ spools: Spool[]; failed: number }> {
	let failed = 0;
	const out = await Promise.all(
		spools.map(async (s) => {
			if (spoolQrCode(s.tags)) return s;
			try {
				const tag = await link(s.id, newQrCode());
				return { ...s, tags: [...s.tags, tag] };
			} catch (e) {
				console.error(`Failed to link a QR code to spool ${s.id}`, e);
				failed++;
				return s;
			}
		})
	);
	return { spools: out, failed };
}
