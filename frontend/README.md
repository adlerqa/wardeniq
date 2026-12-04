# WardenIQ Frontend

Production-oriented React + Vite + Tailwind frontend for WardenIQ.

## Development

```bash
npm ci
npm run dev
```

The Vite dev server proxies `/api` to the configured FastAPI backend in `vite.config.js`.

## Quality checks

```bash
npm run lint
npm run build
```

## Architecture

Read [`ARCHITECTURE.md`](./ARCHITECTURE.md) before adding or moving frontend code.

Key rules:

- Put screen code under `src/features/<feature>/`.
- Put reusable product-wide components under `src/components/`.
- Put permanent navigation/chrome under `src/layouts/`.
- Use Tailwind utilities for new React UI.
- Do not add new styles to `src/styles/compat/`.
- Do not create another global runtime file.
- `src/compat/runtime/controllers/` preserves existing behavior while screens are progressively converted from imperative DOM rendering to React state/rendering.

## Compatibility runtime loading

The compatibility controllers are loaded as dynamic `?raw` groups. Core,
authentication, and boot load at startup; navigation loads and caches the groups
needed for each screen. Each group is injected as a classic script in dependency
order to preserve the shared global scope.

The bridge shares pending initialization and guards against duplicate injection,
including React StrictMode effect replays. A boot failure is logged and shows a
Retry action; a screen load failure is logged and reported through a toast, and
the screen can be retried by opening it again. Successful insertion does not
guarantee error-free controller execution. Production sourcemaps are disabled
independently of this loading strategy.
