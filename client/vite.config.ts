import { defineConfig } from 'vite'

// The bundle is served by the Python server from client/dist, so paths must be
// relative -- the iPhone loads it from http://<lan-ip>:8080/, not from a CDN.
// Everything is bundled locally: after first load the app needs no internet.
export default defineConfig({
  base: './',
  build: {
    target: 'es2020',        // Safari 14+ baseline
    outDir: 'dist',
    emptyOutDir: true,
    sourcemap: true,
    rollupOptions: {
      output: {
        // three is large and changes rarely; splitting it lets the phone
        // reuse the cached chunk across rebuilds of our own code.
        // Function form, not the object shorthand: Vite 8 bundles with
        // Rolldown, which only accepts a function here.
        manualChunks(id: string) {
          if (id.includes('node_modules/three')) return 'three'
          return undefined
        },
      },
    },
  },
  server: { host: true },
})
