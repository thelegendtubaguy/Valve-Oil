import { defineConfig } from 'eslint/config'
import reactHooks from 'eslint-plugin-react-hooks'
import tseslint from 'typescript-eslint'

export default defineConfig([
  { ignores: ['dist/'] },
  {
    files: ['src/**/*.{ts,tsx}', 'dev/**/*.{ts,tsx,js,mjs}', 'scripts/**/*.{ts,mjs}', 'vite.config.ts'],
    languageOptions: { parser: tseslint.parser },
    plugins: { '@typescript-eslint': tseslint.plugin },
    linterOptions: { reportUnusedDisableDirectives: 'error' },
    extends: [reactHooks.configs.flat.recommended],
    rules: {
      '@typescript-eslint/no-explicit-any': 'error',
      // These React Compiler rules read the UI's deliberate patterns as mistakes: a ref holding the latest callback or
      // the last shown value, read or written during render; location.hash, Date.now(), and performance.now() in event
      // handlers; and objects handed out by a hook for an animation loop to read. The UI isn't built with the compiler.
      'react-hooks/refs': 'off',
      'react-hooks/immutability': 'off',
      'react-hooks/globals': 'off',
      'react-hooks/purity': 'off',
      'react-hooks/preserve-manual-memoization': 'off',
      // State reset or derived in an effect is adjusted during render instead. What this rule still finds is state set
      // as a read starts, by a timer or animation, or from the page, which belongs in an effect.
      'react-hooks/set-state-in-effect': 'off',
    },
  },
  {
    // A printer's page can come through a paired printer, at /printer/<id>/valve-oil/ (src/lib/page.ts). There the
    // page's origin and a path from its root are the other printer's, and so are the browser's plain storage keys.
    files: ['src/**/*.{ts,tsx}'],
    ignores: ['src/lib/page.ts', 'src/**/*.test.{ts,tsx}', 'src/**/test-*.ts', 'src/test/**'],
    rules: {
      'no-restricted-globals': ['error', ...['localStorage', 'sessionStorage'].map((name) => ({ name, message: 'Use local or session from src/lib/page.ts, which keep each printer\u2019s keys apart.' }))],
      'no-restricted-syntax': [
        'error',
        {
          selector: "MemberExpression[object.name=/^(window|globalThis|self)$/][property.name=/^(localStorage|sessionStorage)$/]",
          message: 'Use local or session from src/lib/page.ts, which keep each printer\u2019s keys apart.',
        },
        {
          selector: "MemberExpression[object.name='location'][property.name=/^(origin|host|hostname|port|protocol|href|pathname)$/], MemberExpression[object.property.name='location'][property.name=/^(origin|host|hostname|port|protocol|href|pathname)$/], MemberExpression[property.name=/^(baseURI|documentURI)$/]",
          message: 'The shown printer is not always at the page\u2019s own address. Use printerBase() or another helper of src/lib/page.ts.',
        },
        {
          selector: "CallExpression[callee.name='fetch'] > Literal[value=/^\\//], CallExpression[callee.name='fetch'] > TemplateLiteral > TemplateElement:first-child[value.raw=/^\\//], NewExpression[callee.name=/^(WebSocket|EventSource)$/] > Literal[value=/^\\//], JSXAttribute[name.name=/^(href|src|action)$/] > Literal[value=/^\\//]",
          message: 'A path from the root is the printer in between. Start it with printerBase() from src/lib/page.ts.',
        },
      ],
    },
  },
])
