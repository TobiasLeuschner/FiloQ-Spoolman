<script lang="ts">
	// A period: an amount and a unit ({"amount": 30, "unit": "days"}). Empty means none.
	import { editor } from '$lib/workflows/context';
	import * as m from '$lib/paraglide/messages';

	interface Duration {
		amount: number | string | null;
		unit: string;
	}
	interface Props {
		value: Duration | null | undefined;
		label: string;
		disabled?: boolean;
		/** Whether "none" is allowed: then an empty amount clears the value. */
		optional?: boolean;
		onchange: (value: Duration | null) => void;
	}
	let { value, label, disabled = false, optional = true, onchange }: Props = $props();
	const ctx = editor();

	function amount(raw: string) {
		if (raw.trim() === '' && optional) {
			onchange(null);
			return;
		}
		const n = Number(raw.replace(',', '.'));
		onchange({ amount: Number.isFinite(n) ? n : raw, unit: value?.unit ?? 'days' });
	}
</script>

<div class="wf-row" role="group" aria-label={label}>
	<input
		class="wf-ctl amount"
		inputmode="decimal"
		aria-label={m['workflows.duration.amount']()}
		placeholder={optional ? m['workflows.duration.none']() : ''}
		{disabled}
		value={value?.amount ?? ''}
		oninput={(e) => amount(e.currentTarget.value)}
	/>
	<select
		class="wf-ctl"
		aria-label={m['workflows.duration.unit']()}
		{disabled}
		value={value?.unit ?? 'days'}
		onchange={(e) => onchange({ amount: value?.amount ?? 1, unit: e.currentTarget.value })}
	>
		{#each ctx.catalog.units as u (u.value)}<option value={u.value}>{u.label}</option>{/each}
	</select>
</div>

<style>
	.amount {
		width: 80px;
	}
</style>
