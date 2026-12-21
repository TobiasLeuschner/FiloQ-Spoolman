import { describe, it, expect } from 'vitest';
import { resolveTemplate, type LabelBinding } from './template';

const binding = (nozzleTemp: number, bedTemp: number) =>
	({ spool: { id: 7 }, filament: { id: 3, nozzleTemp, bedTemp } }) as unknown as LabelBinding;

describe('print temperatures on labels', () => {
	const template = '{Nozzle {filament.nozzleTemp} °C}|{Bed {filament.bedTemp} °C}';

	it('prints set temperatures', () => {
		expect(resolveTemplate(template, binding(215, 60))).toBe('Nozzle 215 °C|Bed 60 °C');
	});

	it('leaves an unset temperature (stored as 0) out instead of printing 0 °C', () => {
		expect(resolveTemplate(template, binding(0, 60))).toBe('|Bed 60 °C');
		expect(resolveTemplate(template, binding(215, 0))).toBe('Nozzle 215 °C|');
		expect(resolveTemplate('{filament.nozzleTemp}', binding(0, 0))).toBe('?');
	});
});
