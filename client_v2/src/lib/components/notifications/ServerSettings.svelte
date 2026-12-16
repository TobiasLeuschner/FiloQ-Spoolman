<script lang="ts">
	// Server-wide notification settings, for administrators. They live in the ordinary
	// settings table, which is readable by every client: nothing secret goes here.
	import Card from '../Card.svelte';
	import Button from '../Button.svelte';
	import Toggle from '../Toggle.svelte';
	import * as api from '$lib/api/notifications';
	import { getSettings, parseSetting, setSetting } from '$lib/api/settings';
	import { toasts } from '$lib/stores/toasts.svelte';
	import { eventLabel } from './labels';
	import * as m from '$lib/paraglide/messages';

	let events = $state<api.EventInfo[]>([]);
	let switches = $state<Record<string, boolean>>({});
	let language = $state('en');
	let timeZone = $state('UTC');
	let retention = $state(90);
	let lowThreshold = $state(100);
	let tolerance = $state(20);
	let drying = $state<{ material: string; weeks: number }[]>([]);
	let loaded = $state(false);
	let evaluating = $state(false);

	const zones: string[] = (() => {
		try {
			return (Intl as unknown as { supportedValuesOf(k: string): string[] }).supportedValuesOf('timeZone');
		} catch {
			return [];
		}
	})();

	// The zones grouped by region ("Europe/Berlin" under Europe, shown as "Berlin"), so
	// the list of some four hundred stays findable. UTC sits on its own at the top, and a
	// saved zone this browser does not know is kept as an option rather than dropped.
	const zoneGroups = $derived.by(() => {
		const known = new Set(zones);
		const list = timeZone && timeZone !== 'UTC' && !known.has(timeZone) ? [...zones, timeZone] : zones;
		const groups: Record<string, { value: string; label: string }[]> = {};
		for (const zone of list) {
			if (zone === 'UTC') continue;
			const slash = zone.indexOf('/');
			const region = slash > 0 ? zone.slice(0, slash) : zone;
			const label = (slash > 0 ? zone.slice(slash + 1) : zone).replaceAll('_', ' ').replaceAll('/', ' / ');
			(groups[region] ??= []).push({ value: zone, label });
		}
		return Object.entries(groups).sort(([a], [b]) => a.localeCompare(b));
	});

	$effect(() => {
		const ctl = new AbortController();
		Promise.all([getSettings(ctl.signal), api.events(ctl.signal)])
			.then(([s, ev]) => {
				events = ev.filter((e) => e.name !== 'test');
				switches = parseSetting<Record<string, boolean>>(s['notification_events'], {});
				language = parseSetting(s['notification_language'], 'en');
				timeZone = parseSetting(s['notification_time_zone'], 'UTC');
				retention = parseSetting(s['notification_retention_days'], 90);
				lowThreshold = parseSetting(s['low_spool_threshold'], 100);
				tolerance = parseSetting(s['weight_deviation_tolerance'], 20);
				const d = parseSetting<Record<string, number>>(s['drying_intervals'], {});
				drying = Object.entries(d).map(([material, weeks]) => ({ material, weeks }));
				loaded = true;
			})
			.catch(() => {});
		return () => ctl.abort();
	});

	async function save(key: string, value: unknown) {
		try {
			await setSetting(key, value);
			toasts.success(m['notifications.server.saved']());
		} catch (e) {
			toasts.error(m['notifications.saveFailed']({ error: e instanceof Error ? e.message : String(e) }));
		}
	}

	function setEvent(name: string, on: boolean) {
		const next = { ...switches };
		if (on) delete next[name];
		else next[name] = false;
		switches = next;
		void save('notification_events', next);
	}

	function saveDrying() {
		const out: Record<string, number> = {};
		for (const row of drying) {
			const key = row.material.trim();
			if (key && row.weeks > 0) out[key] = Number(row.weeks);
		}
		void save('drying_intervals', out);
	}

	async function runNow() {
		evaluating = true;
		try {
			const r = await api.evaluate();
			toasts.success(
				m['notifications.server.evaluated']({ created: r.created, resolved: r.resolved, active: r.active })
			);
		} catch (e) {
			toasts.error(m['notifications.saveFailed']({ error: e instanceof Error ? e.message : String(e) }));
		} finally {
			evaluating = false;
		}
	}
</script>

