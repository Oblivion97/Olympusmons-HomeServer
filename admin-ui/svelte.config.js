// Svelte 5 compiles TypeScript in <script lang="ts"> natively (type-stripping
// in the compiler itself), so no vitePreprocess is used. This matters here:
// vitePreprocess would pull in esbuild, which cannot run in the DSH sandbox
// (see pnpm-workspace.yaml). Keep markup expressions to plain JS.
export default {};
