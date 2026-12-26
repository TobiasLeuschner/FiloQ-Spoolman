import { labelKind, type LabelDesign } from './types';
import type { LabelBinding } from './template';
import { ensureQrCodes, QR_TAG_FORMAT, spoolQrCode } from './appLink';
import { printLabels } from './print';
import { linkTag } from '$lib/api/tags';
import { inventory } from '$lib/stores/inventory.svelte';
import { settings } from '$lib/stores/settings.svelte';
import { toasts } from '$lib/stores/toasts.svelte';
import type { Spool, Tag } from '$lib/types';
import * as m from '$lib/paraglide/messages';

/** What a spool label binds to: the spool, its filament and that filament's maker. */
export function spoolBinding(s: Spool): LabelBinding {
	const filament = inventory.filamentById(s.filamentId);
	const vendor = filament ? inventory.vendorById(filament.vendorId) : undefined;
	return { spool: s, filament, vendor };
}

/**
 * The bindings to print or save for these spools. A spool design whose QR code
 * opens the FiloQ app first gives each spool without one its own code (linked
 * as a tag), so the labels carry it; a spool that can't get one keeps the
 * default code. `linked` remembers codes linked earlier in the same session:
 * the inventory learns about a new tag through live sync a moment later, so a
 * second print right after doesn't link another one.
 */
export async function spoolOutputBindings(
	design: LabelDesign,
	spools: Spool[],
	linked: Map<number, Tag> = new Map()
): Promise<LabelBinding[]> {
	const wantsCodes = design.elements.some((e) => e.type === 'qr' && e.encoding === 'app');
	if (!wantsCodes) return spools.map(spoolBinding);
	const known = spools.map((s) => {
		const code = linked.get(s.id);
		return code && !spoolQrCode(s.tags) ? { ...s, tags: [...s.tags, code] } : s;
	});
	const { spools: withCodes, failed } = await ensureQrCodes(known, async (id, code) => {
		const tag = await linkTag({ kind: 'spool', id }, code, QR_TAG_FORMAT);
		linked.set(id, tag);
		return tag;
	});
	if (failed > 0) toasts.error(m['labels.appCodesFailed']({ count: failed }));
	return withCodes.map(spoolBinding);
}

/**
 * The design "print a label for these spools" uses without asking: the chosen
 * default design when it is a spool design; otherwise the first stored design,
 * which is also the one the labels page opens on without a default, when it is
 * a spool design; otherwise the first spool design there is.
 */
export function defaultSpoolDesign(
	designs: LabelDesign[],
	defaultId: string | null = null
): LabelDesign | null {
	const chosen = designs.find((d) => d.id === defaultId);
	if (chosen && labelKind(chosen) === 'spool') return chosen;
	if (designs.length > 0 && labelKind(designs[0]) === 'spool') return designs[0];
	return designs.find((d) => labelKind(d) === 'spool') ?? null;
}

/** Open the print dialog for these spools' labels with the design's own print layout. */
export async function printSpoolLabels(design: LabelDesign, spools: Spool[]): Promise<void> {
	if (spools.length === 0) return;
	const bindings = await spoolOutputBindings(design, spools);
	await printLabels({ design, bindings, layout: design.layout, baseUrl: settings.baseUrl });
}
