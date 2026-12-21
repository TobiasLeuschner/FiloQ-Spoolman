import { parseSpoolCode } from '$lib/utils/spoolCode';
import { parseAppLink } from '$lib/labels/appLink';

// What can be typed or scanned into the stocktake's code field: a Spoolman QR code
// (as a USB barcode scanner types it), a FiloQ app code, a bare spool id, or a tag UID. A barcode
// scanner is a keyboard that ends with Enter, so one field covers all three.

export type CodeInput = { spool_id: number } | { tag_uid: string };

/** Turn a typed or scanned code into what to count, or null when it names nothing. */
export function parseCountCode(raw: string): CodeInput | null {
	const text = raw.trim();
	if (!text) return null;
	const ref = parseSpoolCode(text);
	if (ref) return ref.kind === 'spool' ? { spool_id: ref.id } : null;
	// A FiloQ app code (or an NFC tag link printed as QR): counted by its tag.
	const code = parseAppLink(text);
	if (code) return { tag_uid: code };
	// "#12" as printed on a label, or plain "12". Capped below eight digits: a tag UID is
	// at least four bytes, and one that happens to be all digits is a UID, not an id.
	const id = /^#?(\d{1,7})$/.exec(text);
	if (id) return { spool_id: Number(id[1]) };
	// Anything else that looks like a tag UID: hex, optionally separated.
	if (/^[0-9a-f]{2}([:\-_ ]?[0-9a-f]{2}){2,}$/i.test(text)) return { tag_uid: text };
	return null;
}

/**
 * Remembers what was just counted, so a camera that sees the same code twenty times a
 * second, or a reader that re-reads a tag lying on it, counts it once.
 */
export class RecentScans {
	#seen = new Map<string, number>();
	constructor(private readonly windowMs = 4000) {}

	/** True the first time a key is seen within the window. */
	fresh(key: string, now = Date.now()): boolean {
		for (const [k, at] of this.#seen) if (now - at > this.windowMs) this.#seen.delete(k);
		if (this.#seen.has(key)) return false;
		this.#seen.set(key, now);
		return true;
	}
}
