import { describe, expect, it } from 'vitest';
import { FieldType, type FieldDef } from '$lib/api/fields';
import { canLink, connects, knownLinks, type FieldLink } from './fieldLinks';

const def = (key: string, field_type: FieldType, more: Partial<FieldDef> = {}): FieldDef => ({
	key,
	name: key,
	order: 0,
	entity_type: 'spool',
	field_type,
	...more
});

describe('canLink', () => {
	it('mixes text, datetime and boolean', () => {
		expect(canLink(def('a', FieldType.text), def('b', FieldType.datetime))).toBe(true);
		expect(canLink(def('a', FieldType.datetime), def('b', FieldType.boolean))).toBe(true);
	});
	it('keeps other types, and units, apart', () => {
		expect(canLink(def('a', FieldType.text), def('b', FieldType.integer))).toBe(false);
		expect(canLink(def('a', FieldType.float, { unit: 'g' }), def('b', FieldType.float, { unit: 'kg' }))).toBe(
			false
		);
	});
	it('treats a missing unit as null', () => {
		expect(canLink(def('a', FieldType.float, { unit: null }), def('b', FieldType.float))).toBe(true);
	});
	it('refuses a field with itself', () => {
		expect(canLink(def('a', FieldType.text), def('a', FieldType.text))).toBe(false);
	});
});

describe('links', () => {
	const link: FieldLink = { a: 'a', b: 'b', direction: 'a_to_b' };
	it('are found whichever way round', () => {
		expect(connects(link, 'a', 'b')).toBe(true);
		expect(connects(link, 'b', 'a')).toBe(true);
		expect(connects(link, 'a', 'c')).toBe(false);
	});
	it('are dropped when a field is gone', () => {
		const a = def('a', FieldType.text);
		expect(knownLinks([link], [a])).toEqual([]);
		expect(knownLinks([link], [a, def('b', FieldType.text)])).toEqual([link]);
	});
});