{#if !loaded}
	<p class="desc">{m['notifications.loading']()}</p>
{:else}
	<p class="desc">{m['notifications.server.desc']()}</p>
	<Card divided>
		{#each events as e (e.name)}
			<div class="row">
				<span>{eventLabel(e.name)}</span>
				<Toggle
					checked={switches[e.name] !== false}
					ariaLabel={eventLabel(e.name)}
					onchange={(on) => setEvent(e.name, on)}
				/>
			</div>
		{/each}
	</Card>

	<h3>{m['notifications.server.general']()}</h3>
	<div class="grid">
		<label class="field">
			<span class="field-label">{m['notifications.server.language']()}</span>
			<select class="ctl" bind:value={language} onchange={() => save('notification_language', language)}>
				<option value="en">English</option>
				<option value="de">Deutsch</option>
			</select>
		</label>
		<label class="field">
			<span class="field-label">{m['notifications.server.timeZone']()}</span>
			<select class="ctl" bind:value={timeZone} onchange={() => save('notification_time_zone', timeZone)}>
				<option value="UTC">UTC</option>
				{#each zoneGroups as [region, items] (region)}
					<optgroup label={region}>
						{#each items as z (z.value)}<option value={z.value}>{z.label}</option>{/each}
					</optgroup>
				{/each}
			</select>
		</label>
		<label class="field">
			<span class="field-label">{m['notifications.server.lowThreshold']()}</span>
			<input
				class="ctl"
				type="number"
				min="0"
				bind:value={lowThreshold}
				onchange={() => save('low_spool_threshold', Number(lowThreshold))}
			/>
		</label>
		<label class="field">
			<span class="field-label">{m['notifications.server.tolerance']()}</span>
			<input
				class="ctl"
				type="number"
				min="0"
				bind:value={tolerance}
				onchange={() => save('weight_deviation_tolerance', Number(tolerance))}
			/>
		</label>
		<label class="field">
			<span class="field-label">{m['notifications.server.retention']()}</span>
			<input
				class="ctl"
				type="number"
				min="1"
				bind:value={retention}
				onchange={() => save('notification_retention_days', Number(retention))}
			/>
		</label>
	</div>

	<h3>{m['notifications.server.drying']()}</h3>
	<p class="desc">{m['notifications.server.dryingDesc']()}</p>
	<div class="drying">
		{#each drying as row, i (i)}
			<div class="drow">
				<input
					class="ctl"
					aria-label={m['notifications.thresholds.material']()}
					bind:value={row.material}
					placeholder="PETG"
				/>
				<input
					class="ctl num"
					type="number"
					min="1"
					aria-label={m['notifications.server.weeks']()}
					bind:value={row.weeks}
				/>
				<span class="unit">{m['notifications.server.weeks']()}</span>
				<button class="link danger" onclick={() => (drying = drying.filter((_, j) => j !== i))}>
					{m['notifications.delete']()}
				</button>
			</div>
		{/each}
		<div class="drow">
			<Button variant="outline" onclick={() => (drying = [...drying, { material: '', weeks: 4 }])}>
				{m['notifications.server.addMaterial']()}
			</Button>
			<Button onclick={saveDrying}>{m['notifications.save']()}</Button>
		</div>
	</div>

	<h3>{m['notifications.server.check']()}</h3>
	<p class="desc">{m['notifications.server.checkDesc']()}</p>
	<Button variant="outline" disabled={evaluating} onclick={runNow}
		>{m['notifications.server.checkNow']()}</Button
	>
{/if}

<style>
	.desc {
		font-size: 12px;
		color: var(--text-dim);
		margin: 0 0 12px;
	}
	h3 {
		font-size: 13px;
		font-weight: 600;
		margin: 22px 0 8px;
	}
	.row {
		display: flex;
		justify-content: space-between;
		align-items: center;
		padding: 8px 16px;
		font-size: 13px;
	}
	.grid {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
		gap: 10px 14px;
		align-items: end;
	}
	.field {
		display: flex;
		flex-direction: column;
		gap: 3px;
	}
	.field-label {
		font-size: 11.5px;
		color: var(--text-dim);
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
	.ctl.num {
		width: 80px;
	}
	.drying {
		display: flex;
		flex-direction: column;
		gap: 8px;
	}
	.drow {
		display: flex;
		align-items: center;
		gap: 10px;
		flex-wrap: wrap;
	}
	.unit {
		font-size: 12px;
		color: var(--text-dim);
	}
	.link {
		all: unset;
		cursor: pointer;
		font-size: 12.5px;
		color: var(--accent-link);
	}
	.link.danger {
		color: var(--danger);
	}
</style>
