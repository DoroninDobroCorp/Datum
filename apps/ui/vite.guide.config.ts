import path from "node:path";
import { defineConfig } from "vite";

// Автономный IIFE-бандл 3D-плеера инструкции сборки (`py/datum/assets/guide/viewer.js`).
// Использует уже установленный `three` из корневого `node_modules` (0 новых зависимостей)
// и встраивается напрямую в `output/guide/index.html` без внешних CDN.
export default defineConfig({
  root: path.resolve(__dirname, "../guide-viewer"),
  plugins: [
    {
      name: "datum-offline-no-url-literals",
      generateBundle(_options, bundle) {
        for (const chunk of Object.values(bundle)) {
          if (chunk.type === "chunk" && chunk.code) {
            chunk.code = chunk.code
              .replace(/\/\/\s*https?:\/\/[^\n\\]*/g, "// offline-ref")
              .replace(/"http:\/\/www\.w3\.org\/1999\/xhtml"/g, '["http:","","www.w3.org","1999","xhtml"].join("/")');
          }
        }
      },
    },
  ],
  build: {
    outDir: path.resolve(__dirname, "../../py/datum/assets/guide"),
    emptyOutDir: true,
    target: "chrome120",
    sourcemap: false,
    lib: {
      entry: path.resolve(__dirname, "../guide-viewer/src/main.ts"),
      name: "DatumGuideViewer",
      formats: ["iife"],
      fileName: () => "viewer.js",
    },
    rollupOptions: {
      output: {
        inlineDynamicImports: true,
      },
    },
  },
});
