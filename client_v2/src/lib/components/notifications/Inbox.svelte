<script lang="ts">
	/* eslint-disable svelte/no-navigation-without-resolve --
	   Entity links come from libraryHref(), which already resolves the base path. */
	import Card from '../Card.svelte';
	import Pagination from '../Pagination.svelte';
	import Button from '../Button.svelte';
	import Checkbox from '../Checkbox.svelte';
	import CircleAlert from '@lucide/svelte/icons/circle-alert';
	import TriangleAlert from '@lucide/svelte/icons/triangle-alert';
	import Info from '@lucide/svelte/icons/info';
	import * as api from '$lib/api/notifications';
	import { isAbortError } from '$lib/api/http';
	import { formatDateTime } from '$lib/utils/datetime';
	import { auth } from '$lib/stores/auth.svelte';
	import { toasts } from '$lib/stores/toasts.svelte';
	import { notifications } from '$lib/stores/notifications.svelte';
	import { libraryHref } from '$lib/library/params';
	import { deliveryLabel, eventLabel, severityLabel } from './labels';
	import * as m from '$lib/paraglide/messages';

	let unreadOnly = $state(false);
	let activeOnly = $state(false);
	let severity = $state('');
	let eventType = $state('');
	let page = $state(1);
	let pageSize = $state(20);
	let items = $state<api.Notification[]>([]);
	let total = $state(0);
	let loading = $state(true);
	let failed = $state(false);
	let reload = $state(0);
	let eventNames = $state<string[]>([]);
	let expanded = $state<number | null>(null);

	$effect(() => {
		const ctl = new AbortController();
		api
			.events(ctl.signal)
			.then((list) => (eventNames = list.map((e) => e.name)))
			.catch(() => {});
		return () => ctl.abort();
	});

	$effect(() => {
		void reload;
		const filter = {
			unread_only: unreadOnly,
			active_only: activeOnly,
			severity,
			event_type: eventType,
			include_deliveries: auth.isAdmin || !auth.enabled
		};
		const offset = (page - 1) * pageSize;
		const limit = pageSize;
		const ctl = new AbortController();
		loading = true;
		failed = false;
		api
			.list(filter, limit, offset, ctl.signal)
			.then((res) => {
				items = res.items;
				total = res.total;
				loading = false;
			})
			.catch((e) => {
				if (isAbortError(e, ctl.signal)) return;
				failed = true;
				loading = false;
			});
		return () => ctl.abort();
	});

	async function act(fn: () => Promise<unknown>) {
		try {
			await fn();
			reload++;
			void notifications.refresh();
		} catch (e) {
			toasts.error(m['notifications.actionFailed']({ error: e instanceof Error ? e.message : String(e) }));
		}
	}

	function toggleRead(n: api.Notification) {
		void act(() => (n.read ? api.markUnread(n.id) : api.markRead(n.id)));
	}

	function open(n: api.Notification) {
		expanded = expanded === n.id ? null : n.id;
		if (!n.read) void act(() => api.markRead(n.id));
	}

	function entityHref(n: api.Notification): string | null {
		if (n.entity_id == null) return null;
		if (n.entity_type === 'spool') return libraryHref('spool', String(n.entity_id));
		if (n.entity_type === 'filament') return libraryHref('filament', String(n.entity_id));
		return null;
	}

	function resetPage() {
		page = 1;
	}
</script>

