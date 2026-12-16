<script lang="ts">
	// Delivery channels, for administrators: where notifications go besides the inbox.
	import Card from '../Card.svelte';
	import Button from '../Button.svelte';
	import ConfirmDialog from '../ConfirmDialog.svelte';
	import ChannelForm from './ChannelForm.svelte';
	import Plus from '@lucide/svelte/icons/plus';
	import * as api from '$lib/api/notifications';
	import { formatDateTime } from '$lib/utils/datetime';
	import { toasts } from '$lib/stores/toasts.svelte';
	import { eventLabel, providerLabel } from './labels';
	import * as m from '$lib/paraglide/messages';

	let list = $state<api.Channel[]>([]);
	let providers = $state<api.Provider[]>([]);
	let events = $state<api.EventInfo[]>([]);
	let loaded = $state(false);
	let failed = $state(false);
	/** 'new', a channel id being edited, or null. */
	let editing = $state<'new' | number | null>(null);
	let deleting = $state<api.Channel | null>(null);
	let busy = $state(false);
	let testing = $state<number | null>(null);

	async function load(signal?: AbortSignal) {
		const [c, p, e] = await Promise.all([api.channels(signal), api.providers(signal), api.events(signal)]);
		list = c;
		providers = p;
		events = e.filter((x) => x.name !== 'test');
		loaded = true;
	}

	$effect(() => {
		const ctl = new AbortController();
		load(ctl.signal).catch(() => {
			if (!ctl.signal.aborted) failed = true;
		});
		return () => ctl.abort();
	});

	async function create(input: api.ChannelInput) {
		await api.createChannel(input);
		editing = null;
		toasts.success(m['notifications.channels.saved']());
		await load();
	}
	async function update(id: number, input: api.ChannelInput) {
		await api.updateChannel(id, input);
		editing = null;
		toasts.success(m['notifications.channels.saved']());
		await load();
	}
	async function confirmDelete() {
		if (!deleting) return;
		busy = true;
		try {
			await api.deleteChannel(deleting.id);
			deleting = null;
			await load();
		} catch (e) {
			toasts.error(m['notifications.saveFailed']({ error: e instanceof Error ? e.message : String(e) }));
		} finally {
			busy = false;
		}
	}
	async function test(c: api.Channel) {
		testing = c.id;
		try {
			const res = await api.testChannel(c.id);
			if (res.ok) toasts.success(m['notifications.channels.testOk']({ name: c.name }));
			else toasts.error(m['notifications.channels.testFailed']({ error: res.error ?? '' }));
			await load();
		} catch (e) {
			toasts.error(
				m['notifications.channels.testFailed']({ error: e instanceof Error ? e.message : String(e) })
			);
		} finally {
			testing = null;
		}
	}
</script>

<div class="head">
	<p class="desc">{m['notifications.channels.desc']()}</p>
	{#if editing !== 'new'}
		<Button onclick={() => (editing = 'new')}><Plus size={14} /> {m['notifications.channels.add']()}</Button>
	{/if}
</div>

{#if editing === 'new'}
	<Card>
		<ChannelForm {providers} {events} onsave={create} oncancel={() => (editing = null)} />
	</Card>
{/if}

<Card divided>
	{#if failed}
		<div class="row dim" role="alert">{m['notifications.loadFailed']()}</div>
	{:else if !loaded}
		<div class="row dim">{m['notifications.loading']()}</div>
	{:else if list.length === 0}
		<div class="row dim">{m['notifications.channels.empty']()}</div>
	{:else}
		{#each list as c (c.id)}
			{#if editing === c.id}
				<ChannelForm
					{providers}
					{events}
					channel={c}
					onsave={(input) => update(c.id, input)}
					oncancel={() => (editing = null)}
				/>
			{:else}
				<div class="row">
					<div class="info">
						<div class="name">
							{c.name}
							<span class="badge">{providerLabel(c.provider)}</span>
							{#if !c.enabled}<span class="badge">{m['notifications.channels.disabled']()}</span>{/if}
							{#if c.mode === 'digest'}<span class="badge"
									>{m['notifications.channels.digestAt']({ hour: c.digest_hour })}</span
								>{/if}
						</div>
						<div class="sub">
							{c.events == null
								? m['notifications.channels.allEvents']()
								: c.events.map(eventLabel).join(', ') || '—'}
						</div>
						{#if !c.secrets_readable}
							<div class="warn" role="status">{m['notifications.channels.secretsUnreadable']()}</div>
						{/if}
						{#if c.last_error}
							<div class="warn">
								{m['notifications.channels.lastError']({
									date: formatDateTime(c.last_error_at),
									error: c.last_error
								})}
							</div>
						{:else if c.last_success}
							<div class="sub">
								{m['notifications.channels.lastSuccess']({ date: formatDateTime(c.last_success) })}
							</div>
						{/if}
					</div>
					<div class="actions">
						<button class="link" disabled={testing === c.id} onclick={() => test(c)}>
							{testing === c.id ? m['notifications.channels.testing']() : m['notifications.channels.test']()}
						</button>
						<button class="link" onclick={() => (editing = c.id)}>{m['notifications.channels.edit']()}</button
						>
						<button class="link danger" onclick={() => (deleting = c)}>{m['notifications.delete']()}</button>
					</div>
				</div>
			{/if}
		{/each}
	{/if}
</Card>

<ConfirmDialog
	open={deleting !== null}
	title={m['notifications.channels.deleteTitle']()}
	lines={[m['notifications.channels.deleteBody']({ name: deleting?.name ?? '' })]}
	confirmLabel={m['notifications.delete']()}
	onconfirm={confirmDelete}
	onclose={() => (deleting = null)}
	{busy}
/>

<style>
	.head {
		display: flex;
		align-items: flex-start;
		justify-content: space-between;
		gap: 12px;
		margin-bottom: 12px;
	}
	.desc {
		font-size: 12px;
		color: var(--text-dim);
		margin: 0;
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
	}
	.badge {
		font-size: 11px;
		font-weight: 400;
		border: 1px solid var(--border-soft);
		border-radius: var(--radius-sm);
		padding: 0 5px;
		color: var(--text-muted);
	}
	.sub {
		font-size: 12px;
		color: var(--text-muted);
		margin-top: 2px;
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
	@media (max-width: 640px) {
		.row {
			flex-wrap: wrap;
		}
	}
</style>
