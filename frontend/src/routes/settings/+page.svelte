<script>
	import { api } from '$lib/api.js';
	import { role } from '$lib/stores.js';

	const isArchivist = $derived($role === 'archivist');

	let settings = $state(null);
	let loading = $state(false);
	let loadError = $state('');
	let requested = false;

	// Provider form state.
	let selectedProvider = $state('opencode');
	let customProvider = $state('');
	let model = $state('');
	let baseUrl = $state('');
	let useResponses = $state(false);
	let reasoningEffort = $state('');
	let saving = $state(false);
	let saveMessage = $state('');
	let saveError = $state('');

	// API key form state (write-only).
	let apiKeyInput = $state('');
	let keyBusy = $state(false);
	let keyMessage = $state('');
	let keyError = $state('');
	let armRemoveKey = $state(false);

	const providers = $derived(settings?.providers ?? []);
	const isCustomProvider = $derived(selectedProvider === '__custom');
	const effectiveProvider = $derived(
		isCustomProvider
			? customProvider.trim().toLowerCase().replaceAll('_', '-')
			: selectedProvider
	);
	const providerInfo = $derived(
		providers.find((p) => p.id === selectedProvider) ?? null
	);
	const envOverrides = $derived(Object.entries(settings?.env_overrides ?? {}));
	const keyStatus = $derived(
		!settings
			? 'missing'
			: settings.api_key_usable
				? 'ready'
				: settings.api_key_set
					? 'placeholder'
					: 'missing'
	);
	const canRemoveKey = $derived(
		Boolean(settings?.api_key_set) &&
			settings?.api_key_source !== 'LLM_API_KEY' &&
			!settings?.llm_disabled
	);

	const fieldLabels = {
		provider: 'Provider',
		model: 'Model',
		base_url: 'Base URL',
		use_responses_api: 'API mode',
		reasoning_effort: 'Reasoning effort',
		api_key_env: 'Key variable'
	};

	function envVar(field) {
		return settings?.env_overrides?.[field] ?? '';
	}

	function applyStatus(data, resetForm = true) {
		settings = data;
		if (!resetForm) return;
		const known = data.providers.some((p) => p.id === data.provider);
		if (known) {
			selectedProvider = data.provider;
			customProvider = '';
		} else {
			selectedProvider = '__custom';
			customProvider = data.provider;
		}
		model = data.model ?? '';
		baseUrl = data.base_url ?? '';
		useResponses = Boolean(data.use_responses_api);
		reasoningEffort = data.reasoning_effort ?? '';
		apiKeyInput = '';
		armRemoveKey = false;
	}

	async function load() {
		loading = true;
		loadError = '';
		try {
			applyStatus(await api.getLLMSettings());
		} catch (e) {
			loadError = e.message;
		} finally {
			loading = false;
		}
	}

	$effect(() => {
		if (isArchivist && !requested) {
			requested = true;
			void load();
		} else if (!isArchivist) {
			requested = false;
			settings = null;
		}
	});

	function clearSaveFeedback() {
		saveMessage = '';
		saveError = '';
	}

	function clearKeyFeedback() {
		keyMessage = '';
		keyError = '';
	}

	function onProviderSelected() {
		clearSaveFeedback();
		armRemoveKey = false;
		clearKeyFeedback();
		if (selectedProvider === '__custom') return;
		const preset = providers.find((p) => p.id === selectedProvider);
		if (!preset) return;
		model = preset.model || '';
		baseUrl = preset.base_url || '';
	}

	async function saveSettings(event) {
		event.preventDefault();
		if (saving) return;
		saving = true;
		saveMessage = '';
		saveError = '';
		try {
			const data = await api.saveLLMSettings({
				provider: effectiveProvider,
				model: model.trim(),
				base_url: baseUrl.trim(),
				use_responses_api: useResponses,
				reasoning_effort: reasoningEffort || null
			});
			applyStatus(data);
			const overridden = Object.values(data.env_overrides ?? {});
			saveMessage = overridden.length
				? `Saved to config.yaml. Environment overrides still win for: ${overridden.join(', ')}.`
				: 'Saved to config.yaml. New model calls use these settings.';
		} catch (e) {
			saveError = e.message;
		} finally {
			saving = false;
		}
	}

	async function saveKey(event) {
		event.preventDefault();
		if (keyBusy || !apiKeyInput.trim()) return;
		keyBusy = true;
		keyMessage = '';
		keyError = '';
		armRemoveKey = false;
		const envName = settings?.api_key_env ?? 'the provider key variable';
		try {
			const data = await api.saveLLMKey(apiKeyInput);
			apiKeyInput = '';
			applyStatus(data, false);
			keyMessage = `Saved ${envName} to .env. The key is never shown again.`;
		} catch (e) {
			keyError = e.message;
		} finally {
			keyBusy = false;
		}
	}

	async function removeKey() {
		if (keyBusy || !canRemoveKey) return;
		if (!armRemoveKey) {
			armRemoveKey = true;
			keyMessage = '';
			keyError = '';
			return;
		}
		armRemoveKey = false;
		keyBusy = true;
		keyMessage = '';
		keyError = '';
		const envName = settings?.api_key_env ?? 'the provider key variable';
		try {
			const data = await api.removeLLMKey();
			applyStatus(data, false);
			keyMessage = data.api_key_set
				? `Removed ${envName} from .env; another env variable still supplies a key.`
				: `Removed ${envName} from .env.`;
		} catch (e) {
			keyError = e.message;
		} finally {
			keyBusy = false;
		}
	}
