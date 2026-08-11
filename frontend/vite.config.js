import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';
import { resolve } from 'path';
export default defineConfig({
    plugins: [vue()],
    resolve: {
        alias: {
            '@': resolve(__dirname, 'src'),
        },
    },
    server: {
        watch: { usePolling: true, interval: 500 },
        port: 5173,
        proxy: {
            '/api': { target: 'http://127.0.0.1:8001', changeOrigin: true },
            '/ws': { target: 'ws://127.0.0.1:8001', ws: true },
        },
    },
    build: {
        outDir: '../backend/static',
        emptyOutDir: true,
    },
});
