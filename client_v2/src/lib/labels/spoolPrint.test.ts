import { describe, expect, it } from 'vitest';
import { newDesign, type LabelDesign, type LabelKind } from './types';
import { defaultSpoolDesign } from './spoolPrint';

function design(id: string, kind: LabelKind): LabelDesign {
	return { ...newDesign(id), kind };
}

describe('defaultSpoolDesign', () => {
	const designs = [design('loc', 'location'), design('s1', 'spool'), design('s2', 'spool')];

	it('uses the chosen default when it is a spool design', () => {
		expect(defaultSpoolDesign(designs, 's2')?.id).toBe('s2');
	});

	it('falls back to the first spool design for a default of another kind or none', () => {
		expect(defaultSpoolDesign(designs, 'loc')?.id).toBe('s1');
		expect(defaultSpoolDesign(designs, null)?.id).toBe('s1');
		expect(defaultSpoolDesign(designs, 'gone')?.id).toBe('s1');
	});

	it('finds nothing without a spool design', () => {
		expect(defaultSpoolDesign([design('loc', 'location')], null)).toBeNull();
		expect(defaultSpoolDesign([], null)).toBeNull();
	});
});
