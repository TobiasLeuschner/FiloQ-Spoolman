<script lang="ts">
	// Assign sensors of one source to a location or a single spool. For Home Assistant the
	// entities are offered from the instance (typing one still works when it cannot be listed);
	// for HTTP a path and the JSON path of each value.
	import { untrack } from 'svelte';
	import Button from '../Button.svelte';
	import Combobox from '../Combobox.svelte';
	import * as api from '$lib/api/sensors';
	import { getLocationIds, type LocationRef } from '$lib/api/locations';
	import * as m from '$lib/paraglide/messages';

	interface Props {
		sources: api.Source[];
		binding?: api.Binding;
		onsave: (input: api.BindingInput) => Promise<void>;
		oncancel: () => void;
	}
	let { sources, binding, onsave, oncancel }: Props = $props();

	const initial = untrack(() => binding);
	let sourceId = $state<number>(initial?.source_id ?? untrack(() => sources[0]?.id) ?? 0);
	let target = $state<'location' | 'spool'>(initial?.spool_id != null ? 'spool' : 'location');
	let location = $state(initial?.location ?? '');
	let spoolId = $state<number | null>(initial?.spool_id ?? null);
	let humidity = $state<api.SensorRef>({
		entity: '',
		path: '',
		fahrenheit: false,
		...(initial?.humidity ?? {})
	});
	let temperature = $state<api.SensorRef>({
		entity: '',
		path: '',
		fahrenheit: false,
		...(initial?.temperature ?? {})
	});
	let ownLimit = $state(initial?.max_humidity != null);
	let maxHumidity = $state<number>(initial?.max_humidity ?? 40);
	let locations = $state<LocationRef[]>([]);
	let entities = $state<api.HaEntity[]>([]);
	let entitiesFailed = $state(false);
	let saving = $state(false);
	let error = $state('');

	let source = $derived(sources.find((s) => s.id === Number(sourceId)));
	let isHa = $derived(source?.kind === 'home_assistant');

	$effect(() => {
		const ctl = new AbortController();
		getLocationIds(ctl.signal)
			.then((l) => (locations = l.sort((a, b) => a.name.localeCompare(b.name))))
			.catch(() => {});
		return () => ctl.abort();
	});

	$effect(() => {
		const s = source;
		entities = [];
		entitiesFailed = false;
		if (!s || s.kind !== 'home_assistant') return;
		const ctl = new AbortController();
		api
			.entities(s.id, ctl.signal)
			.then((e) => (entities = e))
			.catch(() => {
				if (!ctl.signal.aborted) entitiesFailed = true;
			});
		return () => ctl.abort();
	});

	function ref(r: api.SensorRef): api.SensorRef | null {
		const entity = r.entity.trim();
		if (!entity) return null;
		return isHa
			? { entity }
			: { entity, path: (r.path ?? '').trim() || null, fahrenheit: Boolean(r.fahrenheit) };
	}

	async function submit(e: SubmitEvent) {
		e.preventDefault();
		error = '';
		const h = ref(humidity);
		const t = ref(temperature);
		if (!initial && target === 'location' && !location.trim()) {
			error = m['sensors.binding.needLocation']();
			return;
		}
		if (!h && !t) {
			error = m['sensors.binding.needOne']();
			return;
		}
		saving = true;
		try {
			await onsave({
				source_id: Number(sourceId),
				...(initial
					? {}
					: target === 'location'
						? { location: location.trim() }
						: { spool_id: spoolId === null ? null : Number(spoolId) }),
				humidity: h,
				temperature: t,
				max_humidity: ownLimit ? Number(maxHumidity) : null
			});
		} catch (err) {
			error = err instanceof Error ? err.message : String(err);
		} finally {
			saving = false;
		}
	}

	function options(metric: 'humidity' | 'temperature') {
		return entities.filter((e) => e.metric === metric);
	}

	let locationNames = $derived(locations.map((l) => l.name));
	let entityIds = $derived({
		humidity: options('humidity').map((e) => e.entity_id),
		temperature: options('temperature').map((e) => e.entity_id)
	});
	let entityById = $derived(new Map(entities.map((e) => [e.entity_id, e])));
	function describeEntity(id: string) {
		const e = entityById.get(id);
		if (!e) return undefined;
		return { title: e.name, badge: `${e.state}${e.unit ? ` ${e.unit}` : ''}` };
	}
</script>

