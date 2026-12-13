<script lang="ts">
	import Card from '../Card.svelte';
	import type { EntityType } from '$lib/api/fields';
	import { fields } from '$lib/stores/fields.svelte';
	import { settings } from '$lib/stores/settings.svelte';
	import {
		canLink,
		connects,
		knownLinks,
		type FieldLink,
		type LinkDirection
	} from '$lib/settings/fieldLinks';
	import { trackSave } from '$lib/utils/autosave';
	import * as m from '$lib/paraglide/messages';
	import X from '@lucide/svelte/icons/x';

	// Which extra fields of one entity are copied to each other, and which way. The
	// server does the copying, so it applies to every client that writes one of them.
	let { entity }: { entity: EntityType } = $props();

	const DIRECTIONS: { value: LinkDirection; label: () => string }[] = [
		{ value: 'both', label: () => `⇄ ${m['settings.fieldLinks.both']()}` },
		{ value: 'a_to_b', label: () => `→ ${m['settings.fieldLinks.oneWay']()}` },
		{ value: 'b_to_a', label: () => `← ${m['settings.fieldLinks.oneWay']()}` }
	];

	let defs = $derived(fields.get(entity));
	let links = $derived(knownLinks(settings.fieldLinks[entity] ?? [], defs));
	let byKey = $derived(new Map(defs.map((f) => [f.key, f])));

	let a = $state('');
	let b = $state('');
	let direction = $state<LinkDirection>('both');
	function reset() {
		a = '';
		b = '';
		direction = 'both';
	}
	$effect(() => {
		void entity;
		reset();
	});

	// Only what fits the first field and isn't linked with it yet is on offer.
	let partners = $derived.by(() => {
		const chosen = byKey.get(a);
		return chosen ? defs.filter((f) => canLink(chosen, f) && !links.some((l) => connects(l, a, f.key))) : [];
	});
	let ready = $derived(partners.some((f) => f.key === b));

	const nameOf = (key: string) => byKey.get(key)?.name ?? key;
	const label = (key: string) => (nameOf(key) === key ? key : `${nameOf(key)} (${key})`);

	function save(next: FieldLink[]): Promise<void> {
		return trackSave(settings.setFieldLinks({ ...settings.fieldLinks, [entity]: next }));
	}
	async function changeDirection(link: FieldLink, select: HTMLSelectElement) {
		const wanted = select.value as LinkDirection;
		await save(links.map((l) => (l === link ? { ...l, direction: wanted } : l)));
		// Shows what is stored, also when saving failed.
		select.value = links.find((l) => connects(l, link.a, link.b))?.direction ?? wanted;
	}
	function add() {
		if (!ready) return;
		void save([...links, { a, b, direction }]);
		reset();
	}
</script>

{#snippet name(key: string)}
	<span class="name"
		>{nameOf(key)}{#if nameOf(key) !== key}<span class="key mono">{key}</span>{/if}</span
	>
{/snippet}

<Card divided>
	{#each links as link (`${link.a} ${link.b}`)}
		<div class="link">
			{@render name(link.a)}
			<select
				class="in dir"
				aria-label={m['settings.fieldLinks.directionOf']({ a: label(link.a), b: label(link.b) })}
				value={link.direction}
				onchange={(e) => changeDirection(link, e.currentTarget)}
			>
				{#each DIRECTIONS as d (d.value)}<option value={d.value}>{d.label()}</option>{/each}
			</select>
			{@render name(link.b)}
			<button
				class="x"
				onclick={() => save(links.filter((l) => l !== link))}
				aria-label={m['settings.fieldLinks.remove']({ a: label(link.a), b: label(link.b) })}
				><X size={14} /></button
			>
		</div>
	{:else}
		<div class="empty">{m['settings.fieldLinks.none']()}</div>
	{/each}
	{#if defs.length > 1}
		<div class="add">
			<select
				class="in"
				aria-label={m['settings.fieldLinks.first']()}
				bind:value={a}
				onchange={() => (b = '')}
			>
				<option value="" disabled>{m['settings.fieldLinks.first']()}</option>
				{#each defs as f (f.key)}<option value={f.key}>{label(f.key)}</option>{/each}
			</select>
			<select class="in dir" aria-label={m['settings.fieldLinks.direction']()} bind:value={direction}>
				{#each DIRECTIONS as d (d.value)}<option value={d.value}>{d.label()}</option>{/each}
			</select>
			<select
				class="in"
				aria-label={m['settings.fieldLinks.second']()}
				bind:value={b}
				disabled={!a || partners.length === 0}
			>
				<option value="" disabled
					>{a && partners.length === 0
						? m['settings.fieldLinks.noPartner']()
						: m['settings.fieldLinks.second']()}</option
				>
				{#each partners as f (f.key)}<option value={f.key}>{label(f.key)}</option>{/each}
			</select>
			<button class="btn" onclick={add} disabled={!ready}>{m['settings.fieldLinks.add']()}</button>
		</div>
	{/if}
</Card>

<style>
	.link,
	.add {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 8px;
		padding: 10px 14px;
		color: var(--text-dim);
	}
	.empty {
		padding: 16px 14px;
		font-size: 12.5px;
		color: var(--text-dim);
	}
	.name {
		flex: 1 1 150px;
		min-width: 0;
		font-size: 12.5px;
		color: var(--text);
		overflow-wrap: anywhere;
	}
	.key {
		display: block;
		font-size: 11px;
		color: var(--text-dim);
	}
	.x {
		display: inline-flex;
		background: none;
		border: none;
		color: var(--text-dim);
		cursor: pointer;
		padding: 4px;
	}
	.x:hover {
		color: var(--danger-soft);
	}
	.in {
		flex: 1 1 180px;
		min-width: 0;
		background: var(--input-bg);
		border: 1px solid var(--border-input);
		border-radius: var(--radius);
		color: var(--text);
		padding: 7px 10px;
		font-size: 13px;
	}
	.in.dir {
		flex: 0 0 auto;
	}
	.in:disabled,
	.btn:disabled {
		opacity: 0.55;
		cursor: default;
	}
	.btn {
		border-radius: var(--radius);
		padding: 8px 14px;
		font-size: 12.5px;
		font-weight: 600;
		cursor: pointer;
		border: 1px solid transparent;
		font-family: inherit;
		background: var(--accent-fill);
		color: #fff;
	}

	/* iOS browsers zoom the page when a field under 16px is focused. */
	@media (pointer: coarse) {
		@supports (-webkit-touch-callout: none) {
			.in {
				font-size: 16px;
			}
		}
	}
</style>
