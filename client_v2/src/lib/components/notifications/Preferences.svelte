<script lang="ts">
	// The calling user's own choice of what to see: events muted here are still recorded
	// and still sent to channels, they only stay out of this user's inbox and badge.
	import Card from '../Card.svelte';
	import Toggle from '../Toggle.svelte';
	import * as api from '$lib/api/notifications';
	import { toasts } from '$lib/stores/toasts.svelte';
	import { notifications } from '$lib/stores/notifications.svelte';
	import { eventLabel, severityLabel } from './labels';
	import * as m from '$lib/paraglide/messages';

	let events = $state<api.EventInfo[]>([]);
	let muted = $state<string[]>([]);
	let loaded = $state(false);

	$effect(() => {
		const ctl = new AbortController();
		Promise.all([api.events(ctl.signal), api.preferences(ctl.signal)])
			.then(([ev, prefs]) => {
				events = ev.filter((e) => e.name !== 'test');
				muted = prefs.muted_events;
				loaded = true;
			})
			.catch(() => {});
		return () => ctl.abort();
	});

	async function setShown(name: string, shown: boolean) {
		const next = shown ? muted.filter((n) => n !== name) : [...muted, name];
		const before = muted;
		muted = next;
		try {
			muted = (await api.savePreferences(next)).muted_events;
			void notifications.refresh();
		} catch (e) {
			muted = before;
			toasts.error(m['notifications.saveFailed']({ error: e instanceof Error ? e.message : String(e) }));
		}
	}
</script>

<p class="desc">{m['notifications.prefs.desc']()}</p>
<Card divided>
	{#if !loaded}
		<div class="row dim">{m['notifications.loading']()}</div>
	{:else}
		{#each events as e (e.name)}
			<div class="row">
				<div class="text">
					<div class="name">{eventLabel(e.name)}</div>
					<div class="sub">
						{severityLabel(e.severity)}{#if !e.enabled}
							· {m['notifications.prefs.offOnServer']()}{/if}
					</div>
				</div>
				<Toggle
					checked={!muted.includes(e.name)}
					ariaLabel={eventLabel(e.name)}
					onchange={(on: boolean) => setShown(e.name, on)}
				/>
			</div>
		{/each}
	{/if}
</Card>

<style>
	.desc {
		font-size: 12px;
		color: var(--text-dim);
		margin: 0 0 12px;
	}
	.row {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 12px;
		padding: 8px 16px;
	}
	.dim {
		color: var(--text-muted);
		font-size: 13px;
	}
	.name {
		font-size: 13px;
	}
	.sub {
		font-size: 11.5px;
		color: var(--text-dim);
	}
</style>
