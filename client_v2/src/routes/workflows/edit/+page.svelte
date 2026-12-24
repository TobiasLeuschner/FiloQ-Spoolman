<script lang="ts">
	// /workflows/edit?id=3 edits a workflow, /workflows/edit starts a new one and
	// /workflows/edit?draft=1 continues one a template filled in. A query rather than a path
	// parameter, because the client is prerendered.
	import WorkflowEditor from '$components/workflows/WorkflowEditor.svelte';
	import { auth } from '$lib/stores/auth.svelte';
	import { page } from '$app/state';
	import * as m from '$lib/paraglide/messages';

	let id = $derived.by(() => {
		const raw = Number(page.url.searchParams.get('id'));
		return Number.isInteger(raw) && raw > 0 ? raw : null;
	});
	let draft = $derived.by(() => {
		if (id !== null || page.url.searchParams.get('draft') !== '1') return null;
		try {
			return JSON.parse(sessionStorage.getItem('workflow-draft') ?? 'null');
		} catch {
			return null;
		}
	});
</script>

<svelte:head>
	<title>{m['documentTitle.workflows']()}</title>
</svelte:head>

<div class="page scroll-y">
	<div class="wrap">
		{#if !auth.canRead}
			<p class="desc">{m['auth.forbidden']()}</p>
		{:else}
			{#key id}
				<WorkflowEditor workflowId={id} {draft} />
			{/key}
		{/if}
	</div>
</div>

<style>
	.page {
		flex: 1;
		min-height: 0;
		padding: 18px 24px 64px;
	}
	.wrap {
		max-width: 1000px;
		margin: 0 auto;
	}
	.desc {
		font-size: 12px;
		color: var(--text-dim);
	}
	@media (max-width: 720px) {
		.page {
			padding: 14px 10px 48px;
		}
	}
</style>
