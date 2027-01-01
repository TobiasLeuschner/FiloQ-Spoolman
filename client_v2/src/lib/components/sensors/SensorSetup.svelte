<script lang="ts">
	// Setting the sensors up, for administrators: sources, assignments and the server settings.
	import Card from '../Card.svelte';
	import Button from '../Button.svelte';
	import ConfirmDialog from '../ConfirmDialog.svelte';
	import SourceForm from './SourceForm.svelte';
	import BindingForm from './BindingForm.svelte';
	import Plus from '@lucide/svelte/icons/plus';
	import * as api from '$lib/api/sensors';
	import { getSettings, parseSetting, setSetting } from '$lib/api/settings';
	import { formatDateTime } from '$lib/utils/datetime';
	import { toasts } from '$lib/stores/toasts.svelte';
	import * as m from '$lib/paraglide/messages';

	let sources = $state<api.Source[]>([]);
	let list = $state<api.Binding[]>([]);
	let loaded = $state(false);
	let failed = $state(false);
	let editingSource = $state<'new' | number | null>(null);
	let editingBinding = $state<'new' | number | null>(null);
	let deleting = $state<{ kind: 'source'; item: api.Source } | { kind: 'binding'; item: api.Binding } | null>(
		null
	);
	let busy = $state(false);
	let reading = $state(false);
	let testing = $state<number | null>(null);
	let interval = $state(5);
	let limit = $state(40);
	let historyDays = $state(90);

	async function load(signal?: AbortSignal) {
		const [s, b, settings] = await Promise.all([
			api.sources(signal),
			api.bindings(signal),
			getSettings(signal)
		]);
		sources = s;
		list = b;
		interval = parseSetting(settings['sensor_interval_minutes'], 5);
		limit = parseSetting(settings['sensor_humidity_limit'], 40);
		historyDays = parseSetting(settings['sensor_history_days'], 90);
		loaded = true;
	}

	$effect(() => {
		const ctl = new AbortController();
		load(ctl.signal).catch(() => {
			if (!ctl.signal.aborted) failed = true;
		});
		return () => ctl.abort();
	});

	function message(e: unknown): string {
		return e instanceof Error ? e.message : String(e);
	}

	async function saveSource(id: number | null, input: api.SourceInput) {
		if (id === null) await api.createSource(input);
		else await api.updateSource(id, input);
		editingSource = null;
		toasts.success(m['sensors.saved']());
		await load();
	}
	async function saveBinding(id: number | null, input: api.BindingInput) {
		if (id === null) await api.createBinding(input);
		else await api.updateBinding(id, input);
		editingBinding = null;
		toasts.success(m['sensors.saved']());
		await load();
	}
	async function confirmDelete() {
		if (!deleting) return;
		busy = true;
		try {
			if (deleting.kind === 'source') await api.deleteSource(deleting.item.id);
			else await api.deleteBinding(deleting.item.id);
			deleting = null;
			await load();
		} catch (e) {
			toasts.error(m['sensors.saveFailed']({ error: message(e) }));
		} finally {
			busy = false;
		}
	}
	async function test(s: api.Source) {
		testing = s.id;
		try {
			const r = await api.testSource(s.id);
			if (r.ok) toasts.success(m['sensors.source.testOkNamed']({ name: s.name }));
			else toasts.error(m['sensors.source.testFailed']({ error: r.error ?? '' }));
			await load();
		} catch (e) {
			toasts.error(m['sensors.source.testFailed']({ error: message(e) }));
		} finally {
			testing = null;
		}
	}
	async function readNow() {
		reading = true;
		try {
			const r = await api.readNow();
			list = r.bindings;
			toasts.success(m['sensors.readDone']({ spools: r.spools_written }));
		} catch (e) {
			toasts.error(m['sensors.saveFailed']({ error: message(e) }));
		} finally {
			reading = false;
		}
	}
	async function save(key: string, value: number) {
		try {
			await setSetting(key, value);
			toasts.success(m['sensors.saved']());
		} catch (e) {
			toasts.error(m['sensors.saveFailed']({ error: message(e) }));
		}
	}

	function kindLabel(kind: api.SourceKind): string {
		return kind === 'home_assistant' ? 'Home Assistant' : m['sensors.source.http']();
	}
	function refText(r: api.SensorRef | null | undefined): string {
		if (!r) return '—';
		return r.path ? `${r.entity} → ${r.path}` : r.entity;
	}
