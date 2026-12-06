<script lang="ts">
	import { getInfo, type Info } from '$lib/api/info';
	import * as m from '$lib/paraglide/messages';

	let info = $state<Info | null>(null);

	$effect(() => {
		getInfo()
			.then((i) => (info = i))
			.catch((e) => console.error('Failed to load version info', e));
	});
</script>

<footer class="footer">
	<div class="version" title={info?.build_date ?? ''}>
		FiloQ Spoolman
		{#if info}
			v{info.version}{#if info.git_commit}<span class="commit"> ({info.git_commit})</span>{/if}
			{#if info.update_available && info.latest_version}
				<a
					class="update"
					href="https://github.com/TobiasLeuschner/FiloQ-Spoolman/releases/tag/v{info.latest_version}"
					target="_blank"
					rel="noopener noreferrer">{m['footer.updateAvailable']({ version: info.latest_version })}</a
				>
			{/if}
		{/if}
		·
		<a href="https://github.com/TobiasLeuschner/FiloQ-Spoolman">{m['footer.documentation']()}</a>
		·
		<a href="https://github.com/TobiasLeuschner/FiloQ-Spoolman/issues">{m['footer.reportIssue']()}</a>
	</div>

	<a
		class="sponsor"
		href="https://github.com/Donkie/Spoolman"
		target="_blank"
		rel="noopener noreferrer"
		title="FiloQ Spoolman is an unofficial fork of Spoolman by Donkie"
	>
		<svg viewBox="0 0 16 16" aria-hidden="true">
			<path
				d="M5 3.25a.75.75 0 1 1-1.5 0 .75.75 0 0 1 1.5 0Zm0 2.122a2.25 2.25 0 1 0-1.5 0v.878A2.25 2.25 0 0 0 5.75 8.5h1.5v2.128a2.251 2.251 0 1 0 1.5 0V8.5h1.5a2.25 2.25 0 0 0 2.25-2.25v-.878a2.25 2.25 0 1 0-1.5 0v.878a.75.75 0 0 1-.75.75h-4.5A.75.75 0 0 1 5 6.25v-.878Zm3.75 7.378a.75.75 0 1 1-1.5 0 .75.75 0 0 1 1.5 0Zm3-8.75a.75.75 0 1 1 0-1.5.75.75 0 0 1 0 1.5Z"
			/>
		</svg>
		Based on Spoolman
	</a>
</footer>

<style>
	.footer {
		flex: none;
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 16px;
		padding: 6px 18px;
		background: var(--surface);
		border-top: 1px solid var(--border);
		font-size: 11.5px;
		color: var(--text-faint);
	}
	.version {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.commit {
		color: var(--text-faint);
	}
	.update {
		margin-left: 4px;
		color: var(--accent);
		font-weight: 600;
	}
	.sponsor {
		flex: none;
		display: inline-flex;
		align-items: center;
		gap: 7px;
		padding: 4px 12px;
		border: 1px solid var(--border);
		border-radius: var(--radius);
		background: var(--input-bg);
		color: var(--text);
		font-size: 12px;
		font-weight: 600;
		text-decoration: none;
		transition: border-color 0.12s;
	}
	.sponsor:hover {
		border-color: var(--accent);
	}
	.sponsor svg {
		height: 16px;
		width: 16px;
		fill: var(--accent);
	}

	@media (max-width: 560px) {
		.footer {
			padding: 6px 12px;
		}
		.sponsor {
			font-size: 0;
			gap: 0;
			padding: 5px 8px;
		}
		.sponsor svg {
			height: 18px;
			width: 18px;
		}
	}
</style>