</script>

<svelte:head><title>Settings - PaperLab</title></svelte:head>

<div class="settings-head">
	<div>
		<h1>Settings</h1>
		<p class="pl-sub">
			Choose the LLM provider used by indexing, extraction, and topic tagging.
			Changes saved here apply to new model calls without a server restart.
		</p>
	</div>
	{#if isArchivist && settings}
		<button type="button" class="pl-btn" disabled={loading} onclick={load}>
			{loading ? 'Refreshing…' : 'Refresh'}
		</button>
	{/if}
</div>

{#if !isArchivist}
	<div class="pl-card">
		<p>This area needs archivist access. Use the role switch in the sidebar to log in.</p>
	</div>
{:else if loading && !settings}
	<p class="pl-sub">Loading settings…</p>
{:else if loadError && !settings}
	<div class="pl-error" role="alert">
		<strong>Could not load settings.</strong>
		<p class="pl-mono">{loadError}</p>
		<button type="button" class="pl-btn" onclick={load}>Try again</button>
	</div>
{:else if settings}
	{#if envOverrides.length}
		<div class="notice" role="status">
			<strong>Environment variables take precedence.</strong>
			Edits to
			{#each envOverrides as [field, name], i (field)}
				{#if i > 0}, {/if}<span class="pl-mono">{fieldLabels[field] ?? field}</span> (<span class="pl-mono">{name}</span>)
			{/each}
			are currently overriding config.yaml. Remove or update the env override in
			<span class="pl-mono">.env</span> or the service environment to use the saved value.
		</div>
	{/if}
	{#if settings.llm_disabled}
		<div class="notice" role="status">
			<strong>LLM access is disabled.</strong>
			<span class="pl-mono">PAPERLAB_DISABLE_LLM</span> is set for this process, so keys are ignored until it is removed.
		</div>
	{/if}

	<form class="pl-card settings-card" onsubmit={saveSettings} oninput={clearSaveFeedback}>
		<div class="card-head">
			<div>
				<h2>LLM provider</h2>
				<p class="pl-sub">Saved to config.yaml. API keys never live in YAML.</p>
			</div>
			<span class="active-chip">
				<span class="status-dot" aria-hidden="true"></span>
				<span>Active:</span>
				<span class="chip-value">
					<span>{settings.provider_label}</span>
					<span class="chip-sep" aria-hidden="true">·</span>
					<span class="pl-mono">{settings.model}</span>
				</span>
			</span>
		</div>

		<div class="form-grid">
			<label class="field">
				<span class="field-label">
					Provider
					{#if envVar('provider')}<span class="env-pill">{envVar('provider')}</span>{/if}
				</span>
				<select bind:value={selectedProvider} onchange={onProviderSelected}>
					{#each providers as p (p.id)}
						<option value={p.id}>{p.label}</option>
					{/each}
					<option value="__custom">Custom provider name…</option>
				</select>
				{#if !isCustomProvider && providerInfo?.description}
					<span class="hint">{providerInfo.description}.</span>
				{/if}
			</label>

			{#if isCustomProvider}
				<label class="field">
					<span class="field-label">Provider ID</span>
					<input
						bind:value={customProvider}
						placeholder="groq"
						autocomplete="off"
						spellcheck="false"
					/>
					<span class="hint">
						Lowercase id; its key variable defaults to
						<span class="pl-mono">{effectiveProvider ? `${effectiveProvider.toUpperCase().replaceAll('-', '_')}_API_KEY` : '<PROVIDER>_API_KEY'}</span>.
						Set its base URL and model below.
					</span>
				</label>
			{/if}

			<label class="field" class:span-2={isCustomProvider}>
				<span class="field-label">
					Model
					{#if envVar('model')}<span class="env-pill">{envVar('model')}</span>{/if}
				</span>
				<input
					bind:value={model}
					placeholder={providerInfo?.model || 'model-id'}
					autocomplete="off"
					spellcheck="false"
				/>
			</label>

			<label class="field span-2">
				<span class="field-label">
					Base URL
					{#if envVar('base_url')}<span class="env-pill">{envVar('base_url')}</span>{/if}
				</span>
				<input
					type="url"
					bind:value={baseUrl}
					placeholder={providerInfo?.base_url || 'https://your-endpoint.example/v1'}
					autocomplete="off"
					spellcheck="false"
					aria-describedby="base-url-hint"
				/>
				<span class="hint" id="base-url-hint">
					API root only (for example <span class="pl-mono">.../v1</span>), not
					<span class="pl-mono">/chat/completions</span> or <span class="pl-mono">/responses</span>.
					{#if selectedProvider === 'opencode-compatible' || selectedProvider === 'openai-compatible'}
						Required for custom and local endpoints.
					{/if}
				</span>
			</label>

			<label class="field">
				<span class="field-label">
					API mode
					{#if envVar('use_responses_api')}<span class="env-pill">{envVar('use_responses_api')}</span>{/if}
				</span>
				<select bind:value={useResponses}>
					<option value={false}>Chat Completions</option>
					<option value={true}>Responses API</option>
				</select>
				<span class="hint">Use Chat Completions unless the endpoint requires the Responses API.</span>
			</label>

			<label class="field">
				<span class="field-label">
					Reasoning effort
					{#if envVar('reasoning_effort')}<span class="env-pill">{envVar('reasoning_effort')}</span>{/if}
				</span>
				<select bind:value={reasoningEffort}>
					<option value="">Model default (omit)</option>
					<option value="low">Low</option>
					<option value="medium">Medium</option>
					<option value="high">High</option>
				</select>
				<span class="hint">Use model default for endpoints that reject a reasoning setting.</span>
			</label>
		</div>

		<div class="card-actions">
			<button
				type="submit"
				class="pl-btn pl-btn-primary"
				disabled={saving || (isCustomProvider && !customProvider.trim())}
			>
				{saving ? 'Saving…' : 'Save settings'}
			</button>
			{#if saveMessage}<span class="feedback ok" role="status">{saveMessage}</span>{/if}
			{#if saveError}<span class="feedback error" role="alert">{saveError}</span>{/if}
		</div>
	</form>

	<form class="pl-card settings-card" onsubmit={saveKey} oninput={clearKeyFeedback}>
		<div class="card-head">
			<div>
				<h2>API key for {settings.provider_label}</h2>
				<p class="pl-sub">
					Write-only: stored in <span class="pl-mono">.env</span> as
					<span class="pl-mono">{settings.api_key_env}</span>, never in config.yaml or API responses.
				</p>
			</div>
			<span class={['key-pill', { ready: keyStatus === 'ready', warn: keyStatus === 'placeholder' }]}>
				<span class="status-dot" aria-hidden="true"></span>
				{#if keyStatus === 'ready'}
					Key configured
				{:else if keyStatus === 'placeholder'}
					Placeholder value
				{:else}
					No key
				{/if}
			</span>
		</div>

		<p class="key-source">
			{#if settings.api_key_source}
				Loaded from <span class="pl-mono">{settings.api_key_source}</span>.
			{:else}
				No usable value found in <span class="pl-mono">{settings.api_key_env}</span>.
			{/if}
			{#if settings.api_key_source && settings.api_key_source !== settings.api_key_env}
				<span class="source-warn">
					That variable is taking precedence over <span class="pl-mono">{settings.api_key_env}</span>.
				</span>
			{/if}
		</p>

		{#if settings.api_key_source === 'LLM_API_KEY' || settings.api_key_source === 'LLM_API_KEY_ENV'}
			<div class="notice compact" role="status">
				<span class="pl-mono">LLM_API_KEY</span> is a generic override. Remove or update it in
				<span class="pl-mono">.env</span>/service env before saving a provider-specific key here.
			</div>
		{/if}

		<div class="key-form">
			<div class="key-row">
				<label class="field key-field">
					<span class="field-label">New key value</span>
					<input
						type="password"
						bind:value={apiKeyInput}
						placeholder={settings.api_key_set ? 'Paste a replacement key' : 'Paste key'}
						autocomplete="new-password"
						autocapitalize="off"
						spellcheck="false"
						aria-describedby="llm-key-hint"
					/>
				</label>
				<div class="key-actions">
					<button
						type="submit"
						class="pl-btn pl-btn-primary"
						disabled={keyBusy || !apiKeyInput.trim()}
					>
						{keyBusy ? 'Applying…' : 'Save key'}
					</button>
					<button
						type="button"
						class={['pl-btn', { 'pl-btn-danger': armRemoveKey }]}
						disabled={keyBusy || !canRemoveKey}
						title={`Remove ${settings.api_key_env} from .env`}
						onclick={removeKey}
					>
						{armRemoveKey ? `Click again to remove ${settings.api_key_env}` : 'Remove saved key'}
					</button>
				</div>
			</div>
			<p class="hint" id="llm-key-hint">
				Paste a key to save it for {settings.provider_label}. The value is sent once, written to
				<span class="pl-mono">.env</span> as <span class="pl-mono">{settings.api_key_env}</span>
				with owner-only permissions, and never displayed again. Other providers keep their own
				variables in <span class="pl-mono">.env</span>.
			</p>
		</div>
		{#if keyMessage}<p class="feedback ok" role="status">{keyMessage}</p>{/if}
		{#if keyError}<p class="feedback error" role="alert">{keyError}</p>{/if}
	</form>
{/if}

<style>
	h1 {
		font-size: 2rem;
		margin-bottom: 4px;
	}
	.settings-head {
		display: flex;
		align-items: flex-start;
		justify-content: space-between;
		gap: 16px;
	}
	.settings-head .pl-sub {
		max-width: 72ch;
		margin: 0;
	}
	.settings-head .pl-btn {
		flex-shrink: 0;
	}
	.notice {
		margin: 16px 0 0;
		padding: 12px 14px;
		border: 1px solid var(--pl-ochre);
		border-radius: var(--pl-radius-sm);
		background: var(--pl-ochre-soft);
		font-size: 0.86rem;
		line-height: 1.55;
	}
	.notice.compact {
		margin: 12px 0 0;
	}
	.settings-card {
		margin-top: 16px;
	}
	.card-head {
		display: flex;
		align-items: flex-start;
		justify-content: space-between;
		gap: 16px;
		margin-bottom: 16px;
	}
	.card-head h2 {
		font-size: 1.2rem;
		margin-bottom: 2px;
	}
	.card-head .pl-sub {
		margin: 0;
		font-size: 0.85rem;
		line-height: 1.5;
	}
	.active-chip,
	.key-pill {
		display: inline-flex;
		align-items: center;
		gap: 6px;
		min-height: 28px;
		border: 1px solid var(--pl-line);
		border-radius: var(--pl-radius-pill);
		padding: 4px 11px;
		font-size: 0.78rem;
		font-weight: 600;
		line-height: 1.3;
		color: var(--pl-ink-soft);
		background: var(--pl-raised);
		white-space: nowrap;
	}
	.status-dot {
		width: 7px;
		height: 7px;
		flex: none;
		border-radius: 50%;
		background: var(--pl-ink-soft);
	}
	.active-chip {
		flex-wrap: wrap;
	}
	.chip-value {
		display: inline-flex;
		align-items: center;
		flex-wrap: wrap;
		gap: 6px;
		min-width: 0;
	}
	.active-chip .status-dot {
		background: var(--pl-pine);
	}
	.active-chip .pl-mono {
		font-size: 0.75rem;
		color: var(--pl-ink);
		overflow-wrap: anywhere;
	}
	.chip-sep {
		opacity: 0.55;
	}
	.key-pill.ready {
		color: var(--pl-pine);
		background: var(--pl-pine-soft);
		border-color: color-mix(in srgb, var(--pl-pine) 35%, transparent);
	}
	.key-pill.ready .status-dot {
		background: var(--pl-pine);
	}
	.key-pill.warn {
		color: var(--pl-ochre);
		background: var(--pl-ochre-soft);
		border-color: var(--pl-ochre);
	}
	.key-pill.warn .status-dot {
		background: var(--pl-ochre);
	}
	.form-grid {
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: 14px 16px;
		align-items: start;
	}
	.field {
		display: flex;
		flex-direction: column;
		gap: 6px;
		min-width: 0;
	}
	.field.span-2 {
		grid-column: 1 / -1;
	}
	.field-label {
		display: flex;
		align-items: center;
		gap: 8px;
		flex-wrap: wrap;
		font-size: 0.85rem;
		font-weight: 600;
		line-height: 1.4;
	}
	.env-pill {
		font-family: var(--pl-font-mono);
		font-size: 0.7rem;
		font-weight: 500;
		line-height: 1.4;
		color: var(--pl-ochre);
		background: var(--pl-ochre-soft);
		border-radius: var(--pl-radius-pill);
		padding: 1px 8px;
	}
	.field input,
	.field select {
		width: 100%;
		font-size: 0.9rem;
		font-weight: 400;
		transition: border-color 0.15s ease;
	}
	.field select {
		appearance: none;
		padding-right: 34px;
		background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='8' viewBox='0 0 12 8'%3E%3Cpath d='M1.5 1.75 6 6.25l4.5-4.5' fill='none' stroke='%235c6066' stroke-width='1.5' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E");
		background-repeat: no-repeat;
		background-position: right 12px center;
	}
	:global([data-theme='dark']) .field select {
		background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='8' viewBox='0 0 12 8'%3E%3Cpath d='M1.5 1.75 6 6.25l4.5-4.5' fill='none' stroke='%23a8a094' stroke-width='1.5' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E");
	}
	.field input:hover,
	.field select:hover {
		border-color: color-mix(in srgb, var(--pl-ink-soft) 45%, var(--pl-line));
	}
	.hint,
	.key-source {
		font-size: 0.8rem;
		font-weight: 400;
		line-height: 1.5;
		color: var(--pl-ink-soft);
		margin: 0;
	}
	.card-actions {
		display: flex;
		align-items: center;
		gap: 12px;
		flex-wrap: wrap;
		margin-top: 18px;
	}
	.source-warn {
		display: block;
		margin-top: 4px;
		color: var(--pl-ochre);
	}
	.key-form {
		margin-top: 14px;
	}
	.key-row {
		display: flex;
		align-items: flex-end;
		gap: 12px;
		flex-wrap: wrap;
	}
	.key-field {
		flex: 1 1 320px;
	}
	.key-actions {
		display: flex;
		align-items: center;
		gap: 8px;
		flex-wrap: wrap;
	}
	.key-pill,
	.key-actions .pl-btn {
		white-space: nowrap;
	}
	.key-form .hint {
		margin-top: 6px;
	}
	.feedback {
		display: inline-flex;
		align-items: flex-start;
		gap: 7px;
		margin: 12px 0 0;
		font-size: 0.82rem;
		line-height: 1.5;
	}
	.feedback::before {
		content: '';
		width: 6px;
		height: 6px;
		flex: none;
		margin-top: 0.45em;
		border-radius: 50%;
		background: currentColor;
	}
	.feedback.ok {
		color: var(--pl-pine);
	}
	.feedback.error {
		color: var(--pl-ochre);
		background: var(--pl-ochre-soft);
		border: 1px solid var(--pl-ochre);
		border-radius: var(--pl-radius-sm);
		padding: 6px 10px;
	}
	.card-actions .feedback {
		margin: 0;
	}
	.pl-btn-danger {
		border-color: var(--pl-seal);
		color: var(--pl-seal);
	}
	.pl-btn-danger:hover:not(:disabled) {
		background: var(--pl-seal);
		color: #fff;
	}
	.pl-btn:disabled {
		opacity: 1;
		cursor: not-allowed;
		background: var(--pl-raised);
		color: var(--pl-ink-soft);
		border-color: var(--pl-line);
	}
	@media (max-width: 720px) {
		.settings-head,
		.card-head {
			flex-direction: column;
		}
		.settings-head {
			align-items: flex-start;
		}
		.card-head {
			gap: 10px;
		}
		.form-grid {
			grid-template-columns: 1fr;
		}
		.field.span-2 {
			grid-column: auto;
		}
		.active-chip,
		.key-pill {
			white-space: normal;
		}
		.key-row {
			align-items: stretch;
			flex-direction: column;
		}
		.key-field {
			flex: none;
		}
		.key-actions {
			width: 100%;
		}
		.key-actions .pl-btn {
			flex: 1 1 auto;
			justify-content: center;
			white-space: normal;
		}
	}
</style>
