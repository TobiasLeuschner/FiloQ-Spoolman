<script lang="ts">
	// What a "Set field" step writes: now, today, the event's time, a fixed value, another
	// field, a formula, or nothing; dates optionally moved by a period ("+ 6 months").
	import TemplateInput from './TemplateInput.svelte';
	import DurationInput from './DurationInput.svelte';
	import type { FieldInfo } from '$lib/api/workflows';
	import * as m from '$lib/paraglide/messages';

	interface Spec {
		mode?: string;
		value?: unknown;
		path?: string;
		expression?: string;
		offset?: { amount: number | string | null; unit: string } | null;
	}
	interface Props {
		value: Spec | null | undefined;
		field: FieldInfo | undefined;
		stepId: string;
		disabled?: boolean;
		onchange: (value: Spec) => void;
	}
	let { value, field, stepId, disabled = false, onchange }: Props = $props();

	let spec = $derived<Spec>(value ?? { mode: 'fixed' });
	let isDate = $derived(field?.type === 'datetime');
	let modes = $derived([
		...(isDate || !field
			? [
					{ id: 'now', label: m['workflows.value.now']() },
					{ id: 'today', label: m['workflows.value.today']() },
					{ id: 'event_time', label: m['workflows.value.eventTime']() }
				]
			: []),
		{ id: 'fixed', label: m['workflows.value.fixed']() },
		{ id: 'copy', label: m['workflows.value.copy']() },
		{ id: 'expression', label: m['workflows.value.expression']() },
		{ id: 'clear', label: m['workflows.value.clear']() }
	]);
	let mode = $derived(spec.mode ?? 'fixed');
	let canOffset = $derived(isDate && ['now', 'today', 'event_time', 'copy', 'fixed'].includes(mode));

	function patch(p: Partial<Spec>) {
		onchange({ ...spec, ...p });
	}

	function toLocalInput(v: unknown): string {
		if (typeof v !== 'string' || !v) return '';
		const d = new Date(v);
		if (Number.isNaN(d.getTime())) return '';
		const pad = (n: number) => String(n).padStart(2, '0');
		return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
	}
	function fromLocalInput(v: string): string | null {
		if (!v) return null;
		const d = new Date(v);
		return Number.isNaN(d.getTime()) ? null : d.toISOString().replace(/\.\d{3}Z$/, 'Z');
	}
</script>

<div class="value">
	<select
		class="wf-ctl"
		aria-label={m['workflows.value.mode']()}
		{disabled}
		value={mode}
		onchange={(e) => patch({ mode: e.currentTarget.value })}
	>
		{#each modes as o (o.id)}<option value={o.id}>{o.label}</option>{/each}
	</select>

	{#if mode === 'fixed'}
		{#if field?.type === 'boolean'}
			<select
				class="wf-ctl"
				aria-label={m['workflows.value.fixed']()}
				{disabled}
				value={spec.value === true ? 'true' : spec.value === false ? 'false' : ''}
				onchange={(e) => patch({ value: e.currentTarget.value === 'true' })}
			>
				<option value="true">{m['workflows.yes']()}</option>
				<option value="false">{m['workflows.no']()}</option>
			</select>
		{:else if field?.choices?.length}
			<select
				class="wf-ctl"
				aria-label={m['workflows.value.fixed']()}
				{disabled}
				value={String(spec.value ?? '')}
				onchange={(e) => patch({ value: e.currentTarget.value })}
			>
				<option value=""></option>
				{#each field.choices as c (c)}<option value={c}>{c}</option>{/each}
			</select>
		{:else if isDate}
			<input
				class="wf-ctl"
				type="datetime-local"
				aria-label={m['workflows.value.fixed']()}
				{disabled}
				value={toLocalInput(spec.value)}
				onchange={(e) => patch({ value: fromLocalInput(e.currentTarget.value) })}
			/>
		{:else}
			<TemplateInput
				value={spec.value == null ? '' : String(spec.value)}
				{stepId}
				{disabled}
				label={m['workflows.value.fixed']()}
				onchange={(v) => {
					const numeric = field && (field.type === 'number' || field.type === 'integer');
					const n = Number(v.replace(',', '.'));
					patch({ value: numeric && v.trim() !== '' && !v.includes('{{') && Number.isFinite(n) ? n : v });
				}}
			/>
		{/if}
	{:else if mode === 'copy'}
		<TemplateInput
			value={spec.path ?? ''}
			mode="expression"
			{stepId}
			{disabled}
			label={m['workflows.value.copy']()}
			placeholder="spool.extra.opened_at"
			onchange={(v) => patch({ path: v })}
		/>
	{:else if mode === 'expression'}
		<TemplateInput
			value={spec.expression ?? ''}
			mode="expression"
			{stepId}
			{disabled}
			label={m['workflows.value.expression']()}
			placeholder="spool.remaining_weight / 2"
			onchange={(v) => patch({ expression: v })}
		/>
	{/if}

	{#if canOffset}
		<div class="offset">
			<span class="wf-label">{m['workflows.value.offset']()}</span>
			<DurationInput
				value={spec.offset}
				label={m['workflows.value.offset']()}
				{disabled}
				onchange={(v) => patch({ offset: v })}
			/>
		</div>
	{/if}
</div>

<style>
	.value {
		display: flex;
		flex-direction: column;
		gap: 6px;
	}
	.offset {
		display: flex;
		flex-direction: column;
		gap: 3px;
	}
</style>
