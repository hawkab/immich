<script lang="ts" generics="Value extends string">
  let {
    legend,
    options,
    value = $bindable(),
    disabled = false,
  }: {
    legend: string;
    options: { value: Value; label: string; detail?: string }[];
    value: Value | undefined;
    disabled?: boolean;
  } = $props();

  const name = $props.id();
</script>

<fieldset {disabled} class="min-w-0 space-y-2">
  <legend class="mb-1 text-sm font-medium">{legend}</legend>
  {#each options as option (option.value)}
    <label
      class="flex cursor-pointer items-start gap-3 rounded-lg border border-immich-fg/15 px-3 py-2.5 has-checked:border-primary has-checked:bg-primary/5 dark:border-immich-dark-fg/20 dark:has-checked:border-primary"
    >
      <input
        type="radio"
        {name}
        value={option.value}
        bind:group={value}
        aria-label={option.label}
        aria-describedby={option.detail ? `${name}-${option.value}-detail` : undefined}
        class="mt-0.5 size-4 shrink-0 accent-primary"
      />
      <span class="min-w-0 text-sm">
        <span class="block font-medium">{option.label}</span>
        {#if option.detail}<span
            id={`${name}-${option.value}-detail`}
            class="block text-immich-fg/70 dark:text-immich-dark-fg/70">{option.detail}</span
          >{/if}
      </span>
    </label>
  {/each}
</fieldset>
