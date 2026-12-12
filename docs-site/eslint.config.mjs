// ESLint configuration of the docs site, in the flat format that ESLint 9 and later read.
//
// It asks for what the site was checked with under ESLint 8: ESLint's recommended set, the
// TypeScript plugin's recommended set, the two rules of hooks, and the fast-refresh rule as a
// warning. ESLint's own recommended set is the one of the installed version. Version 7 of the hooks
// plugin adds the React Compiler's rules to its recommended set; they are not switched on here.
//
// The file is an .mjs file because this folder's .gitignore treats every .js file as build output.
import js from '@eslint/js';
import tsPlugin from '@typescript-eslint/eslint-plugin';
import reactHooks from 'eslint-plugin-react-hooks';
import reactRefresh from 'eslint-plugin-react-refresh';
import globals from 'globals';

/** What is checked: TypeScript and the .mjs scripts, as before. */
const linted = ['**/*.{ts,tsx,mjs}'];

/** Files that run in Node: the build scripts, the configurations and the build plugins. */
const nodeFiles = ['scripts/**/*.mjs', 'eslint.config.mjs', 'vite.config.ts', 'vitest.config.ts', 'src/vite-plugins/**/*.ts', 'src/mdx/**/*.ts'];

export default [
  // Build and test output, and the .js files that the folder's .gitignore names as build output.
  { ignores: ['dist/', 'dist-ssr/', 'test-results/', 'playwright-report/', '**/*.js', '**/*.cjs'] },
  js.configs.recommended,
  ...tsPlugin.configs['flat/recommended'],
  {
    files: linted,
    plugins: { 'react-hooks': reactHooks, 'react-refresh': reactRefresh },
    rules: {
      'react-hooks/rules-of-hooks': 'error',
      'react-hooks/exhaustive-deps': 'warn',
      'react-refresh/only-export-components': ['warn', { allowConstantExport: true }],
      '@typescript-eslint/no-unused-vars': ['error', { argsIgnorePattern: '^_' }],
    },
  },
  {
    // Everything that runs in a browser, or is rendered for one.
    files: linted,
    ignores: nodeFiles,
    languageOptions: { ecmaVersion: 2020, sourceType: 'module', globals: { ...globals.browser, ...globals.es2020 } },
  },
  {
    files: nodeFiles,
    languageOptions: { ecmaVersion: 2022, sourceType: 'module', globals: { ...globals.node, ...globals.es2022 } },
  },
  {
    // Entry points and tests export more than components: the fast-refresh hint does not apply.
    files: ['src/entry-client.tsx', 'src/entry-server.tsx', 'src/routes.tsx', 'src/**/*.test.tsx'],
    rules: { 'react-refresh/only-export-components': 'off' },
  },
];
