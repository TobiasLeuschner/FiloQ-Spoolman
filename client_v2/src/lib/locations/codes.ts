import { getJson, HttpError } from '$lib/api/http';
import { getFields } from '$lib/api/fields';
import { getLocationById, getLocationExtra } from '$lib/api/locations';
import { parseSpoolCode } from '$lib/utils/spoolCode';

// Codes that stand for a location, shared with the FiloQ app:
//   - FiloQ Spoolman's own location labels (WEB+SPOOLMAN:L-<id>, by stable id),
//   - the FiloQ app's location codes (FILOQ:L-<url-encoded name>, by name),
//   - any QR code or NFC tag the app assigned to a location. The app keeps those
//     in the location's extra field `filoq_codes`: a JSON string holding one key
//     per line, `qr:<scanned text>` or `nfc:<tag UID>`.
// An assigned code wins over the location inside a code, as in the app.

/** Extra field of locations in which the FiloQ app keeps assigned codes. */
export const LOCATION_CODES_FIELD = 'filoq_codes';

const FILOQ_PREFIX = 'FILOQ:L-';

/** The location name inside a FiloQ app location code, or null. */
export function parseFiloqLocationCode(raw: string): string | null {
	const text = raw.trim();
	if (text.slice(0, FILOQ_PREFIX.length).toUpperCase() !== FILOQ_PREFIX) return null;
	try {
		const name = decodeURIComponent(text.slice(FILOQ_PREFIX.length)).trim();
		return name || null;
	} catch {
		return null; // broken escapes: not a location code
	}
}

/** The keys in a `filoq_codes` value, one per line. */
export function decodeCodes(raw: string | undefined): string[] {
	if (!raw) return [];
	let text: unknown;
	try {
		text = JSON.parse(raw);
	} catch {
		return [];
	}
	if (typeof text !== 'string') return [];
	return text
		.split(/\r?\n/)
		.map((l) => l.trim())
		.filter(Boolean);
}

export const qrKey = (raw: string) => `qr:${raw.trim()}`;
export const tagKey = (uid: string) => `nfc:${uid.replace(/[^0-9a-f]/gi, '').toUpperCase()}`;

/**
 * Search term for the location filter: unquoted means substring and case
 * insensitive, and a comma separates terms. The longest comma-free piece
 * narrows the candidates; the exact check happens on the values.
 */
export function searchTerm(key: string): string | null {
	const pieces = key
		.split(',')
		.map((p) => p.replaceAll('"', ''))
		.filter(Boolean)
		.sort((a, b) => b.length - a.length);
	return pieces[0] ?? null;
}

/** Whether a stored key is the scanned one. Tag UIDs compare without case. */
function sameKey(stored: string, key: string): boolean {
	return key.startsWith('nfc:') ? stored.toUpperCase() === key.toUpperCase() : stored === key;
}

// Whether the server has the field, asked once per page load. Without it the
// location filter would ignore the unknown key and match every location.
let fieldPresent: Promise<boolean> | null = null;
function hasCodesField(): Promise<boolean> {
	fieldPresent ??= getFields('location')
		.then((fields) => fields.some((f) => f.key === LOCATION_CODES_FIELD))
		.catch(() => {
			fieldPresent = null; // try again next time
			return false;
		});
	return fieldPresent;
}

/** The location a code or tag was assigned to in the FiloQ app, or null. */
export async function findAssignedLocation(key: string, signal?: AbortSignal): Promise<string | null> {
	const term = searchTerm(key);
	if (!term || !(await hasCodesField())) return null;
	const candidates = await getJson<string[]>(
		'/location',
		{ [`extra.${LOCATION_CODES_FIELD}`]: term },
		signal
	);
	for (const name of candidates) {
		const extra = await getLocationExtra(name);
		if (decodeCodes(extra[LOCATION_CODES_FIELD]).some((k) => sameKey(k, key))) return name;
	}
	return null;
}

/**
 * The location a scanned QR code stands for, or null when it isn't one: an
 * assigned code first, then FiloQ Spoolman's label (by id) or the FiloQ app's
 * code (by name). A spool or filament code is never a location.
 */
export async function resolveLocationCode(raw: string, signal?: AbortSignal): Promise<string | null> {
	const ref = parseSpoolCode(raw);
	if (ref && ref.kind !== 'location') return null;
	const assigned = await findAssignedLocation(qrKey(raw), signal);
	if (assigned) return assigned;
	if (ref?.kind === 'location') {
		try {
			return (await getLocationById(ref.id, signal)).name;
		} catch (e) {
			// Not found: a location that was removed or merged away.
			if (e instanceof HttpError && e.status === 404) return null;
			throw e;
		}
	}
	return parseFiloqLocationCode(raw);
}