<form class="form" onsubmit={submit}>
	<div class="grid">
		<label class="field">
			<span class="field-label">{m['sensors.binding.source']()}</span>
			<select class="ctl" bind:value={sourceId}>
				{#each sources as s (s.id)}<option value={s.id}>{s.name}</option>{/each}
			</select>
		</label>
		{#if initial}
			<div class="field">
				<span class="field-label">{m['sensors.binding.for']()}</span>
				<span class="fixed"
					>{initial.location ?? m['sensors.spoolTitle']({ id: String(initial.spool_id) })}</span
				>
			</div>
		{:else}
			<label class="field">
				<span class="field-label">{m['sensors.binding.for']()}</span>
				<select class="ctl" bind:value={target}>
					<option value="location">{m['sensors.binding.location']()}</option>
					<option value="spool">{m['sensors.binding.spool']()}</option>
				</select>
			</label>
			{#if target === 'location'}
				<label class="field">
					<span class="field-label">{m['sensors.binding.location']()}</span>
					<Combobox
						value={location}
						options={locationNames}
						oninput={(v) => (location = v)}
						placeholder={m['sensors.binding.locationPlaceholder']()}
						createLabel={(name) => m['sensors.binding.newLocation']({ name })}
						maxlength={64}
						required
						chevron
					/>
				</label>
			{:else}
				<label class="field">
					<span class="field-label">{m['sensors.binding.spoolId']()}</span>
					<input class="ctl" type="number" min="1" bind:value={spoolId} required />
				</label>
			{/if}
		{/if}
	</div>

	{#each [{ key: 'humidity', label: m['sensors.humidity'](), value: humidity }, { key: 'temperature', label: m['sensors.temperature'](), value: temperature }] as row (row.key)}
		<fieldset class="metric">
			<legend>{row.label}</legend>
			<div class="grid">
				<label class="field wide">
					<span class="field-label">{isHa ? m['sensors.binding.entity']() : m['sensors.binding.path']()}</span
					>
					{#if isHa}
						{@const ids = entityIds[row.key as 'humidity' | 'temperature']}
						<Combobox
							value={row.value.entity}
							options={ids}
							oninput={(v) => (row.value.entity = v)}
							placeholder={ids.length > 0
								? m['sensors.binding.entityPlaceholder']()
								: `sensor.box_${row.key}`}
							describe={describeEntity}
							chevron
						/>
					{:else}
						<input class="ctl" bind:value={row.value.entity} placeholder="/filoq/box" />
					{/if}
				</label>
				{#if !isHa}
					<label class="field">
						<span class="field-label">{m['sensors.binding.jsonPath']()}</span>
						<input class="ctl" bind:value={row.value.path} placeholder={`payload.${row.key}`} />
					</label>
					{#if row.key === 'temperature'}
						<label class="check">
							<input type="checkbox" bind:checked={row.value.fahrenheit} />
							{m['sensors.binding.fahrenheit']()}
						</label>
					{/if}
				{/if}
			</div>
		</fieldset>
	{/each}
	{#if isHa && entitiesFailed}
		<p class="hint">{m['sensors.binding.entitiesFailed']()}</p>
	{/if}

	<div class="limit">
		<label class="check">
			<input type="checkbox" bind:checked={ownLimit} />
			{m['sensors.binding.ownLimit']()}
		</label>
		{#if ownLimit}
			<input
				class="ctl num"
				type="number"
				min="0"
				max="100"
				step="1"
				bind:value={maxHumidity}
				aria-label={m['sensors.binding.ownLimit']()}
			/>
			<span class="hint">%</span>
		{/if}
	</div>

	{#if error}<p class="error" role="alert">{error}</p>{/if}
	<div class="buttons">
		<Button type="button" variant="ghost" onclick={oncancel}>{m['sensors.cancel']()}</Button>
		<Button type="submit" disabled={saving || !source}>{m['sensors.save']()}</Button>
	</div>
</form>

<style>
	.form {
		padding: 14px 16px;
	}
	.grid {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
		gap: 10px 14px;
		align-items: end;
	}
	.wide {
		grid-column: 1 / -1;
	}
	.field {
		display: flex;
		flex-direction: column;
		gap: 3px;
		min-width: 0;
	}
	.field-label,
	.hint {
		font-size: 11.5px;
		color: var(--text-dim);
	}
	.fixed {
		font-size: 13px;
		min-height: 40px;
		display: flex;
		align-items: center;
		overflow-wrap: anywhere;
	}
	.ctl {
		height: 40px;
		padding: 0 8px;
		border: 1px solid var(--border-input);
		border-radius: var(--radius-sm);
		background: var(--input-bg);
		color: var(--text);
		font: inherit;
		font-size: 12.5px;
		min-width: 0;
	}
	/* The shared Combobox, sized like the selects beside it. */
	.field :global(input.cbx) {
		height: 40px;
		margin-top: 0;
		padding: 0 8px;
		border: 1px solid var(--border-input);
		border-radius: var(--radius-sm);
		background: var(--input-bg);
		font-size: 12.5px;
	}
	.field :global(input.cbx.has-chevron) {
		padding-right: 32px;
	}
	.field :global(.cbx-wrap) {
		margin-top: 0;
	}
	.field :global(input.cbx:focus) {
		border-color: var(--accent);
	}
	.ctl.num {
		width: 80px;
	}
	.metric {
		border: 1px solid var(--border-soft);
		border-radius: var(--radius-sm);
		margin: 12px 0 0;
		padding: 8px 12px 12px;
	}
	legend {
		font-size: 12px;
		font-weight: 600;
		padding: 0 4px;
	}
	.check {
		display: flex;
		align-items: center;
		gap: 6px;
		font-size: 12.5px;
		min-height: 40px;
	}
	.limit {
		display: flex;
		align-items: center;
		gap: 10px;
		flex-wrap: wrap;
		margin-top: 10px;
	}
	.buttons {
		display: flex;
		justify-content: flex-end;
		gap: 8px;
		margin-top: 12px;
	}
	.error {
		font-size: 12px;
		color: var(--danger);
		margin: 10px 0 0;
		overflow-wrap: anywhere;
	}
	.hint {
		margin: 6px 0 0;
	}
</style>