</script>

{#if failed}
	<p class="desc" role="alert">{m['sensors.loadFailed']()}</p>
{:else if !loaded}
	<p class="desc">{m['sensors.loading']()}</p>
{:else}
	<p class="desc">{m['sensors.setup.desc']()}</p>

	<div class="head">
		<h3>{m['sensors.sources']()}</h3>
		{#if editingSource !== 'new'}
			<Button variant="outline" onclick={() => (editingSource = 'new')}
				><Plus size={14} /> {m['sensors.source.add']()}</Button
			>
		{/if}
	</div>
	{#if editingSource === 'new'}
		<Card>
			<SourceForm onsave={(input) => saveSource(null, input)} oncancel={() => (editingSource = null)} />
		</Card>
	{/if}
	<Card divided>
		{#if sources.length === 0}
			<div class="row dim">{m['sensors.source.empty']()}</div>
		{/if}
		{#each sources as s (s.id)}
			{#if editingSource === s.id}
				<SourceForm
					source={s}
					onsave={(input) => saveSource(s.id, input)}
					oncancel={() => (editingSource = null)}
				/>
			{:else}
				<div class="row">
					<div class="info">
						<div class="name">{s.name} <span class="badge">{kindLabel(s.kind)}</span></div>
						<div class="sub">{s.url}</div>
						{#if !s.secrets_readable}
							<div class="warn" role="status">{m['sensors.source.secretsUnreadable']()}</div>
						{/if}
						{#if s.last_error && (!s.last_success || (s.last_error_at ?? '') > s.last_success)}
							<div class="warn">
								{m['sensors.source.lastError']({
									date: formatDateTime(s.last_error_at),
									error: s.last_error
								})}
							</div>
						{:else if s.last_success}
							<div class="sub">
								{m['sensors.source.lastSuccess']({ date: formatDateTime(s.last_success) })}
							</div>
						{/if}
					</div>
					<div class="actions">
						<button class="link" disabled={testing === s.id} onclick={() => test(s)}>
							{testing === s.id ? m['sensors.source.testing']() : m['sensors.source.test']()}
						</button>
						<button class="link" onclick={() => (editingSource = s.id)}>{m['sensors.edit']()}</button>
						<button class="link danger" onclick={() => (deleting = { kind: 'source', item: s })}
							>{m['sensors.remove']()}</button
						>
					</div>
				</div>
			{/if}
		{/each}
	</Card>

	<div class="head">
		<h3>{m['sensors.bindings']()}</h3>
		<div class="head-actions">
			<Button variant="ghost" onclick={readNow} disabled={reading || list.length === 0}>
				{reading ? m['sensors.reading']() : m['sensors.readNow']()}
			</Button>
			{#if editingBinding !== 'new' && sources.length > 0}
				<Button variant="outline" onclick={() => (editingBinding = 'new')}
					><Plus size={14} /> {m['sensors.binding.add']()}</Button
				>
			{/if}
		</div>
	</div>
	{#if editingBinding === 'new'}
		<Card>
			<BindingForm
				{sources}
				onsave={(input) => saveBinding(null, input)}
				oncancel={() => (editingBinding = null)}
			/>
		</Card>
	{/if}
	<Card divided>
		{#if list.length === 0}
			<div class="row dim">
				{sources.length === 0 ? m['sensors.binding.needSource']() : m['sensors.binding.empty']()}
			</div>
		{/if}
		{#each list as b (b.id)}
			{#if editingBinding === b.id}
				<BindingForm
					{sources}
					binding={b}
					onsave={(input) => saveBinding(b.id, input)}
					oncancel={() => (editingBinding = null)}
				/>
			{:else}
				<div class="row">
					<div class="info">
						<div class="name">
							{b.location ?? m['sensors.spoolTitle']({ id: String(b.spool_id) })}
							<span class="badge">{b.source_name ?? '?'}</span>
							{#if b.max_humidity != null}<span class="badge"
									>{m['sensors.limit']({ limit: `${b.max_humidity} %` })}</span
								>{/if}
						</div>
						<div class="sub">{m['sensors.humidity']()}: {refText(b.humidity)}</div>
						<div class="sub">{m['sensors.temperature']()}: {refText(b.temperature)}</div>
						{#if b.last_error}
							<div class="warn">{m['sensors.lastError']({ error: b.last_error })}</div>
						{/if}
					</div>
					<div class="actions">
						<button class="link" onclick={() => (editingBinding = b.id)}>{m['sensors.edit']()}</button>
						<button class="link danger" onclick={() => (deleting = { kind: 'binding', item: b })}
							>{m['sensors.remove']()}</button
						>
					</div>
				</div>
			{/if}
		{/each}
	</Card>

	<h3>{m['sensors.settings']()}</h3>
	<div class="grid">
		<label class="field">
			<span class="field-label">{m['sensors.settings.interval']()}</span>
			<input
				class="ctl"
				type="number"
				min="1"
				max="1440"
				bind:value={interval}
				onchange={() => save('sensor_interval_minutes', Number(interval))}
			/>
		</label>
		<label class="field">
			<span class="field-label">{m['sensors.settings.limit']()}</span>
			<input
				class="ctl"
				type="number"
				min="0"
				max="100"
				bind:value={limit}
				onchange={() => save('sensor_humidity_limit', Number(limit))}
			/>
		</label>
		<label class="field">
			<span class="field-label">{m['sensors.settings.history']()}</span>
			<input
				class="ctl"
				type="number"
				min="0"
				max="3650"
				bind:value={historyDays}
				onchange={() => save('sensor_history_days', Number(historyDays))}
			/>
		</label>
	</div>
{/if}

<ConfirmDialog
	open={deleting !== null}
	title={deleting?.kind === 'source' ? m['sensors.source.deleteTitle']() : m['sensors.binding.deleteTitle']()}
	lines={[
		deleting?.kind === 'source'
			? m['sensors.source.deleteBody']({ name: deleting.item.name })
			: m['sensors.binding.deleteBody']()
	]}
	confirmLabel={m['sensors.remove']()}
	onconfirm={confirmDelete}
	onclose={() => (deleting = null)}
	{busy}
/>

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
	.head {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 12px;
		flex-wrap: wrap;
	}
	.head {
		margin: 22px 0 8px;
	}
	.head h3 {
		margin: 0;
	}
	.head-actions {
		display: flex;
		gap: 8px;
		flex-wrap: wrap;
	}
	.row {
		display: flex;
		gap: 12px;
		padding: 12px 16px;
	}
	.dim {
		font-size: 13px;
		color: var(--text-muted);
	}
	.info {
		flex: 1;
		min-width: 0;
	}
	.name {
		font-size: 13.5px;
		font-weight: 600;
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
		align-items: center;
		overflow-wrap: anywhere;
	}
	.badge {
		font-size: 11px;
		font-weight: 400;
		border: 1px solid var(--border-soft);
		border-radius: var(--radius-sm);
		padding: 0 5px;
		color: var(--text-muted);
		white-space: nowrap;
	}
	.sub {
		font-size: 12px;
		color: var(--text-muted);
		margin-top: 2px;
		overflow-wrap: anywhere;
	}
	.warn {
		font-size: 12px;
		color: var(--danger);
		margin-top: 2px;
		overflow-wrap: anywhere;
	}
	.actions {
		flex: none;
		display: flex;
		gap: 14px;
		align-items: flex-start;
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
	.link:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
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
	@media (max-width: 640px) {
		.row {
			flex-wrap: wrap;
		}
	}
</style>
