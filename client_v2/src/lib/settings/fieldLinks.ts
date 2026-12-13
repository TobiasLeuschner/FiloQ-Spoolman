import { FieldType, type EntityType, type FieldDef } from '$lib/api/fields';

// Linked extra fields (the `extra_field_links` server setting): the server copies a
// write to one field to the other, both ways or only one. The rules here only decide
// what to offer; the server checks them again, see spoolman/extra_field_links.py.

export type LinkDirection = 'both' | 'a_to_b' | 'b_to_a';

export interface FieldLink {
	a: string;
	b: string;
	direction: LinkDirection;
}

export type FieldLinks = Partial<Record<EntityType, FieldLink[]>>;

const MIXABLE = new Set<FieldType>([FieldType.text, FieldType.datetime, FieldType.boolean]);

/** Whether the server can copy values between two fields. */
export function canLink(a: FieldDef, b: FieldDef): boolean {
	if (a.key === b.key) return false;
	if (MIXABLE.has(a.field_type) && MIXABLE.has(b.field_type)) return true;
	return (
		a.field_type === b.field_type &&
		!!a.multi_choice === !!b.multi_choice &&
		(a.unit ?? null) === (b.unit ?? null)
	);
}

/** Whether a link is between these two fields, whichever way round. */
export function connects(link: FieldLink, a: string, b: string): boolean {
	return (link.a === a && link.b === b) || (link.a === b && link.b === a);
}

/** The links whose fields both still exist. */
export function knownLinks(links: FieldLink[], defs: FieldDef[]): FieldLink[] {
	const keys = new Set(defs.map((f) => f.key));
	return links.filter((l) => keys.has(l.a) && keys.has(l.b));
}