<div class="bar">
	<label class="field">
		<span class="field-label">{m['notifications.filter.severity']()}</span>
		<select class="ctl" bind:value={severity} onchange={resetPage}>
			<option value="">{m['notifications.filter.all']()}</option>
			{#each api.SEVERITIES as s (s)}<option value={s}>{severityLabel(s)}</option>{/each}
		</select>
	</label>
	<label class="field">
		<span class="field-label">{m['notifications.filter.event']()}</span>
		<select class="ctl" bind:value={eventType} onchange={resetPage}>
			<option value="">{m['notifications.filter.all']()}</option>
			{#each eventNames as e (e)}<option value={e}>{eventLabel(e)}</option>{/each}
		</select>
	</label>
	<Checkbox label={m['notifications.filter.unread']()} bind:checked={unreadOnly} onchange={resetPage} />
	<Checkbox label={m['notifications.filter.active']()} bind:checked={activeOnly} onchange={resetPage} />
	<span class="spacer"></span>
	<Button variant="outline" disabled={!notifications.unread} onclick={() => act(api.markAllRead)}>
		{m['notifications.markAllRead']()}
	</Button>
</div>

<Card divided>
	{#if loading && items.length === 0}
		<div class="empty" aria-busy="true">{m['notifications.loading']()}</div>
	{:else if failed}
		<div class="empty" role="alert">{m['notifications.loadFailed']()}</div>
	{:else if items.length === 0}
		<div class="empty">{m['notifications.empty']()}</div>
	{:else}
		{#each items as n (n.id)}
			<div class="item" class:unread={!n.read}>
				<span class="sev sev-{n.severity}" title={severityLabel(n.severity)}>
					{#if n.severity === 'error'}<CircleAlert
							size={16}
						/>{:else if n.severity === 'warning'}<TriangleAlert size={16} />{:else}<Info size={16} />{/if}
					<span class="sr-only">{severityLabel(n.severity)}</span>
				</span>
				<div class="body">
					<button class="title" aria-expanded={expanded === n.id} onclick={() => open(n)}>
						{#if !n.read}<span class="dot" aria-hidden="true"></span>{/if}
						{n.title}
					</button>
					<div class="msg">{n.message}</div>
					<div class="meta">
						<time datetime={n.created}>{formatDateTime(n.created)}</time>
						<span>{eventLabel(n.event_type)}</span>
						{#if n.active}
							<span class="badge">{m['notifications.stillActive']()}</span>
						{:else if n.resolved}
							<span>{m['notifications.resolvedAt']({ date: formatDateTime(n.resolved) })}</span>
						{/if}
						{#if entityHref(n)}
							<a href={entityHref(n)}>{m['notifications.open']()}</a>
						{/if}
					</div>
					{#if expanded === n.id && n.deliveries && n.deliveries.length}
						<ul class="deliveries" aria-label={m['notifications.deliveries']()}>
							{#each n.deliveries as d (d.id)}
								<li>
									<strong>{d.channel_name ?? `#${d.channel_id}`}</strong>:
									{deliveryLabel(d.status)}
									{#if d.attempts > 1}· {m['notifications.attempts']({ count: d.attempts })}{/if}
									{#if d.sent}· {formatDateTime(d.sent)}{/if}
									{#if d.last_error}<div class="err">{d.last_error}</div>{/if}
								</li>
							{/each}
						</ul>
					{/if}
				</div>
				<div class="actions">
					<button class="link" onclick={() => toggleRead(n)}>
						{n.read ? m['notifications.markUnread']() : m['notifications.markRead']()}
					</button>
					{#if auth.canManage}
						<button class="link danger" onclick={() => act(() => api.remove(n.id))}>
							{m['notifications.delete']()}
						</button>
					{/if}
				</div>
			</div>
		{/each}
	{/if}
</Card>

{#if total > pageSize}
	<Pagination
		{page}
		{pageSize}
		{total}
		onpage={(p) => (page = p)}
		onpagesize={(s) => {
			pageSize = s;
			page = 1;
		}}
	/>
{/if}

<style>
	.bar {
		display: flex;
		flex-wrap: wrap;
		gap: 8px 14px;
		align-items: flex-end;
		margin-bottom: 12px;
	}
	.spacer {
		flex: 1;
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
		height: 44px;
		padding: 0 8px;
		border: 1px solid var(--border-input);
		border-radius: var(--radius-sm);
		background: var(--input-bg);
		color: var(--text);
		font: inherit;
		font-size: 12.5px;
	}
	.empty {
		padding: 18px 16px;
		font-size: 13px;
		color: var(--text-muted);
	}
	.item {
		display: flex;
		gap: 12px;
		padding: 12px 16px;
	}
	.sev {
		flex: none;
		margin-top: 1px;
		color: var(--text-dim);
	}
	.sev-warning {
		color: var(--accent);
	}
	.sev-error {
		color: var(--danger);
	}
	.body {
		flex: 1;
		min-width: 0;
	}
	.title {
		all: unset;
		cursor: pointer;
		font-size: 13.5px;
		font-weight: 500;
		display: inline-flex;
		align-items: center;
		gap: 6px;
	}
	.unread .title {
		font-weight: 700;
	}
	.title:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
		border-radius: var(--radius-sm);
	}
	.dot {
		width: 7px;
		height: 7px;
		border-radius: 50%;
		background: var(--accent);
	}
	.msg {
		font-size: 12.5px;
		color: var(--text-2);
		margin-top: 2px;
		overflow-wrap: anywhere;
	}
	.meta {
		display: flex;
		flex-wrap: wrap;
		gap: 4px 12px;
		font-size: 11.5px;
		color: var(--text-dim);
		margin-top: 4px;
	}
	.meta a {
		color: var(--accent-link);
	}
	.badge {
		border: 1px solid var(--border-soft);
		border-radius: var(--radius-sm);
		padding: 0 5px;
	}
	.deliveries {
		margin: 8px 0 0;
		padding-left: 18px;
		font-size: 12px;
		color: var(--text-muted);
	}
	.err {
		color: var(--danger);
		overflow-wrap: anywhere;
	}
	.actions {
		flex: none;
		display: flex;
		flex-direction: column;
		align-items: flex-end;
		gap: 4px;
	}
	.link {
		all: unset;
		cursor: pointer;
		font-size: 12px;
		color: var(--accent-link);
		padding: 2px 0;
	}
	.link.danger {
		color: var(--danger);
	}
	.link:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}
	.sr-only {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip: rect(0 0 0 0);
	}
	@media (max-width: 640px) {
		.item {
			flex-wrap: wrap;
		}
		.actions {
			flex-direction: row;
			width: 100%;
			justify-content: flex-end;
			gap: 16px;
		}
	}
</style>
