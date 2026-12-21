import QRCode from 'qrcode';
import type { QrElement, LabelKind } from './types';
import { resolveTemplate, type LabelBinding } from './template';
import { APP_LINK_PLACEHOLDER, appLinkUrl, spoolQrCode } from './appLink';

// QR content + geometry. The QR encodes a link back to the label's subject — a
// spool for spool labels, a filament for filament labels. The first two forms are
// understood by Spoolman's scanner ($lib/utils/spoolCode.ts):
//   scheme → WEB+SPOOLMAN:S-<id> / F-<id> / L-<id>     (compact custom URI)
//   url    → <base_url>/spool/show/<id>, /filament/show/<id> or /location/show/<id>
//            (opens in a browser)
// A location's id is its stable number from /location-id, not its name, so a
// label survives the location being renamed.
//   app    → https://filoq.de/t/<code>: the spool's own code, opens the FiloQ
//            phone app ($lib/labels/appLink). Spool labels only.
//   custom → the element's urlTemplate                 (user-supplied, {id} and
//            label fields like {filament.id} substituted)
// A custom target is meant for a third-party app or host and won't scan back
// into Spoolman.

export interface QrContext {
	baseUrl: string;
	/** Whether the {id} refers to a spool, filament or location. Defaults to `spool`. */
	kind?: LabelKind;
}

/** Build the string encoded in a QR element for a given subject id. */
export function qrContent(
	el: QrElement,
	id: number | string,
	ctx: QrContext,
	binding?: LabelBinding
): string {
	if (el.encoding === 'app') {
		// The code comes from the spool's tags, linked before printing. Without one
		// (a filament or location label, or linking failed) the compact form,
		// which the scanners still read.
		const code = (ctx.kind ?? 'spool') === 'spool' ? spoolQrCode(binding?.spool?.tags ?? []) : undefined;
		if (code) return appLinkUrl(code);
		return `WEB+SPOOLMAN:${schemePrefix(ctx)}-${id}`;
	}
	const content = qrTemplate(el, ctx).replace('{id}', String(id));
	// A custom target can also reference label fields, e.g. a spool label whose QR
	// opens the filament page via {filament.id} (#1152).
	return el.encoding === 'custom' && binding ? resolveTemplate(content, binding) : content;
}

/**
 * The same string as {@link qrContent}, but with a literal `{id}` where the
 * subject id goes — used for the encoding preview in the element inspector.
 */
export function qrTemplate(el: QrElement, ctx: QrContext): string {
	if (el.encoding === 'custom') {
		return el.urlTemplate ?? '';
	}
	if (el.encoding === 'url') {
		return `${webRoot(ctx)}/${showPath(ctx)}/show/{id}`;
	}
	if (el.encoding === 'app' && (ctx.kind ?? 'spool') === 'spool') {
		// No `{id}` in it: a placeholder of the real code's length, so the preview
		// has the density that prints.
		return APP_LINK_PLACEHOLDER;
	}
	return `WEB+SPOOLMAN:${schemePrefix(ctx)}-{id}`;
}

/** The URL that the `url` encoding would produce, with a literal `{id}`. Used as
 * the starting point when the user switches an element to a custom template. */
export function defaultUrlTemplate(ctx: QrContext): string {
	return `${webRoot(ctx)}/${showPath(ctx)}/show/{id}`;
}

function webRoot(ctx: QrContext): string {
	const root = ctx.baseUrl || (typeof window !== 'undefined' ? window.location.origin : '');
	return root.replace(/\/$/, '');
}
/** Route segment for the browser link: `spool`, `filament` or `location`. */
function showPath(ctx: QrContext): LabelKind {
	return ctx.kind ?? 'spool';
}
/** Compact-scheme entity prefix: `S` for spools, `F` for filaments, `L` for locations. */
function schemePrefix(ctx: QrContext): 'S' | 'F' | 'L' {
	if (ctx.kind === 'location') return 'L';
	return ctx.kind === 'filament' ? 'F' : 'S';
}

/** A square boolean module grid for the given text. */
export function qrModules(
	text: string,
	ec: QrElement['ec']
): { count: number; dark: (r: number, c: number) => boolean } {
	const qr = QRCode.create(text || ' ', { errorCorrectionLevel: ec });
	const count = qr.modules.size;
	const data = qr.modules.data;
	return {
		count,
		dark: (r, c) => data[r * count + c] === 1
	};
}

/**
 * SVG path `data` (in mm) for the dark modules of a QR code that fits in a
 * `sizeMm × sizeMm` box. Rendered as a single Konva.Path so it stays crisp at
 * any export DPI. Returns an empty string if the text can't be encoded.
 */
export function qrPathData(text: string, ec: QrElement['ec'], sizeMm: number): string {
	let grid: { count: number; dark: (r: number, c: number) => boolean };
	try {
		grid = qrModules(text, ec);
	} catch {
		return '';
	}
	const m = sizeMm / grid.count;
	let d = '';
	for (let r = 0; r < grid.count; r++) {
		for (let c = 0; c < grid.count; c++) {
			if (grid.dark(r, c)) {
				const x = c * m;
				const y = r * m;
				d += `M${x} ${y}h${m}v${m}h${-m}z`;
			}
		}
	}
	return d;
}
