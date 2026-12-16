<script lang="ts">
	import { resolve, asset } from '$app/paths';

	interface Props {
		label?: string;
		/** A shorter label for narrow layouts; the parent decides when to swap (see TopBar). */
		shortLabel?: string;
		size?: number;
	}

	let { label = 'FiloQ Spoolman', shortLabel, size = 22 }: Props = $props();
</script>

<a
	class="logo"
	href={resolve('/')}
	style="font-size:{size < 20 ? 15 : 18}px"
	aria-label="FiloQ Spoolman home"
>
	<img class="mark" src={asset('/spoolman.svg')} alt="" width={size} height={size} />
	{#if label}<span class="long">{label}</span>{/if}
	{#if shortLabel}<span class="short">{shortLabel}</span>{/if}
</a>

<style>
	.logo {
		display: flex;
		align-items: center;
		gap: 9px;
		font-weight: 700;
		color: inherit;
		text-decoration: none;
	}
	.logo:hover span {
		color: var(--accent-soft);
	}
	.short {
		display: none;
	}
	.mark {
		flex: none;
		display: block;
	}
</style>
