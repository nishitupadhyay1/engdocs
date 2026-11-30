Vendored libraries (no CDN needed at runtime)
marked 12.0.2 | katex 0.16.9 | prismjs 1.29.0 | js-yaml 4.1.0 | dompurify 3.2.6
codemirror.bundle.js is built from src/cm-entry.js with esbuild (CodeMirror 6, @lezer/markdown 1.8.0).
Exact versions that reproduce the bundle byte for byte (v31): esbuild 0.28.2, @codemirror/state 6.7.6, view 6.43.14, commands 6.11.1,
language 6.13.1, lang-markdown 6.5.2, search 6.7.2, autocomplete 6.20.3, @lezer/highlight 1.2.5, @lezer/markdown 1.8.0
(npm i --before=2026-10-15 gives these). Build: esbuild src/cm-entry.js --bundle --minify --format=iife --global-name=EngEditor --target=es2020 --legal-comments=none
To rebuild: npm i esbuild @codemirror/{state,view,commands,language,lang-markdown,search,autocomplete} @lezer/{highlight,markdown}; node src/build.mjs
mammoth 1.x (BSD-2) and pdf.js 6.4.299 legacy build (Apache-2.0): loaded only when a Word or PDF file is opened.
(The app itself needs no build step – these files are served as-is.)
